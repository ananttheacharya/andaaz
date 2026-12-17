# Deep Capture engine (owner: A)

**Goal:** from a shaky, odd-angle, code-mixed video, produce a Recipe Graph where every field is **evidenced** and **confident**, or else turned into a question for mom. Capture is offline, so accuracy beats latency.

## Pass 0: Preprocess (`andaaz_capture.preprocess`)

1. **Concatenate** the clips: `ffmpeg -f concat -safe 0 -i list.txt -c copy joined.mp4`.
2. **Extract audio:** `ffmpeg -i joined.mp4 -ac 1 -ar 16000 -c:a flac audio.flac`.
3. **Stabilise** for the video models (two-pass vidstab):
   - `ffmpeg -i joined.mp4 -vf vidstabdetect=shakiness=8:accuracy=15 -f null -`
   - `ffmpeg -i joined.mp4 -vf vidstabtransform=smoothing=20,unsharp=5:5:0.8:3:3:0.4,scale=-2:720 -c:v libx264 -crf 20 stab_720p.mp4`
   - Keep the **raw** original for geometry, because stabilisation warps the intrinsics.
4. **Chunk the audio:** voice-activity detection (energy plus a zero-crossing heuristic, or `webrtcvad`) gives chunks of 30 s or less for Saaras, and of 25 MB or less for Deepgram.
5. **Segment and score frames:**
   - Segment by activity (motion energy plus speech activity).
   - Score each frame for sharpness (variance of the Laplacian) and exposure.
   - Store a `frames.parquet` of `t, sharpness, exposure, motion`.
6. **Cache key:** `sha256(joined.mp4)`. Every witness output is keyed by `(sha256, witness, witness_version)`.

## Pass 1: Witnesses

### Witness output envelope
Every witness writes `s3://<bucket>/captures/<capture_id>/witness/<name>.json`:
```json
{
  "witness": "w1_pegasus_segments",
  "witness_version": "1",
  "capture_id": "c_…",
  "model_id": "us.twelvelabs.pegasus-1-5-v1:0",
  "input": {"video_s3": "s3://…/stab_720p.mp4", "sha256": "…"},
  "items": [
    {"t": 72.0, "t_end": 79.5, "kind": "ingredient_add",
     "data": {"ingredient": "sugar", "container": "steel katori", "amount_spoken": "aadhi katori"},
     "confidence": 0.8}
  ],
  "raw_s3": "s3://…/witness/w1_pegasus_segments.raw.json",
  "usage": {"input_tokens": 0, "output_tokens": 0, "media_seconds": 312.4, "cost_usd": 0.17},
  "created_at": "2026-12-18T10:00:00Z"
}
```

| # | Module | Model / service | Notes |
|---|---|---|---|
| W1 | `witnesses/w1_pegasus_segments.py` | Pegasus 1.5, `time_based_metadata` | Definitions are in `segment_definitions.py`. `inputPrompt` must be omitted. `segment_definitions` goes at the top level. Returns `segments[{start_sec, end_sec, <fields>, _definition_id}]`. |
| W2 | `witnesses/w2_pegasus_recipe.py` | Pegasus 1.5, `general` + `responseFormat.json_schema` | A whole-video recipe hypothesis. `message` is a JSON **string**, so parse it. |
| W3 | `witnesses/w3_nova_video.py` | Nova 2 Lite, Converse `video` block (S3) | 30–60 s clips with JSON from a forced `emit` tool. An independent action timeline. |
| W4 | `witnesses/w4_saaras.py` | SageMaker Saaras v3, `codemix` mode, `with_timestamps=true` | Chunks of 30 s or less, with offsets added back. |
| W5 | `witnesses/w5_deepgram.py` | SageMaker Deepgram Nova-3 | `language` is the cook's language, or `multi`. Keyterms come from the ingredient lexicon. Diarization is on. |
| W6 | `witnesses/w6_transcribe.py` | Amazon Transcribe batch | hi-IN/ta-IN/te-IN use `IdentifyMultipleLanguages` + `LanguageOptions`; kn-IN/mr-IN use a single `LanguageCode` + custom vocabulary. |
| W10 (P1) | `witnesses/w10_live_answers.py` | none (reads the capture-mode live session) | Mom's spoken answers during recording, as `author` evidence with timestamps, plus the prompt windows to cut out of W4–W6 before ASR fusion. See [mom-ux.md](mom-ux.md). |
| W7 | `witnesses/w7_geometry.py` | SageMaker async: SAM 3 + DA3 + YAMNet | Runs at W1 `ingredient_add` and `technique` timestamps. Outputs container metrics, fill ml, piece sizes and Lab trajectories. |
| W8 | `witnesses/w8_marengo.py` | Marengo 3.0, `StartAsyncInvoke` | `segmentation.fixed.durationSec=4`, `embeddingOption=[visual,audio,transcription]`. Vectors go into the moment index. |
| W9 | `witnesses/w9_bda.py` | Bedrock Data Automation (P1) | Chapters, text in video, object boxes. |

