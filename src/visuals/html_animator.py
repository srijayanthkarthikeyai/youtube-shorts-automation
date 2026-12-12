import re
import subprocess
import tempfile
import time
from pathlib import Path

from google import genai
from playwright.sync_api import sync_playwright

from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.schemas import Scene, Storyboard

FALLBACK_MODELS = [
    GEMINI_MODEL,
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]

HTML_STYLE_RULES = """You are an expert 2D motion-graphics animator (like Kurzgesagt and Blueprintoon).
Write ONE complete, self-contained HTML5 file (inline CSS + inline SVG + optional vanilla JS) that renders a smooth 1080x1920 vertical 2D animated scene.

Strict Design Rules:
1. Viewport is EXACTLY 1080px wide by 1920px tall, overflow: hidden, margin: 0.
2. Locked visual theme:
   - Background: warm soft cream (#F5F0E6) with subtle 2D scene backdrop (road, sky, or clean blueprint grid).
   - Art style: clean flat 2D cel-shaded vector SVG with bold #1A1A1A strokes (stroke-width="6" to "8"), flat shadows, crisp shapes.
   - Palette: steel gray (#64748B), warm amber (#F59E0B), sky blue (#38BDF8), coral red (#EF4444), mint green (#10B981).
3. Safe zones: keep ALL main animated artwork in the vertical middle (top: 320px to 1420px). Leave top 300px and bottom 450px uncluttered for pop-up titles and subtitles.
4. REAL MOTION: Animate the physical concept continuously from 0s to the end using CSS @keyframes or requestAnimationFrame (objects sliding, rotating, falling, arrows pulsing, cutaways revealing, smooth camera scale). Never draw a static picture!
5. NO text paragraphs or subtitles inside the SVG (only minimal 1-word diagram labels or arrows if needed).
6. Output ONLY raw HTML starting with <!DOCTYPE html> — no markdown code fences, no explanation.
"""


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:html)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _generate_scene_html(client: genai.Client, topic: str, scene: Scene) -> str:
    dur = scene.audio_duration_sec or 3.0
    prompt = f"""{HTML_STYLE_RULES}

Topic: "{topic}"
Scene {scene.id} Narration: "{scene.narration}"
Visual Goal: "{scene.visual_prompt}"
Duration: {dur:.2f} seconds

Create a vivid, physically accurate 2D SVG animation that visually demonstrates this exact narration beat over {dur:.2f} seconds.
"""
    last_err = None
    models_to_try = list(dict.fromkeys(FALLBACK_MODELS))

    for model_name in models_to_try:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=model_name, contents=prompt)
                return _strip_code_fences(resp.text)
            except Exception as exc:
                last_err = exc
                wait_sec = 4 * (attempt + 1)
                print(
                    f"         [{model_name}] busy ({exc.__class__.__name__}), "
                    f"retrying in {wait_sec}s..."
                )
                time.sleep(wait_sec)

    raise RuntimeError(f"All Gemini models failed for scene {scene.id}: {last_err}")


def _record_html_to_mp4(html_path: Path, out_mp4: Path, duration: float) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="pw_vid_"))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1080, "height": 1920},
            record_video_dir=str(tmp_dir),
            record_video_size={"width": 1080, "height": 1920},
        )
        page = context.new_page()
        video = page.video
        page.goto(html_path.resolve().as_uri(), wait_until="load")
        page.wait_for_timeout(int((duration + 0.35) * 1000))
        context.close()
        browser.close()
        raw_webm = Path(video.path())

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", "0.15",
            "-i", str(raw_webm.resolve()),
            "-t", f"{duration:.3f}",
            "-r", "30",
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            "-an",
            str(out_mp4.resolve()),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return out_mp4


def animate_storyboard_html(storyboard: Storyboard, job_dir: Path) -> Storyboard:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing in .env")

    client = genai.Client(api_key=GEMINI_API_KEY)
    html_dir = job_dir / "html_scenes"
    clips_dir = job_dir / "clips"
    html_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)

    for scene in storyboard.scenes:
        html_path = html_dir / f"scene_{scene.id:02d}.html"
        clip_path = clips_dir / f"scene_{scene.id:02d}.mp4"

        if clip_path.exists() and clip_path.stat().st_size > 0:
            scene.clip_path = str(clip_path)
            continue

        print(f"      -> Animating scene {scene.id}/{len(storyboard.scenes)} (HTML5/SVG)...")
        html_code = _generate_scene_html(client, storyboard.topic, scene)
        html_path.write_text(html_code, encoding="utf-8")

        dur = scene.audio_duration_sec or 3.0
        _record_html_to_mp4(html_path, clip_path, dur)
        scene.clip_path = str(clip_path)

        time.sleep(2.5)

    return storyboard
