# AGENTS.md: read this before you start

Two people build Andaaz at the same time, each with their own AI coding agent. This file is how the two agents know what the other side is doing. It is the single source: `CLAUDE.md` only points here, so any agent (Claude, Codex, Gemini, Cursor) reads the same thing.

**Every agent working in this repo must:**
1. `git pull` and read this whole file before starting a task.
2. Update **your own side's** status block below when you start something, finish it, or change something the other side depends on.
3. Commit changes to this file on their own, with the message `AGENTS.md: <what changed>`, and push them with your work. Edit only your own side's block, plus an entry in the contract log, so the two sides don't get merge conflicts here.
4. Write anything the other side must act on under **Asks for the other side**, not just in chat.

## Who owns what

| Side | Person | Owns (edit freely) | Main dirs |
|---|---|---|---|
| **Learner side**: classic + live cooking, on-device camera checks (OpenCV) | Parth | everything the child sees and hears | `android/app/src/main/java/app/andaaz/learner/`, `.../live/`, `.../vision/`, `android/app/src/test/.../vision/` |
| **Recipe-making side**: mom records, pipeline builds the recipe graph | teammate (put your name here) | capture, witnesses, orchestrator, metrology, mom's screens | `services/`, `tools/api.py` (capture routes), `android/.../capture/`, `android/.../ui/screens/` (mom), `db/`, `eval/` |

Shared (change only with a note in the contract log): `schemas/`, `tools/api.py` recipe routes, `android/.../data/` (models and parsing), `docs/`.

## The contract between the two sides

The learner app reads one thing from the recipe side: the **Recipe Graph** (`schemas/recipe_graph.schema.json`), served by `GET /recipes` and `GET /recipes/{id}?servings=` in `tools/api.py` and parsed in `android/.../data/HttpRepository.kt`.

The camera checks in live mode depend on these fields of a step's `checks[]`:

| Field | Used for |
|---|---|
| `kind: "portion"`, `target.ml`, `tolerance.rel`, `target.ingredient` | Fill line in the learner's bowl. Shown only for 25–95 % of the bowl's capacity: the weighed demo katori (260 ml, about 65–247 ml) or the bowl ARCore measured; smaller amounts are spoon-measured. If a step has both a portion and a doneness check, doneness wins. |
| `kind: "doneness"`, `target.color_ref_lab` (3 numbers, CIE Lab), `tolerance.delta_e` | "Looks like mom's colour" and "getting darker than mom's". |

If you rename, remove or change the meaning of any of these, write it in the contract log first and tell the other side.

