# Core Pipeline Shared Contracts (v1)

Single source of truth for inter-package Python APIs, HTTP contracts, and file ownership across the `uv` workspace.
All packages target **Python 3.12+**, **Pydantic v2**, and **strict backward compatibility** with `schemas/recipe_graph.schema.json` v1.0 and `db/migrations/0001_init.sql`.

## Hard Invariants (NEVER violate)
1. **GPT-6.3 Astra is ON HOLD.** `ANDAAZ_ENABLE_ASTRA` defaults to `false`. Any call targeting `astra` when `enable_astra=False` MUST raise `AstraDisabledError` without making a network request.
2. **Active reasoning brain:** Amazon Nova 2 Pro (`us.amazon.nova-2-pro-v1:0`) and Amazon Nova 2 Lite (`us.amazon.nova-2-lite-v1:0`) on Bedrock. Optional fallback `nova-2-pro -> nova-2-lite` when `ANDAAZ_NOVA_PRO_FALLBACK_TO_LITE=true`.
3. **Never use AWS profile `lear-deploy`.** Default profile is `bharat-builds` in `us-east-1`.
4. **Never commit media or secrets.** Downloaded videos live in `eval/data/` (gitignored).
5. **Backward-compatible `recipe_graph.schema.json` v1.0:**
   - `meta.source.type` ∈ `{recording, youtube, web, manual}`. Optional `meta.source.modality` ∈ `{video, audio_only}` (default `video`).
   - `quantity.method` ∈ `{speech, geometry, vision, prior, author, import}` (do NOT invent new enum values; store full multi-cue breakdown in `ingredient.evidence[].detail`).
   - `ingredient.prep` supports `{cut, size_mm, size_range_mm, coarseness, nyquist_limited, notes}`.
   - `open_questions` is capped at **5** in final output.
6. **Dependency DAG (no cycles):**
   - Leaf packages: `andaaz_common`, `andaaz_catalog`, `andaaz_metrology`
   - Mid: `andaaz_capture` → (`andaaz_common`, `andaaz_catalog`, `andaaz_metrology`)
   - High: `andaaz_orchestrator` → (`andaaz_common`, `andaaz_catalog`, `andaaz_metrology`, `andaaz_capture`)
   - Eval/CLI: `andaaz_eval`, `tools` → all above.

---

## 1. `andaaz_common` (`services/common/src/andaaz_common/`)

### `config.py`
- `REPO_ROOT: Path` (auto-detected walking upward to `schemas/recipe_graph.schema.json`)
- `class Settings(BaseSettings)` loading `.env` via `pydantic_settings` (with `extra="ignore"`):
  - `aws_profile: str = "bharat-builds"` (env `AWS_PROFILE`) — validator rejects `"lear-deploy"`!
  - `aws_region: str = "us-east-1"`
  - `storage_backend: Literal["local", "s3"] = "local"` (`ANDAAZ_STORAGE_BACKEND`)
  - `local_storage_dir: Path = Path(".andaaz_cache/storage")`
  - `media_bucket: str = ""`
  - `bucket_owner: str = ""`
  - `ledger_path: Path = Path(".andaaz_cache/ledger.sqlite")`
  - `catalog_db_path: Path = Path(".andaaz_cache/catalog.sqlite")`
  - `enable_astra: bool = False` (`ANDAAZ_ENABLE_ASTRA`)
  - `model_astra: str = "us.openai.gpt-6.3-astra"`
  - `model_nova_pro: str = "us.amazon.nova-2-pro-v1:0"`
  - `model_nova_lite: str = "us.amazon.nova-2-lite-v1:0"`
  - `reasoning_model: str = "us.amazon.nova-2-pro-v1:0"`
  - `fast_model: str = "us.amazon.nova-2-lite-v1:0"`
  - `nova_pro_fallback_to_lite: bool = True`
  - `enable_pegasus: bool = False`
  - `model_pegasus: str = "us.twelvelabs.pegasus-1-5-v1:0"`
  - `enable_marengo: bool = False`
  - `model_marengo: str = "us.twelvelabs.marengo-embed-3-0-v1:0"`
  - `enable_transcribe: bool = True`
  - `enable_saaras: bool = False`
  - `enable_deepgram: bool = False`
  - `sm_saaras_endpoint: str = "andaaz-saaras"`
  - `sm_deepgram_endpoint: str = "andaaz-deepgram"`
  - `geometry_backend: Literal["local", "http", "sagemaker"] = "local"`
  - `geometry_url: str = ""`
  - `geometry_token: str = ""`
  - `sm_geometry_endpoint: str = "andaaz-geometry"`
  - `enable_jev: bool = True`
  - `jev_api_url: str = "https://api.typesafe.ai/v1/systemone"`
  - `jev_api_key: str = ""`
  - `jev_model: str = "jev-latest"`
  - `jev_timeout_ms: int = 800`
  - `jev_confidence_floor: float = 0.65`
  - `max_input_tokens: int = 200_000`
  - `session_budget_usd: float = 3.0`
  - `capture_budget_usd: float = 8.0`
