import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from src.config import DB_PATH


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row  # Lets us read columns by name: row["title"]
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT UNIQUE NOT NULL,
                style_preset TEXT NOT NULL DEFAULT '3d_explainer',
                status TEXT NOT NULL DEFAULT 'QUEUED',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                topic_id INTEGER NOT NULL,
                current_stage TEXT NOT NULL DEFAULT 'SCRIPT',
                youtube_video_id TEXT,
                error_log TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (topic_id) REFERENCES topics(id)
            );

            CREATE TABLE IF NOT EXISTS scenes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                scene_index INTEGER NOT NULL,
                narration TEXT NOT NULL,
                visual_prompt TEXT NOT NULL,
                audio_duration_sec REAL,
                keyframe_path TEXT,
                clip_path TEXT,
                status TEXT NOT NULL DEFAULT 'PENDING',
                FOREIGN KEY (job_id) REFERENCES jobs(job_id)
            );

            CREATE TABLE IF NOT EXISTS quota_usage (
                date_utc TEXT PRIMARY KEY,
                cloudflare_neurons_used INTEGER NOT NULL DEFAULT 0,
                youtube_uploads_used INTEGER NOT NULL DEFAULT 0,
                kaggle_minutes_used REAL NOT NULL DEFAULT 0.0
            );
            """
        )


def add_topic(title: str, style_preset: str = "3d_explainer", db_path: Path = DB_PATH) -> int:
    now = datetime.now(timezone.utc).isoformat()
    clean_title = title.strip()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO topics (title, style_preset, status, created_at) VALUES (?, ?, 'QUEUED', ?)",
            (clean_title, style_preset, now),
        )
        if cur.lastrowid:
            return cur.lastrowid
        row = conn.execute("SELECT id FROM topics WHERE title = ?", (clean_title,)).fetchone()
        return int(row["id"])


def get_next_queued_topic(db_path: Path = DB_PATH) -> Optional[sqlite3.Row]:
    with get_connection(db_path) as conn:
        return conn.execute(
            "SELECT * FROM topics WHERE status = 'QUEUED' ORDER BY id ASC LIMIT 1"
        ).fetchone()


def create_job(job_id: str, topic_id: int, db_path: Path = DB_PATH) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO jobs (job_id, topic_id, current_stage, updated_at) VALUES (?, ?, 'SCRIPT', ?)",
            (job_id, topic_id, now),
        )
        conn.execute("UPDATE topics SET status = 'IN_PROGRESS' WHERE id = ?", (topic_id,))


def save_storyboard_to_db(job_id: str, storyboard_dict: dict, db_path: Path = DB_PATH) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM scenes WHERE job_id = ?", (job_id,))
        for scene in storyboard_dict["scenes"]:
            conn.execute(
                """
                INSERT INTO scenes (job_id, scene_index, narration, visual_prompt, audio_duration_sec, status)
                VALUES (?, ?, ?, ?, ?, 'SCRIPTED')
                """,
                (
                    job_id,
                    scene["id"],
                    scene["narration"],
                    scene["visual_prompt"],
                    scene.get("audio_duration_sec"),
                ),
            )
        conn.execute(
            "UPDATE jobs SET current_stage = 'SCRIPT_DONE', updated_at = ? WHERE job_id = ?",
            (now, job_id),
        )


def log_quota(
    neurons: int = 0,
    uploads: int = 0,
    kaggle_minutes: float = 0.0,
    db_path: Path = DB_PATH,
) -> dict:
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO quota_usage (date_utc, cloudflare_neurons_used, youtube_uploads_used, kaggle_minutes_used)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date_utc) DO UPDATE SET
                cloudflare_neurons_used = cloudflare_neurons_used + excluded.cloudflare_neurons_used,
                youtube_uploads_used = youtube_uploads_used + excluded.youtube_uploads_used,
                kaggle_minutes_used = kaggle_minutes_used + excluded.kaggle_minutes_used
            """,
            (today_utc, neurons, uploads, kaggle_minutes),
        )
        row = conn.execute("SELECT * FROM quota_usage WHERE date_utc = ?", (today_utc,)).fetchone()
        return dict(row)
