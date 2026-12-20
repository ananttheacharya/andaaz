"""End-to-end capture entrypoint: media (or cached witnesses) -> verified Recipe Graph bundle.

``run_capture_pipeline`` runs Pass 0 (preprocess) and Pass 1 (witnesses) through ``andaaz_capture``
unless ``preloaded_witnesses`` are given (eval, ablation, fixtures), then Pass 2 (orchestrator),
optionally Pass 3 (verifier) and persistence. ``andaaz_capture`` is imported lazily so this
package works, and is testable, on cached witnesses alone.

Hard invariant: with ``ANDAAZ_ENABLE_ASTRA=false`` the ledger must show zero Astra calls for the
capture, or the run fails loudly.
"""

from __future__ import annotations

import json
import logging
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from andaaz_common.config import Settings, get_settings
from andaaz_common.ledger import CostLedger
from andaaz_common.models import RecipeGraph, WitnessEnvelope, validate_recipe_graph

from .finalize import transcript_segments
from .lexicon import slugify
from .orchestrator import build_recipe_graph_with_context
from .timeline import coerce_envelopes, detect_modality, usable
from .verifier import VerificationResult, verify_recipe_graph

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient
    from andaaz_common.router import JevRouter

log = logging.getLogger(__name__)


class AstraInvariantError(RuntimeError):
    """Astra was called for a capture while ``ANDAAZ_ENABLE_ASTRA`` is false."""


class PipelineResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    capture_id: str
    modality: Literal["video", "audio_only"]
    graph: RecipeGraph
    verification: VerificationResult | None = None
    witnesses: dict[str, WitnessEnvelope] = Field(default_factory=dict)
    bundle_paths: dict[str, Path] = Field(default_factory=dict)
    cost_summary: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    transcript: list[dict[str, Any]] = Field(default_factory=list)  # timed sentences, for the finalize pass


def _filter(witnesses: dict[str, WitnessEnvelope], enabled: set[str] | None) -> dict[str, WitnessEnvelope]:
    if enabled is None:
        return witnesses
    wanted = {w.lower() for w in enabled}

    def keep(name: str) -> bool:
        lowered = name.lower()
        prefix = lowered.split("_", 1)[0]
        return lowered in wanted or prefix in wanted

    return {name: env for name, env in witnesses.items() if keep(name)}


def run_capture_pipeline(
    source: str | Path | list[str | Path] | None,
    *,
    out_dir: Path | None = None,
    settings: Settings | None = None,
    dish_hint: str | None = None,
    servings_hint: float | None = None,
    languages: list[str] | None = None,
    verify: bool = True,
    enabled_witnesses: set[str] | None = None,
    preloaded_witnesses: Mapping[str, WitnessEnvelope | dict[str, Any]] | None = None,
    transcript_override: str | None = None,
    offline: bool = False,
    mock: bool = False,
    catalog: CatalogStore | None = None,
    bedrock: BedrockClient | None = None,
    router: JevRouter | None = None,
    ledger: CostLedger | None = None,
    modality_override: Literal["video", "audio_only"] | None = None,
) -> PipelineResult:
    """Capture -> witnesses -> Recipe Graph -> (verify) -> (bundle). Always returns a valid graph."""
    settings = settings or get_settings()
    if catalog is None:
        from andaaz_catalog import CatalogStore

        catalog = CatalogStore()
    if ledger is None:
        ledger = getattr(bedrock, "ledger", None) if bedrock is not None else None
        if ledger is None:
            ledger = CostLedger(None)
    warnings: list[str] = []
    prep: Any = None

    if preloaded_witnesses is not None:
        witnesses = _filter(coerce_envelopes(preloaded_witnesses), enabled_witnesses)
        live = {n: e for n, e in witnesses.items() if usable(e)}
        capture_id = next((e.capture_id for e in witnesses.values() if e.capture_id), None) or _capture_id(source)
        modality = modality_override or detect_modality(live)
    else:
        if source is None:
            raise ValueError("source is required unless preloaded_witnesses are given")
        prep, witnesses = _run_capture(source, out_dir=out_dir, settings=settings, catalog=catalog,
                                       bedrock=None if offline else bedrock, ledger=ledger, languages=languages,
                                       enabled_witnesses=enabled_witnesses, transcript_override=transcript_override,
                                       mock=mock)
        capture_id = prep.capture_id
        modality = modality_override or prep.modality

    build = build_recipe_graph_with_context(
        witnesses, catalog=catalog, settings=settings, bedrock=bedrock, router=router, prep=prep,
        dish_hint=dish_hint, servings_hint=servings_hint, languages=languages, offline=offline,
        modality=modality, transcript_override=transcript_override,
    )
    warnings += build.warnings
    if transcript_override is None and not any(
            usable(e) for n, e in witnesses.items() if n not in ("w7_geometry", "w8_marengo")):
        warnings.append("no speech or video witness produced evidence (offline, or AWS/ASR not configured); "
                        "the recipe is built from geometry alone and will be empty")
    graph = build.graph
    verification: VerificationResult | None = None
    if verify:
        verification = verify_recipe_graph(graph, catalog=catalog, witnesses=witnesses, bedrock=bedrock,
                                           settings=settings, offline=offline)
        graph = verification.graph
        warnings += [f"verifier: {v.code} {v.path} {v.message}" for v in verification.violations
                     if v.severity == "error" and not v.auto_fixed]
    errors = validate_recipe_graph(graph)
    if errors:  # pragma: no cover - both passes guarantee validity
        raise RuntimeError(f"pipeline produced an invalid Recipe Graph: {errors[:3]}")
    # Captions that are only "[Music]" count as evidence above, yet name nothing: say so instead of a silent blank recipe.
    if not graph.ingredients and not any("will be empty" in w for w in warnings):
        warnings.append("the recipe came out empty: nothing heard or seen named an ingredient "
                        "(a music-only video, or the speech and video models are off)")

    bundle: dict[str, Path] = {}
    if out_dir is not None:
        bundle = _persist(graph, Path(out_dir), prep, warnings)

    if bedrock is not None and getattr(bedrock, "ledger", None) is not None and bedrock.ledger is not ledger:
        warnings.append("bedrock ledger differs from pipeline ledger; cost summary uses the bedrock ledger")
        ledger = bedrock.ledger
    summary = ledger.summary(capture_id)
    if not settings.enable_astra and ledger.astra_call_count(capture_id) != 0:
        raise AstraInvariantError(f"capture {capture_id!r} made Astra calls while ANDAAZ_ENABLE_ASTRA=false")
    summary["witness_cost_usd"] = round(sum(float(e.usage.cost_usd or 0.0) for e in witnesses.values()), 6)
    summary["enrichment"] = {k: v for k, v in build.enrichment.items()
                             if k in ("status", "tier", "model_id", "nova_text_only")}
    summary["enrichment"]["probes"] = [
        {"ingredient": p.get("ingredient"), "action": p.get("action")} for p in build.enrichment.get("probes", [])
    ]
    summary["enrichment"]["tool_calls"] = [t.get("tool") for t in build.enrichment.get("tool_calls", [])]
    fused = build.timeline.transcript
    return PipelineResult(capture_id=capture_id, modality=modality, graph=graph, verification=verification,  # type: ignore[arg-type]
                          witnesses=witnesses, bundle_paths=bundle, cost_summary=summary, warnings=warnings,
                          transcript=transcript_segments(fused.words) if fused is not None else [])


