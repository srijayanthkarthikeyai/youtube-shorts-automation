from pathlib import Path
from typing import List, Optional

from src.schemas import Storyboard


def _format_ass_time(seconds: float) -> str:
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hrs}:{mins:02d}:{secs:05.2f}"


def generate_ass_captions(
    word_timings: List[dict],
    output_path: Path,
    storyboard: Optional[Storyboard] = None,
    words_per_chunk: int = 3,
) -> Path:
    """Generates word-synced Shorts captions + bouncy 2D pop-up callout labels."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ShortsCap,Arial,74,&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,340,1
Style: Callout,Arial,86,&H0000E5FF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,8,3,8,80,80,280,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.strip()]

    # 1. Word-synced lower-third captions (subtle pop-in)
    for i in range(0, len(word_timings), words_per_chunk):
        group = word_timings[i : i + words_per_chunk]
        text = " ".join(item["word"] for item in group)
        start = _format_ass_time(group[0]["start"])
        end = _format_ass_time(group[-1]["end"])
        pop = r"{\fscx92\fscy92\t(0,90,\fscx100\fscy100)}"
        lines.append(f"Dialogue: 0,{start},{end},ShortsCap,,0,0,0,,{pop}{text}")

    # 2. Animated pop-up callout badges per scene
    if storyboard:
        cursor = 0.0
        for scene in storyboard.scenes:
            dur = scene.audio_duration_sec or 3.0
            if scene.callout_text:
                c_start = _format_ass_time(cursor + 0.30)
                c_end = _format_ass_time(cursor + max(dur - 0.15, 0.8))
                bounce = r"{\fscx0\fscy0\t(0,180,\fscx112\fscy112)\t(180,280,\fscx100\fscy100)}"
                label = scene.callout_text.upper()
                lines.append(f"Dialogue: 1,{c_start},{c_end},Callout,,0,0,0,,{bounce}{label}")
            cursor += dur

    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path
