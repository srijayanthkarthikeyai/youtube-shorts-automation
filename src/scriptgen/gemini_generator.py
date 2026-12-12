"""Storyboard / script generator for vertical YouTube Shorts explainers, using Gemini.

Pipeline per call:
  1. Ask Gemini for a storyboard as structured JSON (schema = src.schemas.Storyboard).
  2. Normalize it in code (ids, job_id, style lock, callout casing) instead of trusting the model.
  3. Check it against the creative rules (scene count, word counts, hook, camera variety, callouts).
  4. If rules are broken, send the problems back to Gemini and ask for a fixed version.
  5. Return the first storyboard that passes, or the best attempt if none fully pass.
"""

from __future__ import annotations

import logging
import re

from google import genai
from google.genai import errors, types
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.schemas import Storyboard

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Style + rule configuration
# --------------------------------------------------------------------------- #

STYLE_GUIDES = {
    "2d_blueprint": (
        "Clean 2D cel-shaded cartoon illustration with bold crisp black outlines, "
        "vibrant flat colors, modern YouTube explainer diagram aesthetic, clear focal subject "
        "centered in frame, uncluttered background, vertical 9:16 framing, "
        "no text or letters inside the image."
    ),
    "3d_explainer": (
        "Stylized 3D Pixar-like CGI educational animation, bright studio lighting, "
        "macro close-ups, clean 3D cross-section cutaways, vertical 9:16 framing, "
        "no text or letters inside the image."
    ),
}
DEFAULT_STYLE = "2d_blueprint"

CAMERA_MOTIONS = ["slow_push_in", "pan_left", "pan_right", "macro_zoom", "static_cutaway"]

MIN_SCENES, MAX_SCENES = 8, 10
MIN_WORDS, MAX_WORDS = 7, 13          # narration words per scene (~2-2.5 s of speech)
WORD_TOLERANCE = 1                    # allow 6-14 before flagging, to avoid pointless retries
MIN_CALLOUTS, MAX_CALLOUTS = 4, 5
MAX_CALLOUT_WORDS = 3

MAX_QUALITY_ATTEMPTS = 3              # generate -> check -> repair rounds
BANNED_OPENERS = ("hey guys", "hi guys", "hello", "welcome", "in this video", "today we")

# Field names your schema might use for the spoken line; the first one found is checked.
NARRATION_KEYS = ("narration", "voiceover", "script", "text", "line")

SYSTEM_INSTRUCTION = """You are a top YouTube Shorts director and science communicator.
You write fast, factually accurate, visually driven vertical explainers that keep viewers
watching to the last second. You think in shots: every line of narration has one clear image
that shows exactly what is being said. You never invent statistics; if you are not sure of a
number, you describe the idea without one. You always answer with JSON only."""


def build_prompt(topic: str, style_preset: str, job_id: str) -> str:
    style_desc = STYLE_GUIDES[style_preset]
    motions = ", ".join(CAMERA_MOTIONS)
    return f"""Create a 20-30 second vertical YouTube Short storyboard for the topic: "{topic}".

STORY STRUCTURE
- {MIN_SCENES} to {MAX_SCENES} scenes. One idea per scene, in a clear cause -> effect order.
- Scene 1 is the hook: a surprising fact, a bold question, or a "you've been wrong about this"
  statement. No greetings, no "Hey guys", no "In this video", no channel intro.
- Middle scenes build the explanation step by step; each one should make the viewer want the next.
- Final scene is the payoff: the satisfying answer or a mind-blowing takeaway that ideally
  loops back to the hook. No "like and subscribe".

NARRATION
- {MIN_WORDS}-{MAX_WORDS} words per scene (about 2-2.5 seconds spoken). Short, punchy, spoken English.
- Use concrete, simple words a 12-year-old understands. Use only facts you are confident are true.

VISUALS (each visual_prompt is fed to an image model, then animated by an image-to-video model)
- Describe ONE concrete, centered subject and its setting, plus ONE simple physical motion
  (e.g. "gears slowly rotating", "water droplets falling"). No complex multi-step actions.
- Match the motion to the scene's camera_motion.
- Keep recurring subjects and colors consistent across scenes so the Short feels like one piece.
- Never put words, numbers, labels, or logos inside the image.
- Every visual_prompt must end with this exact locked style: {style_desc}

CAMERA
- camera_motion must be one of: {motions}.
- Never use the same camera_motion in two consecutive scenes.

CALLOUTS
- Put a punchy 1-{MAX_CALLOUT_WORDS} word callout_text in CAPS on {MIN_CALLOUTS}-{MAX_CALLOUTS} key scenes
  (e.g. "CHICLE SAP", "35,000 FT", "EQUAL WIDTH"); use null on the rest.

METADATA
- job_id = "{job_id}", style_preset = "{style_preset}".
- Number scenes with id starting at 1.

Return ONLY valid JSON matching the schema."""


