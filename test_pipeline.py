from pathlib import Path

from src.audio.captions import generate_ass_captions
from src.audio.tts import concat_scene_audio, generate_voiceover_for_storyboard
from src.db import init_db
from src.editor.composer import compose_short
from src.scriptgen.gemini_generator import generate_storyboard
from src.visuals.html_animator import animate_storyboard_html
import re
import sys

TOPIC = " ".join(sys.argv[1:]) or "Why airplane wings generate lift"
JOB_ID = "test_" + re.sub(r"[^a-z0-9]+", "_", TOPIC.lower()).strip("_")[:24]

def main():
    init_db()
    job_dir = Path("data/runs") / JOB_ID
    job_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/4] Generating 2D storyboard for: {TOPIC}")
    sb = generate_storyboard(TOPIC, JOB_ID, style_preset="2d_blueprint")
    print(f"      -> {len(sb.scenes)} scenes | Title: {sb.metadata.title}")

    print("[2/4] Generating energetic voiceover + exact synced captions...")
    audio_dir = job_dir / "audio"
    sb, words = generate_voiceover_for_storyboard(sb, audio_dir)
    wav_path = concat_scene_audio(audio_dir, len(sb.scenes), audio_dir / "full_vo.wav")
    ass_path = generate_ass_captions(words, audio_dir / "captions.ass", storyboard=sb)
    print(f"      -> {len(words)} words timed (exact ffprobe sync)")

    print("[3/4] Generating & recording animated 2D HTML5/SVG scenes...")
    sb = animate_storyboard_html(sb, job_dir)
    (job_dir / "storyboard.json").write_text(sb.model_dump_json(indent=2), encoding="utf-8")
    print(f"      -> {len(sb.scenes)} animated MP4 clips recorded")

    print("[4/4] Stitching final 1080x1920 2D Short with FFmpeg...")
    final_mp4 = compose_short(sb, job_dir, wav_path, ass_path)
    print(f"\nDONE! Watch your animated 2D Short: {final_mp4.resolve()}")


if __name__ == "__main__":
    main()
