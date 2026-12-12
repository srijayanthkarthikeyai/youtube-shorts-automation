import gc
import json
import subprocess
import sys
from pathlib import Path

subprocess.check_call(
    [
        sys.executable, "-m", "pip", "install", "-q",
        "diffusers>=0.32.0", "transformers", "accelerate", "sentencepiece", "imageio[ffmpeg]",
    ]
)

import torch
from diffusers import LTXImageToVideoPipeline
from diffusers.utils import export_to_video, load_image

OUTPUT_DIR = Path("/kaggle/working/clips")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def find_input_dir() -> Path:
    matches = list(Path("/kaggle/input").rglob("storyboard.json"))
    if not matches:
        all_files = [str(p) for p in Path("/kaggle/input").rglob("*")]
        raise FileNotFoundError(f"storyboard.json not found under /kaggle/input. Found: {all_files[:20]}")
    return matches[0].parent


def main():
    input_dir = find_input_dir()
    print(f"[Kaggle] Found staging dataset at: {input_dir}", flush=True)
    sb = json.loads((input_dir / "storyboard.json").read_text(encoding="utf-8"))
    scenes = sb["scenes"]

    pipe = LTXImageToVideoPipeline.from_pretrained(
        "Lightricks/LTX-Video",
        torch_dtype=torch.float16,
    )
    pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling()

    for scene in scenes:
        sid = scene["id"]
        img_path = input_dir / f"scene_{sid:02d}.png"
        out_mp4 = OUTPUT_DIR / f"scene_{sid:02d}.mp4"
        if not img_path.exists():
            continue

        print(f"[Kaggle] Rendering scene {sid}/{len(scenes)}...", flush=True)
        image = load_image(str(img_path)).resize((480, 832))
        duration = float(scene.get("audio_duration_sec") or 3.0)
        num_frames = min(max(int(duration * 24) // 8 * 8 + 1, 49), 73)

        video_frames = pipe(
            image=image,
            prompt=scene["visual_prompt"] + ", smooth cinematic motion, high quality",
            negative_prompt="worst quality, blurry, jittery, distorted, watermark, text",
            width=480,
            height=832,
            num_frames=num_frames,
            num_inference_steps=20,
            guidance_scale=3.0,
        ).frames[0]

        export_to_video(video_frames, str(out_mp4), fps=24)
        print(f"[Kaggle] Saved {out_mp4.name}", flush=True)

        del video_frames
        gc.collect()
        torch.cuda.empty_cache()

    print("[Kaggle] All scenes complete!", flush=True)


if __name__ == "__main__":
    main()