def _repair_prompt(base_prompt: str, issues: list[str], previous_json: str | None) -> str:
    problems = "\n".join(f"- {i}" for i in issues)
    previous = f"\n\nYour previous storyboard:\n{previous_json}" if previous_json else ""
    return (
        f"{base_prompt}\n\nYour previous attempt broke these rules:\n{problems}"
        f"{previous}\n\nReturn a corrected, complete storyboard that fixes every problem "
        f"while keeping the parts that were already good."
    )


# --------------------------------------------------------------------------- #
# API call with retries for transient errors only
# --------------------------------------------------------------------------- #

def _is_transient(exc: BaseException) -> bool:
    """Retry on server errors, rate limits and network blips, not on bad requests or bad keys."""
    if isinstance(exc, errors.ServerError):
        return True
    if isinstance(exc, errors.ClientError):
        return getattr(exc, "code", None) == 429
    return isinstance(exc, (ConnectionError, TimeoutError))


@retry(
    retry=retry_if_exception(_is_transient),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2, min=4, max=60),
    reraise=True,
)
def _call_api(client: genai.Client, prompt: str, temperature: float):
    return client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=Storyboard,
            temperature=temperature,
        ),
    )


def _parse(response) -> Storyboard:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, Storyboard):
        return parsed

    text = (response.text or "").strip()
    if not text:
        reason = "no candidates"
        if getattr(response, "candidates", None):
            reason = str(response.candidates[0].finish_reason)
        raise ValueError(f"Gemini returned an empty response (finish reason: {reason})")

    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)  # strip stray code fences
    return Storyboard.model_validate_json(text)


# --------------------------------------------------------------------------- #
# Normalization + quality checks
# --------------------------------------------------------------------------- #

def _narration_key(scenes: list[dict]) -> str | None:
    if not scenes:
        return None
    return next((k for k in NARRATION_KEYS if k in scenes[0]), None)


def _normalize(sb: Storyboard, job_id: str, style_preset: str) -> Storyboard:
    """Fix things in code that we never want to depend on the model for."""
    style_desc = STYLE_GUIDES[style_preset]
    data = sb.model_dump(mode="json")
    data["job_id"] = job_id
    data["style_preset"] = style_preset

    for i, scene in enumerate(data.get("scenes", []), start=1):
        scene["id"] = i  # sequential ids -> scene_01.png, scene_02.png, ... always line up

        vp = (scene.get("visual_prompt") or "").strip()
        if style_desc.lower() not in vp.lower():
            vp = f"{vp.rstrip(' .')}. {style_desc}" if vp else style_desc
        scene["visual_prompt"] = vp

        callout = scene.get("callout_text")
        if callout is not None:
            callout = str(callout).strip().strip('"').upper()
            scene["callout_text"] = callout or None

    return Storyboard.model_validate(data)