- `get_settings() -> Settings`

### `models.py`
- Recipe Graph models (exact JSON Schema v1.0 match, `extra="forbid"`, `model_dump(by_alias=True, exclude_none=True)`):
  - `Evidence`, `Quantity`, `Author`, `Source`, `Meta`, `Prep`, `Ingredient`, `Equipment`, `Intermediate`, `Check`, `TimeRange`, `Duration`, `StepInput`, `DoneWhen`, `StepReference`, `Step`, `Edge` (`from_` aliased to `"from"`), `OpenQuestion`, `WitnessProvenance`, `Provenance`, `RecipeGraph`.
- `load_recipe_graph_schema() -> dict`
- `validate_recipe_graph(graph: dict | RecipeGraph) -> list[str]` (returns list of JSON Schema error strings; empty = valid).
- Witness & capture models:
  - `WitnessUsage(input_tokens=0, output_tokens=0, media_seconds=0.0, cost_usd=0.0)`
  - `WitnessItem(t: float, t_end: float | None = None, kind: str, data: dict[str, Any] = {}, confidence: float | None = None)`
  - `WitnessEnvelope(witness: str, witness_version: str = "1", capture_id: str, model_id: str = "", input: dict[str, Any] = {}, items: list[WitnessItem] = [], raw_uri: str | None = None, status: Literal["done", "skipped", "failed"] = "done", skip_reason: str | None = None, usage: WitnessUsage = WitnessUsage(), created_at: str = ...)`
- ASR models:
  - `WordToken(word: str, start: float, end: float, confidence: float = 0.8, speaker: str | None = None, witness: str = "")`
  - `FusedWord(word: str, start: float, end: float, confidence: float, witnesses: list[str], alternatives: list[dict[str, Any]] = [], conflict: bool = False)`
  - `FusedTranscript(text: str, words: list[FusedWord], conflicts: list[FusedWord], language_mix: str = "unknown")`
- Utensil / scaling models:
  - `UserUtensil(utensil_class: str, label: str, capacity_ml: float, diameter_cm: float | None = None, depth_cm: float | None = None)`
  - `ScaledIngredientNote(ingredient_id: str, factor_raw: float, factor_effective: float, scale_class: str, original_display: str, scaled_display: str, utensil_display: str | None = None)`
  - `ScalingReport(base_servings: float, target_servings: float, raw_ratio: float, graph: RecipeGraph, notes: list[ScaledIngredientNote], warnings: list[str] = [])`
- Decision model:
  - `JevDecision(point: str, answers: dict[str, Any], confidences: dict[str, float], min_confidence: float, provider: Literal["jev", "nova_fallback", "static_rule"], latency_ms: int, raw: dict[str, Any] = {})`

### `storage.py`
- `class StorageBackend(Protocol)`:
  - `put_json(key: str, data: Any) -> str` (returns URI)
  - `get_json(key: str) -> Any`
  - `put_file(key: str, local_path: Path | str) -> str`
  - `get_file(key: str, dest_path: Path | str) -> Path`
  - `exists(key: str) -> bool`
  - `uri_for(key: str) -> str`
  - `cache_key(sha256: str, witness: str, version: str = "1") -> str`
- `LocalStorage(root: Path)` and `S3Storage(bucket: str, region: str = "us-east-1", profile: str | None = None)`
- `make_storage(settings: Settings) -> StorageBackend`