### Contract log (newest first)
- 2026-12-19, learner: AI bowl scan on `claude/bowl-ai`. The phone sends its empty-bowl scan views (JPEG, intrinsics, ARCore pose, rim circle, recorded `table_y`) to a laptop worker on 127.0.0.1:8001 over `adb reverse`. Learner-only; no recipe graph, mom flow or AWS change.
- 2026-12-19, learner: documenting the proposed AI bowl scan in `docs/learner-bowl-ai.md`. No runtime, recipe graph or upload change.
- 2026-12-19, recipe: mom's questions no longer contain ml or g (`spoken_amount`). A W7 colour measured with `white_balance_reference: "self"` stays evidence only and is never written to `color_ref_lab`. The region is us-east-1, not Sydney.
- 2026-12-18, learner: no graph changes. The live fill check uses the tighter of `tolerance.rel` and ±15% for a match. The recipe can still request a narrower band.
- 2026-12-18, learner: `color_ref_lab` must be measured with surround white balance (`andaaz_metrology.color.mean_lab(..., reference_mask=surround_reference_mask(...))`, PR #5). Recipes measured the old way give wrong doneness matches. **Recipe side: re-measure existing recipes.**

## Rules both sides keep
- **Mom-side UX** (`docs/mom-ux.md`, branch `claude/mom-ux-spec`): mom only records and talks. No ml, no settings on her side, and the level indicator is a guide only. The learner side may show ml and ask about the bowl, but mom's side never does.
- **Never push to `main`.** Work on a branch and merge through a PR.
- Never commit secrets (`~/.gradle/gradle.properties` holds the API keys) or `android/gradle/gradle-daemon-jvm.properties`.
- AWS: everything runs in **us-east-1** (profile `bharat-builds`); see `docs/aws-setup.md`. Pegasus 1.5 and Marengo 3.0 are served only through `us.`/`eu.` inference profiles, so Sydney can't run the pipeline.

## Build and test
- Python: `PYTHONUTF8=1 uv run pytest tools services -q -p no:warnings`
- API: `uv run uvicorn tools.api:app --host 127.0.0.1 --port 8000`, and for a phone over USB, `adb reverse tcp:8000 tcp:8000`
- Android, from `android/`: `./gradlew :app:testDebugUnitTest` (vision tests run on the JVM with desktop OpenCV) and `./gradlew :app:installDebug`
- The app has one launcher icon, **Andaaz** (package `app.andaaz`). First launch asks Record or Cook and remembers it (`Prefs.side`); each home has a link to switch.

## Branches and PRs
| Branch | PR | What | Side |
|---|---|---|---|
| `integration/ultra-merge` | #6 | Merged #1–#5 into `main` | both |
| `claude/back-arrow` | #7 | Back arrow on screens below a home (merged) | learner |
| `visual` | none | Plan v5 docs (Jev model routing) | recipe |

#1–#5 were merged through #6 and are closed. Start new work from `main`.

## Status

### Learner side (Parth)
_Updated 2026-12-19_
- **AI plan:** [Standalone implementation guide](docs/learner-bowl-ai.md) records both physical failures, the proposed learner gateway, model routing and validation.
- **AI bowl scan (`claude/bowl-ai`, draft #10 stacked on #9). Runs end to end on the OnePlus; size still wrong on Bowl 1.**
  - **Flow.** `ArBowlScanView` keeps a JPEG of each accepted view (`BowlAi.jpeg`). Once it has ≥12 views, ≥20 cm of sideways camera travel and a rim from `MultiViewBowl.rim()` (which no longer needs the foot), `BowlAi` posts the views (JPEG, intrinsics, column-major ARCore pose), the rim circle and `table_y` (the ARCore horizontal plane under the rim, recorded only) to `tools/bowl_ai.py` at `BuildConfig.BOWL_AI_URL` (default `http://127.0.0.1:8001`, over `adb reverse`). Scan limit 25 s. The chip names the method: "Scan complete · AI scan · N ml". A failed or unreachable worker falls back to the on-phone fit.
  - **Worker.** SAM 2.1 tiny (Ultralytics) outlines the bowl in each view from a box and point around the phone's rim (RTX 3050: ~150 ms a view, 0.6 GB). A solver then fits a size correction (scaling the phone's rim about the mean camera centre, ×0.47–×2.1), a small rim nudge, height, floor ratio and roundness (`r0·(1−(1−base)·f^power)`) so the projected bowl outline matches every SAM outline (symmetric chamfer, each point capped at 6 px so a shadow cannot stretch it). Rejects at median IoU < 0.85 or median error > 6 px. Wall 1 mm and floor 2 mm are subtracted (thin steel). Returns a 9-point profile; `BowlGeometry.fromProfile` turns it into the volume curve and still snaps to the weighed `SHALLOW` near 5.0/3.6 cm. Optional `rim.plane` pins height to a known table; it chose a wrong flat dish on the real scan, so the phone does not send it.
  - **Phone results, 2026-12-19, Bowl 1** (10.5 cm top, 4.1 cm tall, ~6.5 cm base, 247 g water to the brim). First build sent scrambled JPEGs: ARCore returns a new plane buffer per `getBuffer()` call (fixed). Then: the phone rim read 9.2 cm radius (1.75×) → accepted at 1922 ml; and 6.18 cm (1.18×) → accepted at 538 ml, 12 cm × 5.8 cm. The phone had slid only ~11 cm (12 views × 9 mm). Holding the size at the true 5.25 cm, the same SAM outlines give depth **4.11 cm**: the outlines are right, the metric size is not. Hence the 20 cm slide gate (installed, **not yet tried**). Remaining biases: SAM includes part of the bowl's shadow on white paper; floor width is poorly seen at 23–32° elevation (fit gave 4.45 cm base radius vs 3.25 true).
  - **Run.** `D:\andaaz-ml\.venv\Scripts\python -m uvicorn tools.bowl_ai:app --host 127.0.0.1 --port 8001` from the repo root with `ANDAAZ_SAM_MODEL=D:/andaaz-ml/weights/sam2.1_t.pt`, then `adb reverse tcp:8001 tcp:8001`. Each scan saves `scan.json` plus overlays (orange SAM, green fit) to `D:/andaaz-ml/scans/<id>` (private, outside git); replay with `python -m tools.bowl_ai D:/andaaz-ml/scans/<id>`. Tests: `tools/test_bowl_ai.py` (7, synthetic: straight and rounded katori, 1.75× and 0.6× wrong phone size, table plane, garbage outlines). Licences: SAM 2.1 weights Apache-2.0; Ultralytics AGPL-3.0.
- **Done:** classic and live cooking, scaled step text, winter theme, OpenCV rim and colour checks, clipped fill arcs, no manual picker. Fill level is calibrated on a weighed pour (OnePlus 9R, 10 × 6.5 × 3.6 cm steel katori, blue water, 20–176 g): once still, it reads within ~10% from 41 to 176 ml on that setup. The over-pour warning waits for a steady level.
- **One app (checked on the emulator):** the separate "Andaaz Cook" launcher is gone. `MainActivity` → `AndaazApp` opens a welcome screen (Record a recipe / Cook a recipe) on first launch, remembers the pick in `Prefs.side`, and each home has a quiet "… instead" link to switch. A share always opens the recording side. `LearnerActivity` is now `learner/CookApp.kt` (a composable, same screens). Mom's side otherwise unchanged. Screens below a home have a back arrow (#7).
- **Now (2026-12-19 evening):** `claude/bowl-ai` (#10) installed on the OnePlus 9R; laptop worker in the GPU env `D:\andaaz-ml`. Bowl 1 reads about 2× too large because the size is wrong (see above). Earlier on `codex/hybrid-multiview`: 52 tracked JVM tests passed plus four local diagnostics (private trials can return early). Both Android checks passed. The phone dozed during replay, so do not benchmark that run. The hybrid fit estimated 171 ml for Bowl 1 (reported 247 g full, confirm tare). Rounded Bowl 2 failed even with 20 views. Rapid camera handoff still needs testing.
- **Next:** rescan Bowl 1 with a 25 cm slide; success is the chip "katori · 260 ml" (Bowl 1 is close to the demo katori). Then rounded Bowl 2. If the size is still off, anchor it to `table_y` from the saved scans, or demo with the weighed katori. After that: validate the hybrid scan on multiple bowls, check weighed plateaus and test sustained frame rate. Clear water needs an empty, still reference. Earlier low-angle readings led the scale.

#### Hybrid scan handoff · codex/hybrid-multiview

- **Scope.** Learner-only experiment. The old OnePlus depth-only scan returned a 5.96 cm radius, 1.35 cm depth and 53 ml capacity from four samples for a bowl measured as 10.5 cm across and 4.2 cm deep. These are the failure baseline. The physical trials exposed further errors. See the AI plan above. Never use the 53 ml result as truth.
- **Entry.** `MainActivity` → Cook → `CookApp` → `LiveCookScreen`. The recipe stays the source of ingredient, target and tolerance. `VisionEngine.shouldScan` considers finite targets over 20 ml before bowl size is known, so the old 150 ml limit cannot block larger bowls. Doneness with a colour reference takes precedence. The small-dose shortcut avoids scanning for the four-teaspoon check. If very small bowls must be supported, replace it with an explicit utensil hint.
- **Handoff.** Entering a qualifying step releases CameraX and waits 500 ms before starting the ARCore view. Returning to a step starts a fresh scan so a replaced bowl can be measured. The scan needs a supported installed ARCore runtime, portrait orientation and a 90° sensor. Automatic depth is optional. A failed attempt removes that step’s previous result. Scan complete shows the selected estimated capacity. Check the log for whether it came from the demo calibration, geometric fit or depth-assisted fit. A failure or unavailable message is a fallback, never evidence of metric measurement.
- **Image handling.** `ArBowlScanView` samples distinct tracking frames every third renderable camera image. It reads the Y plane using its row stride, rotates to portrait, and calls OpenCV through `RimFinder` and `FillLevel.measureShape`. The rim must have edge support and be large enough, roughly central and visible across its width. Keep other vessels, labels and the scale display away from the rim. The foot and sides must be visible. Images and native Mats are released after each observation. No frame gallery or textured mesh is built.
- **Scale.** For each accepted ellipse, sample 36 points. Undo portrait rotation, apply the CPU camera intrinsics, invert image Y and use camera forward −Z. Rotate the rays by the ARCore physical camera pose. World +Y is up and positions are metres. `MultiViewBowl` fits a horizontal circle on a plane one metre below the camera. For an unknown common rim height the centre and radius scale linearly with the vertical distance to that plane. Solve for the height that brings different views’ centres together, then use median estimates and reject inconsistent circles. Pure rotation provides no baseline. Keep the bowl stationary.
- **Quality gates.** Retain at most 20 observations separated horizontally by ≥9 mm. Use pairs ≥5.5 cm apart, with sufficient ray separation and ≤1.2 cm centre disagreement. Require at least four pairs, six views, five consistent views making up at least two thirds of the observations, and three agreeing silhouette fits. Try early completion from ten views, otherwise evaluate at 15 seconds. A null fit must never be reported as a successful scan.
- **Volume.** Metric radius comes from pose and rim geometry. Median foot and depth ratios come from the outer silhouette. This approximates the interior of a thin, round bowl. The fallback shape is a frustum with capacity πH(R² + Rr + r²)/3 in cm³. The weighed demo curve is retained only near its measured 5 cm radius and 3.6 cm depth (±0.2 and ±0.3 cm). For other bowls, automatic depth may refine the curve through `BowlGeometry.combine` only with agreeing radius (8%), depth (15%) and capacity (15%). That path integrates eight wall slices. There is no raw confidence-map weighting. Reflection, thick walls, handles, an occluded foot, movement and AR pose drift can bias the result.
- **Live mode.** `VisionEngine.useBowl` stores a per-step in-memory `BowlPrior`. CameraX resumes, `VisionAnalyzer` supplies upright BGR frames, and `LiquidSurface` tracks colour, brightness, reflection changes and ripples. `FillLevel` maps observed height to volume and inverts the same curve for the dashed line. Eligibility uses 25–95% of selected capacity, inclusive. The demo curve therefore accepts 65–247 ml. The original 63.2 ml step is below this limit. Without a scan the app uses the demo estimate initially and may refine it from 2D shape. Do not treat an assumed size as measured. The existing ±15% maximum match band, quiet mode, steady overfill gate and clipped arcs remain.

#### AWS and media boundary

- **Learner bowl scan.** No learner RGB, Y, depth, camera poses or scale images are sent to any AWS endpoint or AI model. The production scan runs locally with ARCore, OpenCV and Kotlin. No S3 upload, Bedrock call, model key, extra permission, schema migration or new inference cost is needed for this path. No cloud model is used to guess missing dimensions. Android debug numeric logging uses the private `cache/fill-trace/metrics` marker. A separate `enabled` marker permits local CameraX JPEG/CSV capture in debug builds only. Keep both private. These are live analysis frames, not ARCore scan images.
- **Existing integration.** `HttpRepository` reads `GET /recipes` and the servings-scaled `GET /recipes/{id}?servings=` from `tools/api.py`. The debug build uses localhost:8000 via USB reverse. Recipe graphs supply `checks[].target.ml`, `ingredient`, `tolerance.rel`, and doneness references. The bowl measurement never mutates the recipe or mom’s questions.
- **Separate recording pipeline.** Mom’s authorised recording or link goes through capture routes and `run_capture_pipeline`. `ANDAAZ_API_MOCK` defaults to mock/offline. With real mode enabled, the backend constructs the Bedrock client in the project’s us-east-1 configuration. Model names below are repository defaults in `services/common/src/andaaz_common/config.py`, not evidence of live AWS access. No AWS model was called for this change.
- **Routing.** W3 passes video windows as bytes or S3 references to Nova 2 Lite (`us.amazon.nova-2-lite-v1:0`) by default. The orchestrator’s online `inspect_frames` tool can send selected JPEGs from mom’s footage as image blocks with a question to Nova 2 Pro (`us.amazon.nova-2-pro-v1:0`). The clip tool can use Nova Lite or enabled Pegasus. Optional W1/W2 Pegasus 1.5 and W8 Marengo Embed 3.0 are disabled by default. Transcribe handles speech when configured. W7 performs geometry and colour metrology. The orchestrator combines witness evidence and optional Nova enrichment into a recipe graph. Inspect `services/capture/src/andaaz_capture/witnesses/` and `services/agents/capture_orchestrator/src/andaaz_orchestrator/tools.py` before changing routing.

#### Device verification procedure

1. Run `:app:testDebugUnitTest`, then build and install the debug APK and Android test package. Run `app.andaaz.test/androidx.test.runner.AndroidJUnitRunner`. The replay and drawing tests do not exercise the real AR camera. `MultiViewBowlTest` covers synthetic perspective rays, incorrect steel depth, short motion, a hidden foot and cubic scaling.
2. Start `adb -s 29a2012f logcat -T 1 -s BowlScan:I VisionAnalyzer:D` before opening Live. Keep debug image capture off. Record bowl ID, inside diameter, depth, base diameter, scale tare, number of views, fit inliers, radius, depth, capacity, selected curve, target and settled estimates. The log’s radius must be doubled before comparing with diameter.
3. Use the 10.5 × 4.2 cm bowl, then a substantially different round bowl, preferably matte. Tare empty. In Masala chai at 8 servings, step 13 is about 168.5 ml. Other scaled checks may scan earlier. For each scan move the phone laterally 12–20 cm in a slow arc while looking down obliquely. Keep the whole bowl and front foot visible. Avoid rotating in place. Wait for a result, then prop the phone still before pouring.
4. With adequate headroom, pause 5 s at 120, 168 and 205 g cumulative water. If the vessel is too small, reduce servings first. Convert net grams to ml using water density at test temperature. Compare settled estimates using target ml × observed fraction / target fraction. Record errors and failures, including null scans. Repeat without changing thresholds. Check that neither arc crosses the front wall. Use an independent pour to validate any later tuning.

### Recipe-making side (Anant)
_Updated 2026-12-19_
- **Done:** capture pipeline (witnesses W0–W8, ASR fusion, orchestrator, verifier, clarify), catalog, metrology, REST API for mom's side. Mom's questions have no ml. Doneness colour is surround-balanced only. A run with no speech or video witness now warns.
- **Now:** megamerge of #1–#5 into `main` (#6). 702 Python tests pass; the API ingest end to end on 4 CC clips passes with mock models.
- **Next:** live run on AWS (`bharat-builds`, us-east-1): spikes first, then the 4 clips; confirm the Nova 2 Pro ID (preview) or stay on Nova 2 Lite. Return capture `warnings` from `GET /recipes/{id}`.
- **Known limits:** no real model has been called yet. Mock mode returns the same chai recipe for every video.

## Asks for the other side
- **To recipe side:** re-measure `color_ref_lab` with surround white balance (see contract log). New captures get it automatically; recipes saved before this still need re-measuring.
- **To learner side:** _(none yet)_