def _find_issues(sb: Storyboard) -> list[str]:
    data = sb.model_dump(mode="json")
    scenes = data.get("scenes", [])
    issues: list[str] = []

    if not MIN_SCENES <= len(scenes) <= MAX_SCENES:
        issues.append(f"Has {len(scenes)} scenes; needs {MIN_SCENES}-{MAX_SCENES}.")

    key = _narration_key(scenes)
    if key:
        lo, hi = MIN_WORDS - WORD_TOLERANCE, MAX_WORDS + WORD_TOLERANCE
        for s in scenes:
            words = len(str(s.get(key) or "").split())
            if not lo <= words <= hi:
                issues.append(
                    f"Scene {s['id']} narration has {words} words; needs {MIN_WORDS}-{MAX_WORDS}."
                )
        if scenes:
            first = str(scenes[0].get(key) or "").strip().lower()
            if first.startswith(BANNED_OPENERS):
                issues.append("Scene 1 opens with a greeting/intro instead of a curiosity hook.")

    motions = [s.get("camera_motion") for s in scenes]
    for i in range(1, len(motions)):
        if motions[i] == motions[i - 1]:
            issues.append(
                f"Scenes {i} and {i + 1} both use camera_motion '{motions[i]}'; vary them."
            )
    bad_motions = {m for m in motions if m not in CAMERA_MOTIONS}
    if bad_motions:
        issues.append(f"Unknown camera_motion values {sorted(map(str, bad_motions))}.")

    callouts = [s for s in scenes if s.get("callout_text")]
    if not MIN_CALLOUTS <= len(callouts) <= MAX_CALLOUTS:
        issues.append(f"Has {len(callouts)} callouts; needs {MIN_CALLOUTS}-{MAX_CALLOUTS}.")
    for s in callouts:
        if len(str(s["callout_text"]).split()) > MAX_CALLOUT_WORDS:
            issues.append(f"Scene {s['id']} callout is longer than {MAX_CALLOUT_WORDS} words.")

    return issues


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #

def generate_storyboard(
    topic: str,
    job_id: str,
    style_preset: str = DEFAULT_STYLE,
) -> Storyboard:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing in .env")

    topic = (topic or "").strip()
    if not topic:
        raise ValueError("topic must not be empty")

    if style_preset not in STYLE_GUIDES:
        log.warning("Unknown style_preset %r, falling back to %r", style_preset, DEFAULT_STYLE)
        style_preset = DEFAULT_STYLE

    client = genai.Client(api_key=GEMINI_API_KEY)
    base_prompt = build_prompt(topic, style_preset, job_id)
    prompt = base_prompt

    best: Storyboard | None = None
    best_issues: list[str] = []

    for attempt in range(1, MAX_QUALITY_ATTEMPTS + 1):
        temperature = 0.8 if attempt == 1 else 0.5  # creative first, stricter on repairs
        log.info("Storyboard attempt %d/%d for job %s", attempt, MAX_QUALITY_ATTEMPTS, job_id)

        try:
            response = _call_api(client, prompt, temperature)
            sb = _normalize(_parse(response), job_id, style_preset)
        except ValueError as exc:  # includes pydantic ValidationError and JSON errors
            log.warning("Attempt %d returned unusable JSON: %s", attempt, exc)
            prompt = _repair_prompt(
                base_prompt, [f"The output was not valid JSON for the schema: {exc}"], None
            )
            continue

        issues = _find_issues(sb)
        if not issues:
            log.info("Storyboard passed all checks on attempt %d", attempt)
            return sb

        log.warning("Attempt %d has %d issue(s): %s", attempt, len(issues), issues)
        if best is None or len(issues) < len(best_issues):
            best, best_issues = sb, issues
        prompt = _repair_prompt(base_prompt, issues, sb.model_dump_json(indent=2))

    if best is None:
        raise RuntimeError(f"Gemini did not return a valid storyboard after {MAX_QUALITY_ATTEMPTS} attempts")

    log.warning("Returning best storyboard with remaining issues: %s", best_issues)
    return best