### `ledger.py`
- `class BudgetExceededError(RuntimeError)`
- `class CostLedger`:
  - `__init__(self, path: Path | str | None = None)` (`None` or `":memory:"` → in-memory SQLite)
  - `record_llm_call(*, purpose: str, model_id: str, capture_id: str | None = None, input_tokens: int = 0, output_tokens: int = 0, media_seconds: float = 0.0, cost_usd: float | None = None, latency_ms: int = 0, ok: bool = True, error: str | None = None) -> float`
  - `record_decision(decision: JevDecision, *, capture_id: str | None = None, state_chars: int = 0) -> None`
  - `capture_cost(capture_id: str) -> float`
  - `check_budget(capture_id: str | None, limit_usd: float) -> None`
  - `astra_call_count(capture_id: str | None = None) -> int`
  - `summary(capture_id: str | None = None) -> dict[str, Any]`
- `estimate_cost_usd(model_id: str, input_tokens: int = 0, output_tokens: int = 0, media_seconds: float = 0.0) -> float`

### `bedrock.py`
- `class AstraDisabledError(PermissionError)`
- `class TokenLimitError(ValueError)`
- `class BedrockResponse(BaseModel)`: `text: str`, `reasoning: str | None = None`, `data: dict[str, Any] | None = None`, `tool_uses: list[dict[str, Any]] = []`, `model_id: str`, `input_tokens: int = 0`, `output_tokens: int = 0`, `latency_ms: int = 0`, `cost_usd: float = 0.0`, `stop_reason: str = ""`
- `class BedrockClient`:
  - `__init__(self, settings: Settings | None = None, ledger: CostLedger | None = None, runtime_client: Any = None, dry_run: bool = False)`
  - `assert_model_allowed(model_id: str) -> None` (raises `AstraDisabledError` if `"astra"` in `model_id.lower()` and not `settings.enable_astra`)
  - `converse(self, *, messages: list[dict], model_id: str | None = None, system: str | list[dict] | None = None, purpose: str = "converse", capture_id: str | None = None, max_tokens: int = 4096, temperature: float | None = 0.1, reasoning_effort: Literal["low", "medium", "high"] | None = None, tools: list[dict] | None = None, tool_choice: dict | None = None, json_schema: dict | None = None, schema_name: str = "emit") -> BedrockResponse`
    - When `json_schema` is given: tries forced single tool `emit` (or native `outputConfig.textFormat` with `type="json_schema"`, `structure.jsonSchema.schema=json.dumps(...)` and falls back to forced tool `emit` on `ValidationException`), returning parsed `data`.
    - When `reasoning_effort` is set on Nova 2: passes `additionalModelRequestFields={"reasoningConfig": {"type": "enabled", "maxReasoningEffort": reasoning_effort}}` (note: omit `temperature` when Nova 2 reasoning effort is `"high"` if Bedrock requires it, or handle cleanly).
    - When `model_id` is `model_nova_pro` and raises `AccessDeniedException`/`ResourceNotFoundException`/`ModelNotReadyException` and `nova_pro_fallback_to_lite=True`, retries with `model_nova_lite`.
  - `invoke_json(self, *, prompt: str, json_schema: dict, schema_name: str = "emit", model_id: str | None = None, system: str | None = None, content_blocks: list[dict] | None = None, purpose: str = "invoke_json", capture_id: str | None = None, reasoning_effort: str | None = None, max_tokens: int = 4096) -> BedrockResponse`
  - `invoke_pegasus(self, *, body: dict, purpose: str = "pegasus", capture_id: str | None = None, media_seconds: float = 0.0) -> dict[str, Any]`
  - `start_marengo_async(self, *, video_s3_uri: str, output_s3_uri: str, bucket_owner: str | None = None, capture_id: str | None = None) -> str`
  - `embed_text_marengo(self, *, text: str, capture_id: str | None = None) -> list[float]`
  - `converse_video_block(s3_uri: str | None = None, video_bytes: bytes | None = None, fmt: str = "mp4", bucket_owner: str | None = None) -> dict`
  - `converse_image_block(image_bytes: bytes, fmt: str = "jpeg") -> dict`

