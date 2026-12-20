# Andaaz | AI-assisted bowl measurement
**Implementation brief, experiment record and restart guide · 19 December 2026**

**Status (updated 19 Dec 2026, evening):** A laptop prototype exists on `claude/bowl-ai` ([draft PR #10](https://github.com/ananttheacharya/andaaz/pull/10), stacked on #9). The OnePlus sends empty-bowl scan views over USB to `tools/bowl_ai.py`, where SAM 2.1 tiny outlines the bowl and a silhouette solver fits its walls. It runs end to end on the phone, but Bowl 1 still reads about 2× too large because the metric size is wrong (section 2b). No cloud, depth model or SageMaker is used. The original design brief follows unchanged.

**Repository:** [ananttheacharya/andaaz](https://github.com/ananttheacharya/andaaz) · [hybrid branch](https://github.com/ananttheacharya/andaaz/tree/codex/hybrid-multiview) · [draft PR #9](https://github.com/ananttheacharya/andaaz/pull/9). Baseline code commit `615539a`, earlier eligibility fix `fc982cc`, hybrid notes `eaac5c8`. Check whether #9 has merged before choosing a base. The original #1–#5 work landed through #6. Do not resume from the old #5 branch.

## 1. Start here

Andaaz turns a parent's cooking recording into a recipe graph. The learner cooks from that graph with a phone propped near the counter. On a portion step, the learner wants to pour until the liquid reaches the dashed target arc. The live arc turns green within tolerance. The hard problem is converting visible liquid height into millilitres for a previously unseen bowl.

**Next experiment:** Use a small segmentation model to recover the whole outside contour of a round bowl from several empty-bowl views. Fit a smooth radial profile directly to those contours using metric camera poses. Test learned depth as a separate, optional cue. Preserve the existing fast OpenCV tracker during the pour. Start with an offline laptop replay. Decide on deployment only after measuring real errors, latency and memory.

**Why this route:** The camera already found up to 20 rim views of a rounded katori. It could not consistently identify a flat base. More retries with the same base-ring requirement are unlikely to fix this. A prettier mesh alone does not establish physical scale or internal capacity.

**Non-negotiable UX:** No bowl picker, dimension entry or weighing scale in normal use. Mom records and talks. Keep calibration prompts off her screens. The scale is an engineering reference only. Do not show a confident green match on an empty bowl or treat failed geometry as a successful measurement. A measured cup or spoon remains the fallback.

## 2. Evidence from the real phone

| Case | Reference | Observation | Interpretation |
|---|---|---|---|
| Earlier demo katori | 10 cm inside rim, 6.5 cm base, 3.6 cm depth | Blue-water trial over 20–176 g. The existing regression checks ten settled points from 41–176 g within about 10% on that setup. A low-angle trial read 45 g as 54–58 ml. | This bowl supplied the fitted curve. It is training evidence, not independent validation. |
| Bowl 1, old depth-only method | 10.5 cm diameter, 4.2 cm height | Four samples. Diameter 11.92 cm, depth 1.35 cm, capacity 53.03 ml. | Depth about 68% low. Reflections and depth smoothing are possible causes. |
| Bowl 1, hybrid method | Same bowl. Reported full reading 247 g. | Seven inliers. Radius 4.9906 cm, diameter 9.9813 cm, depth 3.0953 cm, base/rim ratio 0.67, capacity 171.06 ml. | Diameter about 5% low, depth 26% low, capacity about 31% low if the weight was net. Raw depths near 1.45–1.56 cm were rejected. |
| Bowl 2, rounded katori | 8.8 cm diameter, 4.5 cm base diameter, 4 cm height. Material and net brim weight unconfirmed. | Repeated failures. One run accepted 5 views, another 8, another 20. Many observations had `shape=null`. The final fit was null. A white-paper contrast retry was reported unsuccessful. | Pose and rim observations alone did not establish the wall profile. The straight-frustum estimate is about 143.8 ml. Never label that number as measured capacity. |

**Weight caveat.** The statement “247 g” was interpreted as water after taring the empty bowl. Confirm that assumption before fitting any calibration. If it includes the bowl, subtract its empty weight. At about 21 °C, 247 g / 0.99802 g/ml ≈ 247.5 ml. Record actual temperature when available. [USGS density table](https://www.usgs.gov/water-science-school/science/water-density). Note dye concentration, scale resolution, tare drift, and whether the stated height is external height or inside depth. The 1 g scale is adequate for this rough trial.

## 2b. Laptop AI prototype on the phone (19 Dec 2026)

**What was built** (`claude/bowl-ai`, all synthetic and Kotlin tests pass):

- Phone: `MultiViewBowl.rim()` returns the metric rim (centre, plane height, radius, inlier views) before the foot/silhouette gate, so rounded bowls get past it (section 6 step 2). `ArBowlScanView` stores a JPEG of each accepted view with its CPU-image intrinsics and column-major physical camera pose. When it has ≥12 views, ≥20 cm of horizontal camera travel and a rim, `BowlAi` posts `{rim, table_y, views[]}` to `POST /v1/bowl-scan` on `127.0.0.1:8001` via `adb reverse`. `table_y` is the highest tracked upward ARCore plane 0.5–20 cm below the rim; it is recorded, not used. Failure or no worker falls back to the on-phone fit.
- Worker (`tools/bowl_ai.py`, GPU env `D:\andaaz-ml`, torch 2.14 cu126, Ultralytics 8.4, `sam2.1_t.pt` 74.5 MB): SAM with a box and centre point projected from the phone's rim, largest component, holes filled, views cut by the frame edge dropped. Solver: 7 numbers (log size correction about the mean camera centre, rim nudges x/z/y, height ratio, floor ratio, roundness `r0·(1−(1−base)·f^power)`), Powell from a coarse grid, loss = symmetric chamfer between projected convex outline and SAM contour, each point capped at 6 px. Views with IoU < 0.75 are dropped and refit; reject at median IoU < 0.85 or median error > 6 px. 1 mm wall and 2 mm floor subtracted. Returns a 9-point radius profile; `BowlGeometry.fromProfile` builds the volume curve and still snaps to `SHALLOW` near 5.0/3.6 cm. Each scan writes `scan.json` and overlays to `D:\andaaz-ml\scans\<id>`; `python -m tools.bowl_ai <folder>` replays it.
- Timing: SAM ~150 ms a view warm (0.6 GB peak); whole scan ~4–7 s on the laptop.

**Synthetic results:** straight katori and rounded katori (no flat foot) within 6–8% capacity; a phone rim 1.75× or 0.6× wrong is corrected to within 1% when views span 22–60° elevation and ±25° azimuth; a table plane under the floor recovers the size within 4%.

**Phone results, Bowl 1** (user-measured: 10.5 cm top diameter, 4.1 cm tall, base ~6.5 cm diameter, 247 g water to the brim; on white paper and a dark chair seat):

| Scan | Phone rim radius | Worker result | Cause |
|---|---|---|---|
| 1–2 | 5.23 cm (right), 8.56 cm | Rejected, IoU 0.59 / 0.70 | JPEGs were scrambled: ARCore `Image.Plane.getBuffer()` returns a new buffer per call, so moving the position on one and reading another repeated row 0. Fixed by taking each buffer once. |
| 3 | 9.19 cm (1.75×) | Accepted: 18.8 × 8.3 cm, 1922 ml | Size from the phone; no correction in the worker yet. |
| 4 | 6.18 cm (1.18×) | Accepted: 12.0 × 5.8 cm, 538 ml (490 ml with capped errors) | Camera slid only 11 cm at ~44 cm distance, 23–32° elevation. |

**Diagnosis from scan 4:** with the size held at the true 5.25 cm radius, the same SAM outlines fit a depth of **4.11 cm** (true 4.1). The outlines carry the right shape; the metric size is the error, and with ~11 cm of travel the solver prefers the phone's size (2.1 px mean error at 6.18 cm vs 3.0 px at 5.25 cm). Two further biases: SAM joins part of the bowl's soft shadow on white paper to the bowl, and the floor width is barely visible at these elevations (4.45 cm floor radius fitted vs 3.25 cm true). The scan used to finish at 12 views, which the 9 mm spacing reaches after ~11 cm of sliding; it now waits for 20 cm (25 s limit). Untested on the phone.

**Table anchor, tried offline:** fixing the bowl's base on a plane 4.1 cm below the true rim made the solver pick a wider 1.6 cm-deep dish (3.0 px) over the true bowl (4.0 px), so the plane constraint is off by default. Revisit it with the recorded `table_y` and longer slides.

**Next:** rescan Bowl 1 sliding ~25 cm (success: chip "katori · 260 ml"); rounded Bowl 2; then compare `table_y`, a shadow-free mask (SAM negative points or multimask selection) and a low (~15°) view for the floor.

**Separate the three failure modes.** A wrong rim can lock onto the LCD, a background object or the pouring cup. A correct rim can still yield a wrong capacity. A correct capacity can still yield a wrong live waterline. Score these independently. Do not multiply every bowl by 247.5/171.06. One bowl cannot justify a universal correction.

## 3. What runs today

From repository root, Android production files live under `android/app/src/main/java/app/andaaz/`.

| File or component | Role and constraint |
|---|---|
| `MainActivity.kt`, `learner/CookApp.kt` | Single Andaaz icon, remembered Record/Cook choice, recipe list, servings, Get ready and Live. |
| `data/HttpRepository.kt`, `tools/api.py` | Existing `GET /recipes` and `GET /recipes/{id}?servings=`. Read the scaled portion target from the graph. Do not modify mom's recipe to suit a learner's bowl. |
| `learner/LiveCookScreen.kt` | Releases CameraX, waits 500 ms and creates the ARCore view on a qualifying step. On completion or failure, returns to CameraX. Draws both arcs clipped to the rotated opening. Re-entering a step requests a new scan. |
| `vision/ArBowlScanView.kt` | ARCore portrait session and GL preview. Uses camera pose, CPU image intrinsics, Y-plane pixels and optional automatic depth. Currently releases frames and saves no multi-view packet. |
| `vision/RimFinder.kt`, `vision/FillLevel.kt` | Ellipse fitting, edge support, outer foot and side search, geometric projection, forward and inverse height/volume conversion. |
| `vision/MultiViewBowl.kt` | Metric horizontal rim circle fit across poses. Currently requires ≥3 consistent 2D silhouette estimates. This is the dependency the AI path should replace. |
| `vision/BowlGeometry.kt` | Projects depth into 3D. Integrates eight wall slices and approximates their volume curve. Depth is optional and must agree with geometry. |
| `vision/VisionEngine.kt`, `vision/VisionAnalyzer.kt` | Per-step `BowlPrior`, target eligibility, CameraX at a requested 4 fps, quality checks, stable readings and intervention generation. |
| `vision/LiquidSurface.kt`, `live/Live.kt`, `live/LiveCook.kt` | Colour/brightness edges, ripples and reflection changes, held readings and speech gating. Still clear water can be invisible without a preceding pour. |
| `android/app/src/replay/README.md` | Existing replay fixture origins and debug controls. Old screenshots include overlays and cannot serve as calibrated raw camera measurements. |

### Current numerical contract

- Doneness with `target.color_ref_lab` wins over portion. For other steps, the hybrid branch considers a scan for finite portion targets over 20 ml. The old 150 ml ceiling was removed. A scan may still run for an amount later rejected by the fitted capacity.
- Select a portion only if `0.25 × capacity ≤ target.ml ≤ 0.95 × capacity`. `target.ingredient` identifies the ingredient. The match band uses the smaller of `tolerance.rel` and 0.15, default 0.15. A falling stream can read high. Overfill speech waits for a steady reading.
- The weighed demo `BowlPrior.SHALLOW` uses capacity 260 ml, outline base ratio 0.65, depth/diameter 0.36 and fitted volume base ratio 0.45. Its 65–247 ml eligibility range excludes the 63.2 ml original milk step. The 260 ml value is a calibration parameter, not a brim measurement of Bowl 1.
- Hybrid scan samples 36 rim points and up to 20 views. It requires horizontal translation, ≥9 mm between accepted camera positions, pairs ≥5.5 cm apart, ≥4 good pairs, ≥6 views, ≥5 inliers constituting at least two thirds of views, and ≥3 agreeing silhouette fits. It can finish from ten views or evaluate at 15 seconds. Pure rotation does not create scale.
- Raw ARCore depth can be missing or misleading on steel. The current hybrid checks radius, depth and capacity agreement before accepting a depth-assisted profile. The unscanned path can still estimate a bowl using a prior and 2D shape. Keep that visibly distinct from measured geometry.
- An earlier rapid navigation test produced `IllegalStateException: Session has been closed`. The 500 ms delay reduces overlap but is not a proven fix. Test scan cancellation, backgrounding, rapid Next/Back and camera reacquisition.

## 4. Architecture decision and open questions

**Recommended first deployment:** Windows laptop connected over USB. Local GPU detected as NVIDIA GeForce RTX 3050 A Laptop GPU, 4094 MiB. The inspected repo environment lacked PyTorch, Transformers and ONNX Runtime. No successful GPU model run was verified. Use a separate environment, batch size one and measure peak memory. The user has not yet selected laptop versus AWS or approved a new camera transmission path. Previous local trial permissions were specific to those trials.

| Stage | Proposed input → output | What proves it worked |
|---|---|---|
| Android view selection | Empty bowl plus pose → 6–12 diverse crops and metadata | Distinct viewpoints, full rim and supporting surface in view |
| Segmentation | RGB crop plus box/points → bowl mask and boundary quality | Mask excludes counter, LCD, fingers and second vessels |
| Metric solver | Rim rays, world poses, masks → rim size, wall profile and uncertainty | Held-out silhouettes and tape/scale comparisons |
| Optional depth | Same RGB views → supplemental shape evidence | Error improves on unseen bowls without worsening failure detection |
| Live tracking | Returned profile plus local video → arcs, ml estimate, guidance | Correct settled status and low lag without streaming video |

**Model decision.** First benchmark a small, box-prompted SAM-family checkpoint that fits the laptop. Try a smaller SAM 2.1 variant before heavier configurations. Use the OpenCV rim to seed a box expanded far enough to include the full body. If rim detection fails, test a coarse centre box or optional detector and record which route was used. An object mask normally encloses the exterior. Estimate the inner lip separately. Never fit the entire mask boundary as the opening ellipse.

Next benchmark a compatible Depth Anything metric indoor checkpoint if memory permits. A relative-depth output requires independent metric alignment. Reject unsupported pixel units or a display-normalised depth image. Measure the effect of depth with the same scans and unchanged ground truth. Verify each checkpoint's license, integrity, revision, model class, expected colour order, input size and output units before deployment. Do not assume that changing an environment variable upgrades the architecture to SAM 3 or Depth Anything 3.

## 5. Existing Python worker and required changes

Read these before writing code. The implementation differs from the older planning documents.

| Location | Present behavior |
|---|---|
| `services/ml/geometry_container/app.py` | FastAPI `GET /ping`, `GET /health`, `POST /measure`, `POST /invocations`. CPU metrology by default. CUDA requested with `ANDAAZ_GEOM_DEVICE=cuda`. Optional bearer authentication through `ANDAAZ_GEOMETRY_TOKEN`. Declared 12 MiB payload and 16 clip-frame limits. Enforce actual byte count too. |
| `SamDepthEngine` in that file | Defaults to `sam2.1_b.pt` through Ultralytics and `depth-anything/Depth-Anything-V2-Metric-Indoor-Large-hf` through Transformers. Overrides via `ANDAAZ_SAM_MODEL`, `ANDAAZ_DEPTH_MODEL`, optional `ANDAAZ_GROUNDING_MODEL`. Failures can fall back to CPU. The label `gpu_sam_da3` does not establish which weights loaded. |
| `services/ml/metrology/src/andaaz_metrology/schemas.py` | `GeometryRequest` allows an image, clip, timestamps, box, anchors and intrinsics. It lacks a calibrated camera pose and crop transform per frame. |
| `services/ml/metrology/src/andaaz_metrology/measure.py` | Existing per-image metrology accepts optional masks and depth. Inspect its scale assumptions before sharing helpers. |
| `services/capture/src/andaaz_capture/witnesses/w7_geometry.py` | Existing recipe-side `GeometryClient` supports local Python, HTTP and SageMaker. It is a reference for adapter design. No learner calls are wired here. |

**Critical gap:** `SamDepthEngine.run` selects `image_b64` or `clip_frames_b64[0]` for GPU inference. Sending a list to the old route does not run multi-view inference. Loading one model can leave the other unavailable. Add explicit per-model readiness, revision, device, inference time and failure reason. Verify the predicted depth map is resized back into the registered image frame and has a defined scale. Keep the current W7 contract backward compatible.

### Proposed interfaces — not present yet

Create a versioned learner-only route such as `POST /v1/learner/bowl-scans`. In local mode a developer-only gateway on loopback can call the worker directly. Production traffic goes through an authenticated backend. Use multipart with a JSON manifest and numbered JPEG parts or a bounded JSON envelope for small requests. Set limits before decoding. Return one result per scan, not one model call per live frame.

Example manifest fragment below shows **one** frame for readability. A real request needs multiple different views. Values are illustrative and the example is deliberately insufficient for a fit.

```json
{
  "schema": "bowl-scan/v1",
  "scan_id": "trial-001",
  "units": "m",
  "world_up": "+Y",
  "frames": [
    {
      "id": "f00",
      "part": "f00.jpg",
      "timestamp_ns": 123456789,
      "sensor_wh": [640, 480],
      "intrinsics_fx_fy_cx_cy": [520, 520, 320, 240],
      "camera_to_world": {
        "translation_m": [0, 0.30, 0.35],
        "quaternion_xyzw": [-0.382683, 0, 0, 0.923880]
      },
      "sensor_to_crop_3x3": [[0, -1, 439], [1, 0, -70], [0, 0, 1]],
      "crop_wh": [400, 400],
      "rim_crop_cx_cy_a_b_angle_deg": [200, 225, 115, 65, 2]
    }
  ]
}
```

- Use the pose, image and intrinsics from the same tracked AR frame. Use a local coordinate origin relative to the first camera, preserving gravity. Send the physical camera pose, never the display pose. Treat timestamps as integers. No device ID, recipe name, location, audio or account data is required.
- Encode RGB after correct YUV plane/stride conversion. The current scanner only reads Y. The crop needs margin for the sidewall, foot and a small patch of support surface. Apply rotation, crop and final resize to the transform. Reject clipped bowls. Do not include the scale digits in inference. Keep weight labels in a separate evaluation file to prevent leakage.
- Validate IDs, timestamps, image type, decoded dimensions, finite intrinsics, positive focal lengths, unit quaternion, invertible transforms, number of frames, total bytes and allowed pose span. Reject duplicate views and ill-conditioned geometry. No client-supplied arbitrary remote URLs.
- If adding raw depth, include aligned dimensions, valid range, units, confidence and timestamp. Exclude it from the first segmentation-only benchmark.

Illustrative success response for a **synthetic cylinder** of inner radius 4 cm and depth 4 cm. It is not a phone result. Samples run upward from the inside floor.

```json
{
  "schema": "bowl-fit/v1",
  "scan_id": "trial-001",
  "status": "accepted",
  "method": "pose_mask_profile",
  "rim_radius_cm": 4.0,
  "inside_depth_cm": 4.0,
  "capacity_ml": 201.06,
  "profile": [
    {"height_cm": 0, "radius_cm": 4, "volume_ml": 0},
    {"height_cm": 2, "radius_cm": 4, "volume_ml": 100.53},
    {"height_cm": 4, "radius_cm": 4, "volume_ml": 201.06}
  ],
  "quality": {"views": 10, "inliers": 9, "baseline_cm": 14},
  "warnings": []
}
```

A failed fit should return a typed result, for example `{"schema":"bowl-fit/v1","scan_id":"trial-001","status":"retry","reason":"insufficient_parallax"}`. Other reasons include `rim_occluded`, `inconsistent_masks`, `ambiguous_floor`, `model_unavailable`, `excess_uncertainty` and `timeout`. Reject stale IDs and mismatched steps. A retry carries no fabricated capacity. Include model versions, per-stage times and uncertainty diagnostics in actual results. Handle invalid input, authentication failure, overload and deadlines separately from geometric failures.

## 6. Reconstruction algorithm

1. **Collect diverse views.** Start from an empty stationary bowl. Ask for slow lateral translation rather than a pan in place. Keep the full lip and body visible. Retain sharp, tracked frames with meaningful displacement and different viewing elevations. Preserve the best views under a bounded memory budget. Translate only while scanning, then prop the phone still.
2. **Recover the rim independently.** Refactor `MultiViewBowl.fit()` so it can return centre, plane elevation, radius, inlier view IDs and residuals **before** the existing three-foot-fit gate. Otherwise the rounded-bowl failure still prevents AI from running. Retain the original fit as a comparison path.
3. **Unproject correctly.** Invert the sensor-to-crop matrix, undo homogeneous scaling and use sensor pixel coordinates. With camera right/up/back axes the ray is `[(u-cx)/fx, -(v-cy)/fy, -1]`. Rotate it to world space. For camera centre C and world direction d, intersection with rim plane Y=h is `C + ((h-C.y)/d.y) d`. Drop near-horizontal and behind-camera intersections. Fit a horizontal circle jointly across multiple views. Retain pose dispersion, reprojection error and scale uncertainty.
4. **Segment each selected view.** Prompt with an expanded box, interior positive points and negatives on the countertop. Rank masks by rim containment, contour continuity and consistency with adjacent views. Discard hand occlusions, handles, spouts and neighbouring bowls. Check overlay plots during development. A high mask score alone cannot validate geometry.
5. **Recover the support plane.** Fit a horizontal plane using points on the actual scale platform around the bowl. Distinguish the raised platform from the counter below it. Use tracked planes or reliable depth outside the metal. Compare rim elevation minus support elevation with height inferred from the silhouettes. This is external height. Account for feet, wall and floor thickness. If the inside floor is unobservable, propagate uncertainty or retry.
6. **Estimate a radial curve without a flat foot.** Represent an upright rotationally symmetric bowl by 8–16 radius samples from bottom to rim. Project candidate circular cross-sections through each known camera. Optimise centre, height and radii against signed distances to visible mask boundaries. Use robust losses, a smoothness penalty and nonnegative radii. Allow a rounded bottom. Restrict monotonic widening to compatible bowls. Reject asymmetric, lidded or strongly undercut vessels in v1. Use metric rim limits to prevent scale drift.
7. **Check the interior.** An outside silhouette does not uniquely determine the cavity. Use inner-lip edges, interior floor observations, reliable depth or a validated material-specific uncertainty range. Fit thin steel first. Reject unknown thick ceramic walls unless independent interior evidence is available. Do not use a generative reconstruction as the source of truth. Compare depth-assisted and mask-only results on the same views.
8. **Integrate volume.** For adjacent heights in cm, add `π × Δh × (r₀² + r₀r₁ + r₁²) / 3` ml. Store a strictly increasing height grid, nonnegative radii and nondecreasing cumulative volume starting at zero. Capacity equals the last volume. Validate dimensional consistency. Estimate uncertainty by refitting after dropping individual views. Reject unstable solutions even if a plausible mesh can be drawn.
9. **Bind to live mode.** Extend the bowl model with an optional immutable profile. Interpolate radius and volume at the measured height. Invert the same curve by binary search for the target. Update both `surfaceAt` geometry and `volumeFrac`/`heightForVolume` and audit `LiquidSurface`'s geometric floor gate. A single fitted `volumeBase` can be an interim approximation only if measured approximation error is acceptable. Test forward/inverse round trips.
10. **Stay responsive.** Release all image proxies and Mats before network waits. Run inference once per empty-bowl scan off the UI thread. Cancel on step changes, app background or timeout. On failure show a specific retry or approximate state. Clear old speech, readings and scan results. Avoid repeating uploads implicitly. Continue using the local tracker after a successful scan, even if the backend disconnects.

## 7. Local development runbook

**Ownership.** Parth owns learner, live and vision. Anant owns recipe capture, services and metrology. Coordinate worker changes with Anant before touching his code. Read the current `AGENTS.md`, sync the branch, update the learner block, log shared contract changes, and commit that file separately. Use a fresh branch from current main if #9 has merged, otherwise branch from #9 for a stacked prototype. Never push to main. Keep private trials, weights, tokens and `android/gradle/gradle-daemon-jvm.properties` out of Git.

**Existing baseline, PowerShell on Parth's PC.** The commands below are for the current implementation. They do not install AI models. Run the API in a separate terminal. Reuse an existing server if it is already listening.

```powershell
Set-Location 'D:\andaaz'
git status -sb
git log -1 --oneline
$env:PYTHONUTF8='1'
$env:ANDAAZ_API_MOCK='1'
uv run uvicorn tools.api:app --host 127.0.0.1 --port 8000
```

```powershell
Set-Location 'D:\andaaz'
$adb='D:\androidsdk\platform-tools\adb.exe'
$env:ANDROID_SERIAL='<device-serial>'
& $adb devices -l
& $adb -s $env:ANDROID_SERIAL reverse tcp:8000 tcp:8000
Invoke-RestMethod http://127.0.0.1:8000/recipes | Select-Object id,dish_hint,status
nvidia-smi
$env:JAVA_HOME='D:\android\jbr'
$env:TMP='D:\tmp'
$env:TEMP='D:\tmp'
$env:JAVA_TOOL_OPTIONS='-Djdk.net.unixdomain.tmpdir=D:\tmp'
Set-Location android
.\gradlew.bat "-Pandaaz.api=http://127.0.0.1:8000" :app:testDebugUnitTest :app:assembleDebug :app:assembleDebugAndroidTest
# Install only after the build passes and when ready to interrupt the running app.
& $adb -s $env:ANDROID_SERIAL install -r app/build/outputs/apk/debug/app-debug.apk
& $adb -s $env:ANDROID_SERIAL install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
& $adb -s $env:ANDROID_SERIAL shell am instrument -w app.andaaz.test/androidx.test.runner.AndroidJUnitRunner
& $adb -s $env:ANDROID_SERIAL reverse tcp:8000 tcp:8000
& $adb -s $env:ANDROID_SERIAL logcat -T 1 -s BowlScan:I VisionAnalyzer:D
```

The log command stays open. Start it before the scan and stop with Ctrl+C. The Android tests stop the app, so run them before opening Live. The phone owner prefers to operate the UI. Keep the device awake for timings. Check paths, serial and available recipes on a different machine.

**Existing worker smoke test.** From the repo root in a prepared environment with `andaaz_metrology` and worker dependencies available, use the following on a free port. This is a proposed smoke test, not a recorded successful model run.

```powershell
$env:ANDAAZ_GEOM_DEVICE='cpu'
uv run uvicorn services.ml.geometry_container.app:app --host 127.0.0.1 --port 8001
# From another terminal
Invoke-RestMethod http://127.0.0.1:8001/health
```

For GPU work, inspect `services/ml/geometry_container/Dockerfile` and `requirements.txt`. Provision a separate environment with a compatible CUDA PyTorch build and the repository's metrology package. The worker requirements alone do not explicitly pin PyTorch. Record the driver, Python, CUDA, library versions, weight hashes, memory, warmup and peak latency. Test one approved crop first. Set `ANDAAZ_GEOM_DEVICE=cuda` and verified compatible checkpoint paths or IDs in `ANDAAZ_SAM_MODEL` and `ANDAAZ_DEPTH_MODEL`. The current CUDA initializer attempts both models. Add explicit independent enable flags before comparing individual models. A CPU response or a successful health check alone is insufficient evidence.

For developer USB testing, the preferred route is phone → reverse port 8000 → authenticated learner gateway → local worker on 8001. The gateway does not exist yet. Keep 8001 loopback-only. Never ship a developer bearer secret inside the APK. Do not turn on real recipe AWS processing just to test bowl inference.

## 8. AWS integration and data handling

**Current state.** No learner scan images go to AWS. Android reads recipes from the API. The recording pipeline is separate. In `tools/api.py`, `ANDAAZ_API_MOCK` defaults to mock/offline. In real mode, authorised recording media can enter `run_capture_pipeline`. The following are code defaults and conditional routes. They are not claims of endpoint availability or a successful invocation.

| Existing recipe-side use | Input and routing |
|---|---|
| W3 video witness | Mom's video windows by inline bytes or S3 reference → Bedrock Nova 2 Lite, default `us.amazon.nova-2-lite-v1:0`. |
| Orchestrator `inspect_frames` | Selected JPEGs from mom's capture plus a visual question → configured Nova 2 Pro, default `us.amazon.nova-2-pro-v1:0`. Verify model access before use. |
| Other witnesses | Optional Pegasus 1.5 for video analysis, optional Marengo Embed 3.0 for retrieval, configured speech recognition such as Transcribe, and W7 geometry. The recipe builder combines that evidence into the graph. |
| W7 backend switches | Inspect `ANDAAZ_GEOMETRY_BACKEND`, `ANDAAZ_GEOMETRY_URL`, `ANDAAZ_GEOMETRY_TOKEN` and `ANDAAZ_SM_GEOMETRY_ENDPOINT`. Changing them alone will not connect a learner scan. |

**Proposed cloud route, only after approval.** Use the existing project in `us-east-1` and developer profile `bharat-builds`. Keep developer credentials off Android. The mobile client sends a consented, cropped empty-bowl packet over authenticated TLS to the application backend. The backend validates and authorises it, then uses its own scoped role to invoke a dedicated SageMaker inference container running the benchmarked segmentation model, optional depth model and solver. The client receives a validated profile. Bedrock language models are not required for this operation.

- For interactive use, benchmark a warmed endpoint against the agreed wait budget. If the packet exceeds verified service limits or only asynchronous capacity is available, use a private encrypted S3 object with per-scan keys, a bounded job deadline and deletion on completion. Never offer a public bucket or permanent public URL. Delayed jobs must not overwrite another bowl.
- Before provisioning, verify quotas, model permissions, licenses, region, payload limits, cost, timeouts and shutdown plan. Obtain explicit approval for paid infrastructure and for transmitting camera data. No provisioning is part of this handoff.
- Exclude faces, personal items and scale labels from crops. Default to no persistence. Avoid logging raw requests, base64 fields, secrets or image URLs. Enforce authorisation per scan. Separate optional research retention from normal inference. Document deletion, including failures, retries and temporary files.
- Keep a local-only mode. Do not silently move from laptop to AWS if memory or network fails. Log numerical timing and failure categories without identifying the kitchen. Roll back by disabling the new path and restoring the current local scan.

## 9. Reproducible testing and acceptance

**Existing fixtures.** See `android/app/src/test/resources/fill/`, `android/app/src/replay/java/app/andaaz/vision/PhoneReplay.kt`, `android/app/src/test/java/app/andaaz/vision/` and `android/app/src/androidTest/java/app/andaaz/vision/`. The old 160-frame replay includes repeated stills, dyed liquid, lip mistakes and two unmeasured clear pours. It exercises surface tracking, not 3D reconstruction. The 213-frame private trial previously replayed 58 empty/tilted frames without a level after a fix. It lacks the required synchronized AR camera poses.

**Private data.** Earlier work used `D:\AWS WINTER\trial1`, `D:\AWS WINTER\fill-level-screenshots`, the 19:55:20 recording and an earlier `D:\AWS WINTER\calibration` directory. Check existence before relying on them. The calibration directory was missing during the later review. The untracked `LocalTrialTest.kt` can return early when files are absent. Do not commit it. The debug app's `cache/fill-trace/metrics` marker logs numbers only. The separate `enabled` marker permits CameraX JPEG/CSV capture. Neither produces a synchronized multi-view scan dataset. Build a separate explicit opt-in AR packet recorder for the proposed experiment.

**Baseline verification.** At the hybrid handoff, 52 tracked JVM tests plus four local diagnostics completed. Two Android checks passed on the OnePlus. A roughly 97-second doze pause invalidates that timing run. The physical failures in section 2 supersede any implication that the synthetic suite proved real capacity accuracy.

### Physical procedure

1. Label each vessel. Include the demo, Bowl 1, rounded Bowl 2, matte plastic and a larger bowl. Record whether each dimension is inside or outside. Measure the empty tare, brim weight and marked safe maximum separately. Use a dry, stable surface away from heat. Do not spill water onto electronics.
2. Collect at least three independent empty scans per bowl from different angles and lighting. Keep one other vessel and its sessions entirely out of tuning. Save metrics even for failed attempts. Use one bowl in view at a time.
3. Open **Andaaz → Cook → Masala chai**. On the known recipe, 3, 4, 6 and 8 servings give roughly 63.2, 84.3, 126.4 and 168.5 ml on step 13. Verify the live ingredient and actual scaled target. Some earlier steps also scan. The 8-serving first step can target roughly 53.3 ml of sugar. Do not confuse that with step 13.
4. For Bowl 2, establish actual capacity first. Try four servings and an 84.3 ml milk target if inside the valid range. For Bowl 1, eight servings gives 168.5 ml if its capacity is confirmed. These are water proxy trials, not a cooking instruction. Do not use milk density for water.
5. Translate the phone laterally 12–20 cm in an arc with the whole empty bowl visible. Begin around 35–45° above horizontal and include a steeper view for the inside floor. Keep the support fixed. Log the fit before revealing the weight. If rejected, record the reason. Do not retrospectively call fallback a scan success.
6. Prop the phone still. Tare to zero. Test empty, under, near target, over, a short hand occlusion and return to empty. Example net weights for an 84.3 ml target are 55, 84 and 105 g. For 168.5 ml use 120, 168 and 205 g only with adequate headroom. Hold each plateau for at least five seconds. Record the actual settled weight, not the intended one. Repeat clear and dyed water separately. Test real milk, oil and dal later with independent volume references.
7. Read the numeric log as elapsed ms, target fraction, observed fraction, match, status and engine ms. Estimate ml as `targetMl × observedFraction / targetFraction` when both fractions are valid. Use the median of the final three settled seconds. Preserve null readings. Record first green and first warning separately to quantify premature prompts.

Suggested CSV header for a private experiment ledger:

```csv
run_id,bowl_id,split,method,build,material,inner_diameter_cm,inside_depth_cm,base_diameter_cm,water_temp_c,tare_g,net_g,reference_ml,target_ml,scan_status,views,inliers,fit_diameter_cm,fit_depth_cm,fit_capacity_ml,settled_ml,first_green_g,warning_g,scan_ms,frame_p95_ms,failure_reason
```

**Compare on identical inputs:** current hybrid, pose plus segmentation, pose plus segmentation plus depth. Include a known-dimensions control to isolate tracking error. Report absolute ml error, signed bias, percentage error for nonzero references, failure rate, empty false positives, false confirmations, repeatability and sustained performance. A good median among successful scans can hide a high rejection rate.

**Proposed release gates, not achieved results:** no false green or level on the labelled empty-bowl suite, median absolute percentage error ≤10% on held-out settled pours, at least 90% of valid held-out plateaus within ±15%, scan success ≥90% on the defined bowl set, and local live analysis p95 under 250 ms with a separate sustained camera/thermal run. Report raw counts by bowl, angle and material. Require at least one independent retest after tuning. A failure must offer an honest fallback.

## 10. Implementation order and restart checklist

| Order | Deliverable | Stop condition |
|---|---|---|
| 1 | *(19 Dec: scans saved as `scan.json` for replay; see 2b)* Preserve baseline, add reason codes for all rejected fits and export consented, pose-aligned empty scans locally. | Stop if poses, timestamps or transforms do not round-trip, or permission is absent. |
| 2 | Extract the standalone metric rim fit. Create offline mask overlays and a manual-outline control on private crops. | If even manual outlines cannot recover height, fix the plane or pose model before trying larger AI weights. |
| 3 | *(19 Dec: SAM 2.1 tiny on the RTX 3050 works; size is the open problem, see 2b)* Benchmark one segmentation checkpoint on the laptop. Fit the radial profile and compare with the control. | Reject masks that include the scale or fail on the rounded bowl. |
| 4 | Add optional depth and compare held-out results. Profile memory and request latency. | Remove depth if it increases bias or misses the wait budget. |
| 5 | Integrate a versioned learner gateway, cancellation, fallback and profile-aware rendering. Keep the local baseline behind a feature flag. | No stale results, no unapproved uploads and no regression in existing tests. |
| 6 | Validate on the phone with several bowls. Only then decide whether to deploy SageMaker. | Require measured benefit, explicit approval, cost and retention limits. |

**First task for the next engineer:** Read this document and the current repo instructions. Verify branch ancestry and the hardware. Reproduce the rounded-bowl failure. Implement a debug-only local scan packet and independent rim output, then replay one approved scan with manually marked silhouettes. This directly tests the proposed geometry before spending time or money on cloud inference.

**Decisions still open:** permission and destination for new image transfers, model weights and licenses, whether the laptop fits the chosen models, reliable inner-floor estimation for rounded and thick vessels, acceptable scan delay and cost, and minimum support for phones without ARCore. No assumption in this document authorises deployment or use of private camera imagery.
