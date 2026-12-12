import argparse
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.audio.captions import generate_ass_captions
from src.audio.tts import concat_scene_audio, generate_voiceover_for_storyboard
from src.config import CLEANUP_POLICY, RUNS_DIR, STYLE_PRESET
from src.db import (
    add_topic,
    create_job,
    get_connection,
    get_next_queued_topic,
    init_db,
    save_storyboard_to_db,
)
from src.editor.composer import compose_short
from src.scriptgen.gemini_generator import generate_storyboard
from src.scriptgen.topic_finder import DEFAULT_NICHE, refill_topics
from src.uploader.youtube import upload_short
from src.visuals.html_animator import animate_storyboard_html


def _update_job(job_id: str, stage: str, video_id: str = None, error: str = None):
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET current_stage = ?,
                youtube_video_id = COALESCE(?, youtube_video_id),
                error_log = ?,
                updated_at = ?
            WHERE job_id = ?
            """,
            (stage, video_id, error, now, job_id),
        )


def _apply_cleanup(job_dir: Path, policy: str):
    if policy == "keep_all":
        return
    for folder in ("html_scenes", "clips", "segments"):
        target = job_dir / folder
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
    if policy == "delete_after_upload":
        final_mp4 = job_dir / "output" / "short_final.mp4"
        if final_mp4.exists():
            final_mp4.unlink(missing_ok=True)


def cmd_add_topic(args):
    init_db()
    tid = add_topic(args.title, args.style)
    print(f"[OK] Queued topic #{tid}: {args.title} ({args.style})")


def cmd_refill(args):
    init_db()
    niche = args.niche or os.getenv("CHANNEL_NICHE", DEFAULT_NICHE)
    added = refill_topics(niche=niche, count=args.count, style_preset=args.style)
    print(f"[OK] Added {len(added)} fresh topics for niche '{niche}':")
    for t in added:
        print(f"  - {t}")


def cmd_run(args):
    init_db()
    topic = get_next_queued_topic()

    # Auto-refill SQLite queue if empty
    if not topic:
        niche = os.getenv("CHANNEL_NICHE", DEFAULT_NICHE)
        print(f"[Queue Empty] Auto-generating 10 fresh topics for: {niche}")
        refill_topics(niche=niche, count=10, style_preset=STYLE_PRESET)
        topic = get_next_queued_topic()

    job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d')}_{uuid.uuid4().hex[:6]}"
    job_dir = RUNS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    create_job(job_id, topic["id"])
    print(f"\n=== Starting {job_id}: {topic['title']} ===")

    try:
        # 1. Script & Storyboard
        sb = generate_storyboard(topic["title"], job_id, topic["style_preset"])
        save_storyboard_to_db(job_id, sb.model_dump())
        print(f"[1/4] Scripted {len(sb.scenes)} scenes: {sb.metadata.title}")

        # 2. Energetic Voiceover + Exact Synced Captions & Callouts
        audio_dir = job_dir / "audio"
        sb, words = generate_voiceover_for_storyboard(sb, audio_dir)
        wav_path = concat_scene_audio(audio_dir, len(sb.scenes), audio_dir / "full_vo.wav")
        ass_path = generate_ass_captions(words, audio_dir / "captions.ass", storyboard=sb)
        _update_job(job_id, "AUDIO_DONE")
        print(f"[2/4] Audio & synced captions ready ({len(words)} words)")

        # 3. Animated 2D HTML5/SVG Clips via Playwright
        sb = animate_storyboard_html(sb, job_dir)
        (job_dir / "storyboard.json").write_text(sb.model_dump_json(indent=2), encoding="utf-8")
        _update_job(job_id, "CLIPS_DONE")
        print(f"[3/4] Recorded {len(sb.scenes)} animated 2D clips")

        # 4. FFmpeg Final Render (1080x1920 + BGM + Captions)
        final_mp4 = compose_short(sb, job_dir, wav_path, ass_path)
        _update_job(job_id, "RENDERED")
        print(f"[4/4] Final Short rendered: {final_mp4}")

        # 5. Optional YouTube Upload
        if args.upload:
            video_id = upload_short(final_mp4, sb, privacy_status=args.privacy)
            _update_job(job_id, "UPLOADED", video_id=video_id)
            with get_connection() as conn:
                conn.execute("UPDATE topics SET status='PUBLISHED' WHERE id=?", (topic["id"],))
            print(f"[DONE] Uploaded: https://youtube.com/shorts/{video_id}")
            _apply_cleanup(job_dir, CLEANUP_POLICY)
        else:
            with get_connection() as conn:
                conn.execute("UPDATE topics SET status='RENDERED' WHERE id=?", (topic["id"],))
            print("[DONE] Local render complete (pass --upload to publish to YouTube).")

    except Exception as exc:
        _update_job(job_id, "FAILED", error=str(exc))
        with get_connection() as conn:
            conn.execute("UPDATE topics SET status='FAILED' WHERE id=?", (topic["id"],))
        raise


def cmd_status(_args):
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT j.job_id, j.current_stage, t.status, j.youtube_video_id, t.title
            FROM jobs j JOIN topics t ON j.topic_id = t.id
            ORDER BY j.updated_at DESC LIMIT 15
            """
        ).fetchall()
    if not rows:
        print("No jobs yet.")
        return
    for r in rows:
        yt = f"https://youtube.com/shorts/{r['youtube_video_id']}" if r["youtube_video_id"] else "-"
        print(f"{r['job_id']} | {r['current_stage']:12s} | {r['status']:11s} | {yt} | {r['title']}")


def main():
    parser = argparse.ArgumentParser(description="Zero-Cost Automated 2D YouTube Shorts Engine")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add-topic", help="Manually queue a topic")
    p_add.add_argument("title", type=str)
    p_add.add_argument("--style", choices=["2d_blueprint", "3d_explainer"], default=STYLE_PRESET)
    p_add.set_defaults(func=cmd_add_topic)

    p_refill = sub.add_parser("refill", help="Auto-generate fresh topics into SQLite")
    p_refill.add_argument("--niche", type=str, default=None)
    p_refill.add_argument("--count", type=int, default=10)
    p_refill.add_argument("--style", choices=["2d_blueprint", "3d_explainer"], default=STYLE_PRESET)
    p_refill.set_defaults(func=cmd_refill)

    p_run = sub.add_parser("run", help="Run full pipeline on next queued topic (auto-refills if empty)")
    p_run.add_argument("--upload", action="store_true", help="Upload final Short to YouTube")
    p_run.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    p_run.set_defaults(func=cmd_run)

    p_status = sub.add_parser("status", help="Show recent jobs and YouTube URLs")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