### `router.py`
- `class JevRouter`:
  - `__init__(self, settings: Settings | None = None, bedrock: BedrockClient | None = None, ledger: CostLedger | None = None, http_client: httpx.Client | None = None)`
  - `decide(self, *, point: str, state: str | dict[str, Any], questions: dict[str, dict[str, Any]], static_fallback: dict[str, Any], capture_id: str | None = None) -> JevDecision`
    - Calls `POST {settings.jev_api_url}` with `Authorization: Bearer {jev_api_key}`, timeout `jev_timeout_ms / 1000`.
    - If disabled / missing key / timeout / HTTP error / `min_confidence < jev_confidence_floor`: falls back to Nova 2 Lite `invoke_json` (if `bedrock` is present and not `dry_run`); if that fails, uses `static_fallback`.
    - Logs every decision to `ledger`.
  - Convenience methods:
    - `route_tier(state: str, *, needs_strict_schema: bool = False, capture_id: str | None = None) -> JevDecision` (**J1**: returns `tier` ∈ `{nova_lite, nova_pro_low, nova_pro_high}`, `complexity` score)
    - `route_escalation(state: str, *, modality: str = "video", capture_id: str | None = None) -> JevDecision` (**J5**: returns `escalate` ∈ `{accept, inspect_clip, second_opinion, measure, ask_mom}` — in `audio_only` mode maps visual actions to `ask_mom`!)
    - `route_asr_weights(state: str, *, capture_id: str | None = None) -> JevDecision` (**J6**: returns `lang_mix` ∈ `{hi, kn, mr, ta, te, hinglish, kanglish, en, other}`, `keyterm_dense` bool/noul)
    - `classify_answer(state: str, *, capture_id: str | None = None) -> JevDecision` (**J7**: returns `answer_kind` ∈ `{confirm, correct_value, correct_order, unsure}`)

### `quantities.py`
- `class ParsedQuantity(BaseModel)`:
  - `raw: str`
  - `value: float | None = None`
  - `value_lo: float | None = None`
  - `value_hi: float | None = None`
  - `unit_code: str | None = None`
  - `unit_raw: str | None = None`
  - `modifier: str | None = None` (e.g. `"heaped"`, `"level"`, `"packed"`, `"scant"`, `"bhar_ke"`, `"rounded"`)
  - `modifier_factor: float = 1.0`
  - `ml_lo: float | None = None`, `ml_nominal: float | None = None`, `ml_hi: float | None = None`
  - `g_lo: float | None = None`, `g_nominal: float | None = None`, `g_hi: float | None = None`
  - `count: float | None = None`
  - `sigma_ml: float | None = None`
  - `is_vague: bool = False`
  - `is_relative: bool = False`
  - `relative_kind: str | None = None` (e.g. `"same_as_previous"`, `"half_of_previous"`, `"double_of_previous"`)
  - `remainder_text: str = ""`
- `parse_andaaz(text: str, *, units: dict[str, dict] | None = None, density_g_per_ml: float | None = None) -> ParsedQuantity`
- `convert_to_ml_g(value: float, unit_code: str, *, units: dict[str, dict] | None = None, density_g_per_ml: float | None = None, typical_piece_g: float | None = None, modifier_factor: float = 1.0) -> dict[str, float | None]`
- Built-in default unit table matching `db/seeds/units.yaml` so `parse_andaaz` works standalone without needing `andaaz_catalog`, plus accepts any richer unit dict passed in.

### `scaler.py`
- `scale_recipe(graph: RecipeGraph, target_servings: float, *, ingredient_meta: dict[str, dict] | None = None, user_utensils: list[UserUtensil] | None = None, target_pan_diameter_cm: float | None = None) -> ScalingReport`
- `round_kitchen_qty(value: float, unit: str) -> tuple[float, str]` (e.g. `1.3748, "tsp" -> (1.5, "1½ tsp")`)
- `render_in_utensils(ml: float, user_utensils: list[UserUtensil], *, preferred_class: str | None = None) -> str | None`

---

