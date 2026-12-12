import base64
from datetime import datetime, timezone
from pathlib import Path

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

from src.config import (
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_TOKEN,
    MAX_CLOUDFLARE_NEURONS_PER_DAY,
)
from src.db import get_connection, log_quota
from src.schemas import Storyboard

MODEL_ID = "@cf/black-forest-labs/flux-1-schnell"
ESTIMATED_NEURONS_PER_IMAGE = 58  # ~4 steps + 1024x1024 tiles


def _get_today_neurons() -> int:
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT cloudflare_neurons_used FROM quota_usage WHERE date_utc = ?",
            (today_utc,),
        ).fetchone()
    return int(row["cloudflare_neurons_used"]) if row else 0


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=3, max=20),
    reraise=True,
)
def _request_flux_image(prompt: str, steps: int = 4) -> bytes:
    if not CLOUDFLARE_ACCOUNT_ID or not CLOUDFLARE_API_TOKEN:
        raise RuntimeError("Missing CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN in .env")

    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{CLOUDFLARE_ACCOUNT_ID}/ai/run/{MODEL_ID}"
    )
    headers = {"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"}
    # Note: Cloudflare's flux-1-schnell accepts prompt + steps (no width/height fields)
    payload = {"prompt": prompt[:450], "steps": steps}

    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    if not resp.ok:
        raise RuntimeError(f"Cloudflare {resp.status_code}: {resp.text}")


    # Handle JSON base64 response (standard for Flux on Cloudflare) or raw image bytes
    content_type = resp.headers.get("Content-Type", "")
    if "application/json" in content_type:
        data = resp.json()
        b64_img = data["result"]["image"]
        return base64.b64decode(b64_img)
    return resp.content


def generate_keyframes_for_storyboard(
    storyboard: Storyboard,
    keyframes_dir: Path,
) -> Storyboard:
    keyframes_dir.mkdir(parents=True, exist_ok=True)

    for scene in storyboard.scenes:
        out_path = keyframes_dir / f"scene_{scene.id:02d}.png"

        # Checkpoint: skip scenes already generated
        if out_path.exists() and out_path.stat().st_size > 0:
            scene.keyframe_path = str(out_path)
            continue

        used_today = _get_today_neurons()
        if used_today + ESTIMATED_NEURONS_PER_IMAGE > MAX_CLOUDFLARE_NEURONS_PER_DAY:
            raise RuntimeError(
                f"Daily Cloudflare safety limit reached ({used_today} neurons). "
                "Wait for 00:00 UTC reset and re-run to resume."
            )

        # Keep the main subject centered so 9:16 vertical cropping looks clean
        centered_prompt = f"{scene.visual_prompt}, centered subject, clean vertical composition"
        img_bytes = _request_flux_image(centered_prompt, steps=4)
        out_path.write_bytes(img_bytes)

        scene.keyframe_path = str(out_path)
        log_quota(neurons=ESTIMATED_NEURONS_PER_IMAGE)

    return storyboard
