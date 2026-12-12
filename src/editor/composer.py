import subprocess
from pathlib import Path
from typing import List, Optional

from src.config import ROOT_DIR
from src.schemas import Scene, Storyboard

FPS = 30
WIDTH = 1080
HEIGHT = 1920


def _find_bgm() -> Optional[Path]:
    bgm_dir = ROOT_DIR / "assets" / "bgm"
    if not bgm_dir.exists():
        return None
    tracks = list(bgm_dir.glob("*.mp3")) + list(bgm_dir.glob("*.wav"))
    return tracks[0].resolve() if tracks else None


def _render_scene_segment(scene: Scene, out_mp4: Path) -> Path:
    """Uses recorded HTML5/SVG MP4 clip if available, otherwise animates PNG keyframe."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    duration = scene.audio_duration_sec or 3.0
    total_frames = max(int(round(duration * FPS)), 1)

    if scene.clip_path and Path(scene.clip_path).exists():
        cmd = [
            "ffmpeg", "-y",
            "-i", str(Path(scene.clip_path).resolve()),
            "-t", f"{duration:.3f}",
            "-vf", f"scale={WIDTH}:{HEIGHT},fps={FPS},setsar=1",
            "-an", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            str(out_mp4.resolve()),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return out_mp4

    if not scene.keyframe_path or not Path(scene.keyframe_path).exists():
        raise FileNotFoundError(f"Scene {scene.id} has neither clip_path nor keyframe_path.")

    motion = scene.camera_motion
    if motion == "macro_zoom":
        z = "min(zoom+0.0022,1.24)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z = "1.15"
        x = f"(iw-iw/zoom)*(1-on/{total_frames})"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z = "1.15"
        x = f"(iw-iw/zoom)*(on/{total_frames})"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "static_cutaway":
        z = "max(1.10-on*0.001,1.0)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    else:
        z = "min(zoom+0.0012,1.14)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"

    vf = (
        f"scale=2160:3840:force_original_aspect_ratio=increase,"
        f"crop=2160:3840,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={total_frames}:s={WIDTH}x{HEIGHT}:fps={FPS},"
        f"setsar=1"
    )
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(Path(scene.keyframe_path).resolve()),
        "-t", f"{duration:.3f}",
        "-vf", vf,
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(out_mp4.resolve()),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return out_mp4


def compose_short(
    storyboard: Storyboard,
    job_dir: Path,
    audio_wav: Path,
    captions_ass: Path,
) -> Path:
    """Stitches animated segments + voiceover + optional BGM + burned-in .ass captions."""
    job_dir = job_dir.resolve()
    segments_dir = job_dir / "segments"
    output_dir = job_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    segment_paths: List[Path] = []
    for scene in storyboard.scenes:
        seg_path = _render_scene_segment(scene, segments_dir / f"seg_{scene.id:02d}.mp4")
        segment_paths.append(seg_path)

    concat_txt = segments_dir / "video_concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.name}'" for p in segment_paths),
        encoding="utf-8",
    )
    stitched_mp4 = (segments_dir / "stitched_no_audio.mp4").resolve()
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_txt.resolve()),
            "-c", "copy",
            str(stitched_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    final_mp4 = (output_dir / "short_final.mp4").resolve()
    rel_ass = captions_ass.resolve().relative_to(job_dir).as_posix()
    bgm_path = _find_bgm()

    if bgm_path:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(stitched_mp4),
            "-i", str(audio_wav.resolve()),
            "-stream_loop", "-1", "-i", str(bgm_path),
            "-filter_complex",
            f"[0:v]ass={rel_ass}[v];[2:a]volume=0.20[bg];[1:a][bg]amix=inputs=2:duration=first:dropout_transition=2[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            "-shortest",
            str(final_mp4),
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(stitched_mp4),
            "-i", str(audio_wav.resolve()),
            "-vf", f"ass={rel_ass}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            "-shortest",
            str(final_mp4),
        ]

    subprocess.run(cmd, cwd=str(job_dir), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return final_mp4
