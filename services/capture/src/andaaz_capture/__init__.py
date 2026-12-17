"""Deep Capture: Pass 0 preprocessing, Pass 1 witnesses, ASR fusion and recipe persistence."""

from .asr_fusion import (
    DEFAULT_WITNESS_PRIORS,
    extract_word_tokens,
    fuse_transcripts,
    transcript_window,
)
from .persist import persist_recipe_bundle, render_mermaid_dag, render_recipe_markdown
from .preprocess import (
    AudioChunk,
    FrameMetric,
    PreprocessResult,
    extract_audio_clip,
    extract_clip,
    extract_sharpest_frame,
    preprocess_input,
)
from .segment_definitions import SEGMENT_DEFINITIONS

__all__ = [
    "DEFAULT_WITNESS_PRIORS",
    "SEGMENT_DEFINITIONS",
    "AudioChunk",
    "FrameMetric",
    "PreprocessResult",
    "extract_audio_clip",
    "extract_clip",
    "extract_sharpest_frame",
    "extract_word_tokens",
    "fuse_transcripts",
    "persist_recipe_bundle",
    "preprocess_input",
    "render_mermaid_dag",
    "render_recipe_markdown",
    "transcript_window",
]
