from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class Scene(BaseModel):
    id: int = Field(..., ge=1, description="1-based scene number")
    narration: str = Field(..., min_length=3, max_length=180, description="2-3 seconds of spoken script")
    visual_prompt: str = Field(..., min_length=15, description="Detailed 9:16 visual prompt")
    camera_motion: Literal[
        "slow_push_in",
        "pan_left",
        "pan_right",
        "macro_zoom",
        "static_cutaway",
    ] = "slow_push_in"
    callout_text: Optional[str] = Field(default=None, max_length=30, description="Short pop-up label")
    sfx_cue: Optional[str] = Field(default=None, description="Sound effect like whoosh, pop, rewind")

    # Filled automatically by later pipeline stages
    audio_duration_sec: Optional[float] = None
    keyframe_path: Optional[str] = None
    clip_path: Optional[str] = None


class YouTubeMetadata(BaseModel):
    title: str = Field(..., max_length=95)
    description: str
    tags: List[str] = Field(default_factory=list)


class Storyboard(BaseModel):
    job_id: str
    topic: str
    style_preset: Literal["3d_explainer", "2d_blueprint"] = "3d_explainer"
    aspect_ratio: Literal["9:16"] = "9:16"
    hook: str
    scenes: List[Scene] = Field(..., min_length=3, max_length=15)
    metadata: YouTubeMetadata