## 2. `andaaz_catalog` (`services/catalog/src/andaaz_catalog/`)
- `CatalogStore(seeds_dir: Path | None = None, db_path: Path | str | None = None)` (defaults to `REPO_ROOT/db/seeds` and `:memory:` or `settings.catalog_db_path`; auto-rebuilds if YAML mtime/hash changes).
- `LookupHit(BaseModel)`: `id: str`, `name: str`, `score: float` (0–100), `matched_term: str`, `record: dict[str, Any]`
- Methods:
  - `lookup_ingredient(query: str, *, lang: str | None = None, limit: int = 5, min_score: float = 60.0) -> list[LookupHit]`
  - `lookup_dish(query: str, *, lang: str | None = None, limit: int = 5, min_score: float = 60.0) -> list[LookupHit]`
  - `lookup_unit(query: str, *, lang: str | None = None, limit: int = 5, min_score: float = 65.0) -> list[LookupHit]`
  - `lookup_utensil(query: str, *, lang: str | None = None, limit: int = 5, min_score: float = 60.0) -> list[LookupHit]`
  - `lookup_technique(query: str, *, lang: str | None = None, limit: int = 5, min_score: float = 60.0) -> list[LookupHit]`
  - `get_ingredient(ing_id: str) -> dict[str, Any] | None`
  - `get_dish(dish_id: str) -> dict[str, Any] | None`
  - `get_unit(code: str) -> dict[str, Any] | None`
  - `get_density(ing_id: str, form: str | None = None) -> float | None`
  - `all_units_map() -> dict[str, dict[str, Any]]`
  - `ingredient_meta_map() -> dict[str, dict[str, Any]]`
  - `export_keyterms(langs: list[str] | None = None, limit: int = 500) -> list[str]`
  - `stats() -> dict[str, int]`
  - `validate_seeds() -> list[str]`

---

## 3. `andaaz_metrology` (`services/ml/metrology/src/andaaz_metrology/`) & Geometry Worker HTTP Contract
- `POST /invocations` (and `POST /measure`) accepts JSON `GeometryRequest`:
  ```json
  {
    "image_b64": "<jpeg/png base64>",
    "clip_frames_b64": ["<optional jpeg b64>"],
    "clip_timestamps": [1.0, 1.5],
    "task": "all | container | grain | color | pour | anchors",
    "object_prompt": "steel katori with sugar",
    "ingredient_hint": "sugar",
    "utensil_hint": "katori",
    "bbox_xyxy": [100, 120, 320, 300],
    "roi_bbox_xyxy": null,
    "known_mm_per_px": null,
    "expected_feature_mm": null,
    "viscosity_class": "water | milk | oil | ghee | batter | honey",
    "hand_landmarks_px": null,
    "anchor_detections": []
  }
  ```
- Returns JSON `GeometryResponse`:
  ```json
  {
    "backend": "cpu | gpu_sam_da3",
    "scale": { "mm_per_px": 0.42, "sigma_mm_per_px": 0.06, "confidence": 0.72, "anchors_used": [...] },
    "container": { "utensil_class": "katori", "diameter_cm": 10.1, "height_cm": 4.4, "capacity_ml": 152.0, "fill_fraction": 0.5, "fill_ml": 72.0, "sigma_ml": 14.0, "confidence": 0.75 },
    "hand_volume": { "mutthi_ml": 52.0, "sigma_ml": 11.0, "palm_width_mm": 82.0, "confidence": 0.7 },
    "grain": { "mode": "granular_fft | macroscopic_watershed | nyquist_limited", "p10_mm": null, "p50_mm": 0.65, "p90_mm": null, "nyquist_min_mm": 1.05, "nyquist_limited": true, "sharpness_laplacian": 180.0, "coarseness": "fine", "cut_class": null, "confidence": 0.25, "notes": "..." },
    "pour": { "ml": 18.0, "sigma_ml": 7.0, "duration_s": 2.4, "method": "stream_integration | fill_delta | scoop_count", "scoop_count": null, "confidence": 0.45 },
    "color": { "lab": [62.1, 11.8, 27.4], "white_balance_gains": [1.02, 1.0, 0.96], "specular_fraction": 0.04 },
    "warnings": []
  }
  ```
- `GET /ping` (and `GET /health`) returns `{"status": "ok", "backend": "cpu | gpu_sam_da3", "device": "cpu | cuda"}`.
- Direct Python API in `andaaz_metrology.measure`: `measure_request(req: GeometryRequest) -> GeometryResponse`.
- Color helper: `andaaz_metrology.color.ciede2000(lab1, lab2) -> float`, `doneness_progress(now_lab, start_lab, done_lab) -> float`.

---

