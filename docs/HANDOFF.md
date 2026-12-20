# Andaaz core pipeline — handoff (2026-12-17)

State of `main` at `45fede4`: **691 tests passing, `ruff` clean, ~27k lines of Python** across 5 packages (plus ~24k lines of YAML seed data). The build stopped because the Antigravity quota ran out mid-Wave 2, so the **eval suite and CLI were not built**; everything else is committed and pushed.

## What is done

| Package | Path | What it does | Status |
|---|---|---|---|
| `andaaz_common` | `services/common` | Settings (Astra hard-blocked via `ANDAAZ_ENABLE_ASTRA=false`, `lear-deploy` rejected), Pydantic v2 models, local/S3 storage, SQLite cost + decision ledger (per-capture and session budgets), Bedrock client (Nova 2 Pro/Lite, Pegasus/Marengo), Jev router (J1/J5/J6/J7 + fallback chain), Indic *andaaz* parser (*dedh, dhai, paune, sawa, mutthi bhar, chutki bhar, bhar ke …*), non-linear culinary autoscaler | ✅ done, tests green |
| `andaaz_catalog` | `services/catalog` + `db/seeds` | 320 dishes (211 with ratio priors), 359 ingredients, 65 units, 60 utensils, 52 techniques, ~10.5k multilingual aliases; SQLite FTS5 + phonetic/fuzzy lookup; Aurora seed SQL generator. Sources in `db/seeds/SOURCES.md` | ✅ done |
| `andaaz_metrology` | `services/ml/metrology` | Rim-ellipse fitting (Fitzgibbon/RANSAC), analytic volumes with σ, hand-biometric + utensil scale anchors, watershed + 2D-FFT grain/cut-size estimator with Nyquist blur guard, pour-rate physics, CIEDE2000 | ✅ done (10 synthetic tests) |
| Geometry worker | `services/ml/geometry_container`, `notebooks/colab_geometry_worker.ipynb` | FastAPI worker for SageMaker / Colab A100 (SAM 3 + Depth Anything 3) | ✅ written; **never run on a real GPU** |
| `andaaz_capture` | `services/capture` | Pass 0 preprocessor (ffmpeg/vidstab, VAD, frame scorer, voice-note path), ROVER ASR fusion, witnesses W0–W8 (captions, Pegasus ×2, Nova video, Saaras, Deepgram, Transcribe, geometry, Marengo) with caching + mocks, bundle persistence | ✅ done |
| `andaaz_orchestrator` | `services/agents/capture_orchestrator` | Log-normal multi-cue quantity fusion, multilingual speech/quantity extractor, timeline merger, catalog resolver, Pass 2 orchestrator (Jev + Nova 2 Pro/Lite), Pass 3 adversarial verifier (≤5 questions, sanity bounds, DAG check), Pass 4 clarify, `run_capture_pipeline(...)` | ✅ done |
| Spikes | `spikes/` | Live-API probe scripts (Pegasus, Nova video, Nova Pro reasoning, Transcribe, Jev) | ✅ written; **none run live yet** |
| Eval data | `eval/manifests`, `eval/labels`, `eval/fixtures` | 19 metadata-verified YouTube entries, 10 grounded labels, 5 offline worst-case fixtures, 52-case Jev routing benchmark, 4 CC-licensed Wikimedia clips (raw media is gitignored in `eval/data/videos/`) | ✅ data only |

## What is NOT done

1. **`andaaz_eval`** (`eval/src/andaaz_eval/` is an empty `__init__.py`, `eval/tests/` is empty). Still to build: Ingredient F1, quantity APE / log-error, Kendall τ step order, Nyquist-honesty, ECE calibration, scaling sanity, WER/CER, ablation A–F, Jev 52-case benchmark runner. Specs: `docs/eval.md`; data is ready in `eval/`.
2. **CLI** — `pyproject.toml` declares `andaaz = "tools.cli:app"` but `tools/cli.py` does not exist, so the `andaaz` entry point is broken. Planned commands: `ingest`, `scale`, `clarify`, `catalog`, `eval`, `doctor`, `setup-aws`. Quickest path today: call `run_capture_pipeline(...)` from Python.
3. **Wave 3 adversarial code review** (fresh Opus + second-model review of everything) — not started.
4. **Live validation** — nothing has touched real AWS, Jev, or a GPU yet. All 691 tests are offline/mocked/synthetic.
5. YouTube raw video downloads were blocked (HTTP 429 / bot check). Real-footage smoke tests only have the 4 Wikimedia clips; the 19 YouTube entries have metadata + description-derived labels but no media.

## Credentials / setup needed before live runs

Nothing secret is in the repo. Copy `.env.example` → `.env` (gitignored).

- **AWS**: `aws configure --profile bharat-builds` (region `us-east-1`), an S3 bucket in `us-east-1` (Pegasus 1.5 + Transcribe need it), Bedrock access to Nova 2 Pro/Lite. Do **not** use the `lear-deploy` profile (rejected in code).
- **Jev**: `JEV_API_KEY` (TypeSafe AI, `POST https://api.typesafe.ai/v1/systemone`) or `OPENROUTER_API_KEY`. Without it the router falls back to Nova / static rules.
- **Colab A100 (optional)**: open `notebooks/colab_geometry_worker.ipynb`, run it, paste the tunnel URL into the geometry endpoint setting. Without it, geometry runs on CPU with lower confidence.
- **Astra stays off** (`ANDAAZ_ENABLE_ASTRA=false`). Nova 2 Pro is the reasoning model in the meantime.

## Suggested next steps (in order)

1. `uv sync && uv run pytest services eval` to confirm the baseline (691 pass).
2. Configure AWS + Jev keys, then run the `spikes/` scripts one by one to confirm the live APIs behave the way the clients assume.
3. Run `run_capture_pipeline` on the 4 clips in `eval/data/videos/` (re-fetch from the URLs in `eval/manifests/cc_handheld_videos.yaml` if the folder is empty on a new machine) and the 5 offline fixtures.
4. Build `andaaz_eval` + `tools/cli.py`. The scorers are pure functions over `RecipeGraph` vs `eval/labels/*.recipe.yaml`, so this can be parallelized cleanly.
5. Run the adversarial review (Wave 3), then the ablation table on the labelled set.

## Conventions worth knowing

- Cross-package contracts live in `docs/core-pipeline-contracts.md`; the `recipe_graph` schema changes are additive and backward-compatible.
- Budgets: `$3` per session, `$8` per capture (`session_budget_usd`, `capture_budget_usd`), enforced in the ledger before every Bedrock call.
- Media and secrets are gitignored (`eval/data/`, `.env`); a pre-commit check during the build confirmed none were staged.

## Update 2026-12-21: sharing a recipe as a link

Branch `claude/share-links-plan`: live on the server since 21 Dec ~03:45 IST, not yet merged to main. Two sample recipes (Black tea, Authentic German Potato Salad, `"sample": true`) show in every account. Backups and rollback: share-links.md, "Deployed to the live server". Plan, decisions and test status: [share-links.md](share-links.md).

- **Server (`tools/api.py`, `tools/auth.py`):** recipes are private to their owner; share links (create, turn off, accept, remove); the sign-in-free `/r/{token}` page; `role` on `/recipes`. 14 tests in `tools/test_api_share.py`.
- **App:** Share recipe button, opens `/r/` links, create account with the emailed code.
- **Cognito:** self sign-up was already on in the live pool and the template; no AWS change was needed.
- **Left to do:** merge the branch to main (the server runs it already), install the new app on phones, and have a second account accept a link.
