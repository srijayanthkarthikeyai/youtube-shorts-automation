from typing import List

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.db import add_topic, get_connection

DEFAULT_NICHE = "everyday engineering, physics, and how clever things work"


class TopicBatch(BaseModel):
    topics: List[str] = Field(..., min_length=5, max_length=20)


def _get_existing_titles() -> List[str]:
    with get_connection() as conn:
        rows = conn.execute("SELECT title FROM topics ORDER BY id DESC LIMIT 100").fetchall()
    return [r["title"] for r in rows]


def refill_topics(niche: str = DEFAULT_NICHE, count: int = 10, style_preset: str = "2d_blueprint") -> List[str]:
    """Generates fresh, non-duplicate YouTube Shorts topics and queues them in SQLite."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing in .env")

    existing = _get_existing_titles()
    avoid_block = "\n".join(f"- {t}" for t in existing) if existing else "(none yet)"

    prompt = f"""Generate {count} viral, curiosity-driven YouTube Shorts topics for the niche: "{niche}".

Rules:
1. Every topic MUST be easy to explain visually using animated 2D diagrams, cutaways, arrows, and moving parts.
2. Phrase each topic as a clear, punchy hook (e.g., "Why train wheels are cone shaped", "How a toilet stops overflowing automatically").
3. Do NOT repeat or closely duplicate any of these already-used topics:
{avoid_block}

Return ONLY valid JSON matching the schema.
"""
    client = genai.Client(api_key=GEMINI_API_KEY)
    resp = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=TopicBatch,
            temperature=0.9,
        ),
    )
    batch = TopicBatch.model_validate_json(resp.text)

    added: List[str] = []
    for title in batch.topics:
        add_topic(title, style_preset=style_preset)
        added.append(title)
    return added
