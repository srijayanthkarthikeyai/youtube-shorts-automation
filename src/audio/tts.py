import asyncio
import os
import subprocess
from pathlib import Path
from typing import List, Tuple

import edge_tts

from src.schemas import Storyboard

DEFAULT_VOICE = os.getenv("TTS_VOICE", "en-US-BrianNeural")
DEFAULT_RATE = os.getenv("TTS_RATE", "+15%")
FALLBACK_VOICES = [
    "en-US-BrianNeural",
    "en-US-GuyNeural",
    "en-US-ChristopherNeural",
]


def _get_exact_mp3_duration(mp3_path: Path) -> float:
    """Measures exact audio duration via ffprobe so captions and cuts never drift."""
    res = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(mp3_path.resolve()),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


async def _synthesize_scene(
    text: str,
    output_mp3: Path,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
) -> Tuple[float, List[dict]]:
    output_mp3.parent.mkdir(parents=True, exist_ok=True)
    voices_to_try = [voice] + [v for v in FALLBACK_VOICES if v != voice]
    last_err = None

    for attempt_voice in voices_to_try:
        for retry_idx in range(3):
            try:
                communicate = edge_tts.Communicate(
                    text=text, voice=attempt_voice, rate=rate, boundary="WordBoundary"
                )
                words: List[dict] = []
                with open(output_mp3, "wb") as audio_file:
                    async for chunk in communicate.stream():
                        if chunk["type"] == "audio":
                            audio_file.write(chunk["data"])
                        elif chunk["type"] == "WordBoundary":
                            start_sec = chunk["offset"] / 10_000_000
                            dur_sec = chunk["duration"] / 10_000_000
                            words.append(
                                {
                                    "word": chunk["text"],
                                    "start": start_sec,
                                    "end": start_sec + dur_sec,
                                }
                            )
                exact_dur = _get_exact_mp3_duration(output_mp3)
                return exact_dur, words
            except Exception as exc:
                last_err = exc
                await asyncio.sleep(1.5 * (retry_idx + 1))

    raise RuntimeError(f"TTS failed across all fallback voices: {last_err}")


def generate_voiceover_for_storyboard(
    storyboard: Storyboard,
    audio_dir: Path,
    voice: str = DEFAULT_VOICE,
) -> Tuple[Storyboard, List[dict]]:
    audio_dir.mkdir(parents=True, exist_ok=True)
    all_words: List[dict] = []
    timeline_offset = 0.0

    async def _run_all():
        nonlocal timeline_offset
        for scene in storyboard.scenes:
            mp3_path = audio_dir / f"scene_{scene.id:02d}.mp3"
            dur, scene_words = await _synthesize_scene(scene.narration, mp3_path, voice)
            scene.audio_duration_sec = dur

            for w in scene_words:
                all_words.append(
                    {
                        "word": w["word"],
                        "start": round(timeline_offset + w["start"], 3),
                        "end": round(timeline_offset + w["end"], 3),
                    }
                )
            timeline_offset += dur
            await asyncio.sleep(0.4)

    asyncio.run(_run_all())
    return storyboard, all_words


def concat_scene_audio(audio_dir: Path, scene_count: int, output_wav: Path) -> Path:
    concat_file = audio_dir / "concat_list.txt"
    lines = [f"file 'scene_{i:02d}.mp3'" for i in range(1, scene_count + 1)]
    concat_file.write_text("\n".join(lines), encoding="utf-8")

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_file.resolve()),
            "-ar", "44100", "-ac", "2",
            str(output_wav.resolve()),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return output_wav