def _capture_id(source: Any) -> str:
    if isinstance(source, list | tuple) and source:
        source = source[0]
    stem = Path(str(source)).stem if source else "capture"
    return f"c_{slugify(stem, fallback='capture')[:48]}"


def _run_capture(
    source: str | Path | list[str | Path],
    *,
    out_dir: Path | None,
    settings: Settings,
    catalog: CatalogStore,
    bedrock: BedrockClient | None,
    ledger: CostLedger,
    languages: list[str] | None,
    enabled_witnesses: set[str] | None,
    transcript_override: str | None,
    mock: bool,
) -> tuple[Any, dict[str, WitnessEnvelope]]:
    try:
        from andaaz_capture.preprocess import preprocess_input  # type: ignore[import-not-found]
        from andaaz_capture.witnesses.runner import run_witnesses  # type: ignore[import-not-found]
    except ImportError as err:
        raise RuntimeError(
            "andaaz_capture (preprocess + witnesses.runner) is required to capture media; "
            "pass preloaded_witnesses to run on cached witnesses"
        ) from err
    from andaaz_common.storage import make_storage

    sources = source if isinstance(source, list) else [source]
    work_dir = Path(out_dir) / "work" if out_dir is not None else Path(tempfile.mkdtemp(prefix="andaaz_capture_"))
    work_dir.mkdir(parents=True, exist_ok=True)
    prep = preprocess_input(sources, work_dir)
    storage = make_storage(settings)
    witnesses = run_witnesses(
        prep, settings=settings, storage=storage, bedrock=bedrock, catalog=catalog, ledger=ledger,
        languages=languages, enabled_only=enabled_witnesses, transcript_override=transcript_override, mock=mock,
    )
    return prep, coerce_envelopes(witnesses)


def _persist(graph: RecipeGraph, out_dir: Path, prep: Any, warnings: list[str]) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from andaaz_capture.persist import persist_recipe_bundle  # type: ignore[import-not-found]
    except ImportError:
        persist_recipe_bundle = None
    if persist_recipe_bundle is not None:
        try:
            return {k: Path(v) for k, v in persist_recipe_bundle(graph, out_dir, prep=prep).items()}
        except Exception as err:
            warnings.append(f"persist_recipe_bundle failed, writing graph.json only: {err}"[:300])
    path = out_dir / "graph.json"
    path.write_text(json.dumps(graph.to_json_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    mermaid = out_dir / "graph.mmd"
    lines = ["flowchart TD"]
    lines += [f'  {s.id}["{s.index + 1}. {(s.title or s.id).replace(chr(34), chr(39))}"]' for s in graph.steps]
    arrows = {"sequence": "-->", "parallel_ok": "-.->", "waits_for": "==>"}
    lines += [f"  {e.from_} {arrows[e.kind]} {e.to}" for e in graph.edges]
    mermaid.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"graph.json": path, "graph.mmd": mermaid}
