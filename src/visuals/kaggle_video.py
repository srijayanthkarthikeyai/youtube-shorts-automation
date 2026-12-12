import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from src.config import ROOT_DIR
from src.db import log_quota
from src.schemas import Storyboard

KAGGLE_USERNAME = os.getenv("KAGGLE_USERNAME", "")
DATASET_SLUG = "yt-shorts-staging"
KERNEL_SLUG = "yt-shorts-video-worker"


def _run_kaggle(args: list) -> str:
    res = subprocess.run(["kaggle", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Kaggle CLI failed: {res.stderr or res.stdout}")
    return res.stdout


def animate_storyboard_on_kaggle(
    storyboard: Storyboard,
    job_dir: Path,
    poll_interval_sec: int = 30,
) -> Storyboard:
    if not KAGGLE_USERNAME:
        raise RuntimeError("Set KAGGLE_USERNAME in .env before running Kaggle video generation.")

    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    # Checkpoint: if all clips already exist locally, skip Kaggle completely
    if all((clips_dir / f"scene_{s.id:02d}.mp4").exists() for s in storyboard.scenes):
        for s in storyboard.scenes:
            s.clip_path = str(clips_dir / f"scene_{s.id:02d}.mp4")
        return storyboard

    # 1. Stage storyboard.json + keyframes in system %TEMP% (avoids OneDrive file locks)
    stage_dir = Path(tempfile.mkdtemp(prefix="yt_kaggle_stage_"))

    (stage_dir / "storyboard.json").write_text(storyboard.model_dump_json(indent=2), encoding="utf-8")
    for s in storyboard.scenes:
        if s.keyframe_path and Path(s.keyframe_path).exists():
            shutil.copy2(s.keyframe_path, stage_dir / f"scene_{s.id:02d}.png")

    dataset_meta = {
        "title": "YT Shorts Staging",
        "id": f"{KAGGLE_USERNAME}/{DATASET_SLUG}",
        "licenses": [{"name": "CC0-1.0"}],
    }
    (stage_dir / "dataset-metadata.json").write_text(json.dumps(dataset_meta, indent=2), encoding="utf-8")

    # Create dataset on first run, otherwise push a new version
    try:
        _run_kaggle(["datasets", "version", "-p", str(stage_dir), "-m", f"Job {storyboard.job_id}"])
    except RuntimeError:
        _run_kaggle(["datasets", "create", "-p", str(stage_dir)])

    time.sleep(10)  # Let Kaggle finish indexing the uploaded dataset

    # 2. Write kernel-metadata.json and push the GPU worker
    worker_dir = ROOT_DIR / "kaggle_worker"
    kernel_meta = {
        "id": f"{KAGGLE_USERNAME}/{KERNEL_SLUG}",
        "title": "YT Shorts Video Worker",
        "code_file": "render_clips.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [f"{KAGGLE_USERNAME}/{DATASET_SLUG}"],
    }
    (worker_dir / "kernel-metadata.json").write_text(json.dumps(kernel_meta, indent=2), encoding="utf-8")

    start_time = time.time()
    print("[Kaggle] Pushing GPU worker...")
    _run_kaggle(["kernels", "push", "-p", str(worker_dir)])

    # 3. Poll until complete
    while True:
        status_out = _run_kaggle(["kernels", "status", f"{KAGGLE_USERNAME}/{KERNEL_SLUG}"])
        print("[Kaggle]", status_out.strip())
        if "complete" in status_out.lower():
            break
        if "error" in status_out.lower() or "cancel" in status_out.lower():
            raise RuntimeError(f"Kaggle kernel failed: {status_out}")
        time.sleep(poll_interval_sec)

    elapsed_min = round((time.time() - start_time) / 60.0, 2)
    log_quota(kaggle_minutes=elapsed_min)

    # 4. Download rendered MP4 clips locally
    _run_kaggle(["kernels", "output", f"{KAGGLE_USERNAME}/{KERNEL_SLUG}", "-p", str(job_dir)])
    for s in storyboard.scenes:
        clip = clips_dir / f"scene_{s.id:02d}.mp4"
        if clip.exists():
            s.clip_path = str(clip)

    return storyboard