## 4. `andaaz_capture` (`services/capture/src/andaaz_capture/`)
- `preprocess.preprocess_input(sources: list[Path | str], work_dir: Path, *, stabilize: bool = True, frame_sample_fps: float = 1.0) -> PreprocessResult`
  - Handles local video, multiple video clips, local audio/voice note (`.m4a/.mp3/.wav/.ogg/.opus/.flac`), AND YouTube URLs (`http://`/`https://`).
  - `PreprocessResult` includes: `capture_id`, `sha256`, `modality: Literal["video", "audio_only"]`, `source_type: Literal["recording", "youtube"]`, `source_uri`, `duration_s`, `raw_video_path: Path | None`, `stab_video_path: Path | None`, `audio_path: Path`, `audio_chunks: list[AudioChunk]`, `frames_index: list[FrameMetric]`, `captions_path: Path | None`, `metadata: dict`.
  - `extract_sharpest_frame(result: PreprocessResult, t: float, window_s: float = 1.5, out_path: Path | None = None, use_raw: bool = True) -> tuple[float, Path]`
  - `extract_clip(video_path: Path, t0: float, t1: float, out_path: Path) -> Path`
- `asr_fusion.fuse_transcripts(witnesses: list[WitnessEnvelope], *, witness_weights: dict[str, float] | None = None, router: JevRouter | None = None, capture_id: str | None = None) -> FusedTranscript`
- `witnesses.runner.run_witnesses(prep: PreprocessResult, *, settings: Settings, storage: StorageBackend, bedrock: BedrockClient | None, catalog: CatalogStore, ledger: CostLedger | None = None, languages: list[str] | None = None, enabled_only: set[str] | None = None, transcript_override: str | None = None, mock: bool = False) -> dict[str, WitnessEnvelope]`
- `persist.persist_recipe_bundle(graph: RecipeGraph, out_dir: Path, *, prep: PreprocessResult | None = None) -> dict[str, Path]` (writes `graph.json`, `graph.yaml`, `graph.mmd`, `recipe.md`, and extracts step start/done frames + audio clips if `prep` is given).

---

## 5. `andaaz_orchestrator` (`services/agents/capture_orchestrator/src/andaaz_orchestrator/`)
- `fusion.fuse_ingredient_quantity(cues: list[QuantityCue], *, density_g_per_ml: float | None = None, reference_ml: dict[str, float] | None = None, relative_ref: str | None = None, relative_factor: float = 1.0) -> FusedQuantity` (log-normal inverse-variance fusion, >2σ conflict detection).
- `orchestrator.build_recipe_graph(witnesses: dict[str, WitnessEnvelope], *, catalog: CatalogStore, settings: Settings, bedrock: BedrockClient | None = None, router: JevRouter | None = None, prep: PreprocessResult | None = None, dish_hint: str | None = None, servings_hint: float | None = None, languages: list[str] | None = None, offline: bool = False) -> RecipeGraph`
- `verifier.verify_recipe_graph(graph: RecipeGraph, *, catalog: CatalogStore, witnesses: dict[str, WitnessEnvelope] | None = None, bedrock: BedrockClient | None = None, settings: Settings | None = None, offline: bool = False, max_questions: int = 5) -> VerificationResult` (returns `graph`, `fixes`, `violations`, `self_consistency_diffs`, `passed`).
- `clarify.apply_answers(graph: RecipeGraph, answers: list[dict[str, Any]], *, catalog: CatalogStore, router: JevRouter | None = None, bedrock: BedrockClient | None = None, offline: bool = False) -> ClarifyResult`
- `pipeline.run_capture_pipeline(source: str | Path | list[str | Path], *, out_dir: Path | None = None, settings: Settings | None = None, dish_hint: str | None = None, servings_hint: float | None = None, languages: list[str] | None = None, verify: bool = True, enabled_witnesses: set[str] | None = None, preloaded_witnesses: dict[str, WitnessEnvelope] | None = None, transcript_override: str | None = None, offline: bool = False, mock: bool = False) -> PipelineResult`

---

## 6. `andaaz_eval` (`eval/src/andaaz_eval/`)
- `metrics.score_recipe(pred: RecipeGraph, gt: dict[str, Any], *, catalog: CatalogStore) -> RecipeScore`
- `metrics.score_scaling(graph: RecipeGraph, *, catalog: CatalogStore) -> ScalingSanityResult`
- `metrics.compute_ece(confidences: list[float], correct: list[bool], n_bins: int = 10) -> float`
- `runner.run_eval(manifest_path: Path, *, config_name: str = "F", offline: bool = True, out_dir: Path | None = None) -> EvalReport`
- `runner.run_ablation(manifest_path: Path, *, configs: list[str] | None = None, offline: bool = True, out_dir: Path | None = None) -> AblationReport`
