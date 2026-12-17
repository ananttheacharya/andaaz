"""Deep Capture Pass 2-4: log-normal multi-cue fusion, orchestrator, adversarial verifier, clarify."""

from .checks_compiler import compile_step_checks
from .clarify import ClarifyResult, apply_answers, classify_answer_text
from .fusion import (
    FusedQuantity,
    QuantityCue,
    calibrate_hand_cue,
    calibrate_unit_cue,
    fuse_grain_prep,
    fuse_ingredient_quantity,
    relative_cue,
    sum_split_quantities,
)
from .orchestrator import (
    PIPELINE_VERSION,
    BuildResult,
    build_recipe_graph,
    build_recipe_graph_with_context,
)
from .pipeline import AstraInvariantError, PipelineResult, run_capture_pipeline
from .resolver import IngredientResolver, get_resolver
from .speech_extractor import SpeechExtraction, SpeechMention, extract_speech
from .timeline import ExtractedMention, MergedTimeline, merge_witnesses
from .tools import OrchestratorToolchain
from .verifier import VerificationResult, VerificationViolation, verify_recipe_graph

__all__ = [
    "PIPELINE_VERSION",
    "AstraInvariantError",
    "BuildResult",
    "ClarifyResult",
    "ExtractedMention",
    "FusedQuantity",
    "IngredientResolver",
    "MergedTimeline",
    "OrchestratorToolchain",
    "PipelineResult",
    "QuantityCue",
    "SpeechExtraction",
    "SpeechMention",
    "VerificationResult",
    "VerificationViolation",
    "apply_answers",
    "build_recipe_graph",
    "build_recipe_graph_with_context",
    "calibrate_hand_cue",
    "calibrate_unit_cue",
    "classify_answer_text",
    "compile_step_checks",
    "extract_speech",
    "fuse_grain_prep",
    "fuse_ingredient_quantity",
    "get_resolver",
    "merge_witnesses",
    "relative_cue",
    "run_capture_pipeline",
    "sum_split_quantities",
    "verify_recipe_graph",
]