### Pegasus segment definitions (W1)
Defined in `services/capture/src/andaaz_capture/segment_definitions.py`. The page only documents `string` fields, plus optional `enum`, so every field is a string and we parse numbers ourselves.

| id | Fields |
|---|---|
| `ingredient_add` | `ingredient`, `form` (whole/chopped/grated/powder/paste/liquid), `container`, `amount_spoken`, `amount_visual`, `label_text` |
| `technique` | `name`, `heat` (enum off/low/medium/high), `utensil`, `intensity` |
| `state_change` | `what`, `cue` (e.g. "ghee separates at edges") |
| `utterance_tip` | `quote`, `meaning_en` |
| `prep` | `ingredient`, `action` (chop/grate/grind/soak/knead), `size_hint` |

## Pass 2: Orchestrator (`services/agents/capture_orchestrator`)

A Strands Agent on `us.openai.gpt-6.3-astra` with high reasoning effort, hosted on AgentCore Runtime (`/invocations`, async).

1. **ASR fusion** (deterministic first, LLM for the rest). First drop words inside W10's prompt windows, so the phone's own questions are never read as mom's speech:
   - Align the W4/W5/W6 word lists on time, using 0.3 s buckets plus string similarity.
   - Run a ROVER vote weighted by `confidence × witness_prior[lang]`. The priors come from the bake-off.
   - Words that disagree go to the LLM along with W1/W2 visual context.
2. **Timeline merge:** a single list of `{t, t_end, source, kind, data}`.
3. **Quantity resolution** for each ingredient. The evidence:

   | Method | Source | Typical σ |
   |---|---|---|
   | `speech` | "do chammach" → `quantities.to_ml()` | the unit's range |
   | `geometry` | W7 fill ml | ±15–25% |
   | `vision` | W1 `amount_visual` | wide |
   | `prior` | dish typical ratios (db `dishes_catalog.typical_ratios`) | wide |

   - Combine by inverse-variance weighting.
   - If the methods disagree by more than 2σ, or confidence is below 0.6, create an `open_question`.
   - Convert ml to g with the catalog density.
4. **Tools** (exposed through AgentCore Gateway as MCP; Python in `tools.py`):
   - `inspect_clip(t0, t1, question, schema?)`: Pegasus with `start_time`/`end_time`.
   - `second_opinion(t0, t1, question)`: Nova 2 Lite on a clip.
   - `inspect_frames(ts[], question)`: Astra on sharpest-frame stills (packet labels, texture, colour).
   - `find_moments(text, k)`: Marengo text embedding, cosine against the W8 vectors.
   - `measure(t, object)`: W7.
   - `transcript_window(t0, t1)`: fused transcript.
   - `catalog_lookup(kind, term, lang?)`, `convert(value, unit, ingredient)`, `dish_priors(dish)`.
   - `add_question(question, field_path, t, asset?, priority)`.
5. **Output:** a Recipe Graph that validates against `schemas/recipe_graph.schema.json`, with evidence on every ingredient and step.

## Pass 3: Verifier
- **Fresh context:** an independent agent. It never sees the orchestrator's reasoning, only the graph and the tools.
- **Falsification:** for each claim it asks "what would I see if this were false?", then checks the relevant window with `inspect_clip` or `second_opinion`.
- **Self-consistency:** the ingredients and quantities extraction runs twice (different temperature and frame subsets), and the results are diffed.
- **Output:** a `fixes[]` list (applied) and `new_questions[]`. Questions are capped at 3 in total, prioritised by impact on the outcome, and skip fields already answered in W10.

## Pass 4: Clarify (mom)
- **Question format:** each question has `{question, question_native, t, asset (sharpest frame nearby), clip (±4 s), options? (photos to tap)}`. The app shows the frame large and speaks the question; tapping the frame plays the clip. Mom answers by voice: Transcribe, then an Astra JSON-patch on the graph.
- **On success:** status becomes `verified_by_author`, a new `recipe_versions` row is written, and method becomes `author` for the patched fields.

## Outputs
- **Graph files:** `recipes/<id>/v<n>/graph.json`, `graph.yaml` and `graph.mmd` (Mermaid DAG).
- **Assets:**
  - `assets/<capture_id>/frames/*.jpg`: start, done, portion and texture frames per step.
  - `assets/<capture_id>/clips/*.m4a`: mom's voice per step.
- **Rows:** `recipe_versions`, `recipe_ingredients`, `steps`, `step_edges`, `step_checks`, `open_questions`.

## Cost
- **Ledger:** every call writes to `llm_calls`.
- **Target:** $3–5 for a 15-minute video, plus GPU minutes.
- **Hard stop:** `ANDAAZ_CAPTURE_BUDGET_USD`.
