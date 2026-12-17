# Perception spec: the Kitchen State Engine (owners: B on-device and metrology, C fusion)

**Principle:** *measure what can be measured; compare against mom's references for what can't.* Cloud tokens are spent only on events.

## Layers

| Layer | Where | Rate | Components | Output |
|---|---|---|---|---|
| L0 sensors | Android | 30 fps | ARCore session: camera image, **raw depth + confidence** (`acquireRawDepthImage16Bits`, `acquireRawDepthConfidenceImage`), pose, intrinsics, horizontal planes; mic 16 kHz | — |
| L1 fast perception | Android | 10–15 fps | MediaPipe Hand Landmarker (21 points per hand); MediaPipe Object Detector (EfficientDet-Lite, COCO: bowl, cup, spoon, knife, bottle, carrot…); IoU + Kalman tracker; YAMNet TFLite on audio; gates (blur = Laplacian variance, exposure, motion, framing); activity heuristics | `kitchen_state` deltas at 2–5 Hz, `event` messages |
| L2 metrology | Python (`services/ml/metrology`) in the live runtime, plus W7 for capture | per event | Rim ellipse fit; plane-anchored scale; volume models; Lab and ΔE2000; piece sizes (P1) | container `metrics`, `fill_ml ± σ`, doneness progress |
| L3 semantic | Nova 2 Lite | per event, about 1–2 s | 3–5 s clip or keyframe + **mom's reference frame** + step context | ingredient identity, action and doneness verdicts |
| L4 reasoning | GPT-6.3 Astra | rare, about 5–10 s | diagnosis, recovery ("too much salt: add a peeled potato, simmer 10 min"), Q&A, substitutions | spoken explanation |

### Activity and event heuristics (L1)

| Event | Rule (first version; tune on the labelled attempts) |
|---|---|
| `POUR` | A tracked container's tilt (bbox aspect change or hand-roll angle) is over 35°, its centre is above the pan ROI, and this holds for 0.5 s or more |
| `ADD` | The hand trajectory goes from container to pan: wrist enters the pan ROI within 1.5 s of leaving a container ROI |
| `STIR` | An FFT of the wrist position over the pan has a peak between 0.5 and 2.5 Hz, with power above a threshold, for 2 s or more |
| `CHOP`/`GRATE` | Periodic vertical wrist motion between 2 and 6 Hz, plus YAMNet "chopping" (or a grater-on-bowl geometry check) |
| `IDLE` | No hands in the ROI for 3 s or more |
| `SHOW` | The user holds a container steady (motion below threshold) in the centre for 0.7 s or more after a "show me" prompt. This triggers metrology. |

## L2 metrology algorithms (`services/ml/metrology`)

### Container sizing (plane-anchored)
1. **Rim ellipse.** Detect edges inside the detector bbox (Canny), then fit an ellipse with RANSAC using the Fitzgibbon direct least-squares fit (`ellipse.fit_ellipse_ransac`).
2. **Metric scale from the table plane.** Sample the lower arc of the ellipse, which is roughly where the bowl meets the table. Back-project those pixels and intersect them with the ARCore plane (`plane.backproject_to_plane`), then fit a circle in plane coordinates (`plane.fit_circle_on_plane`). That gives the base radius `r_b`.
3. **Rim height `h` and rim radius `r_t`:**
   - Take the raw-depth samples along the rim, weighted by confidence above 128, and back-project them to 3D. Distance from the plane is `h`; the circle fit on those points is `r_t`.
   - If the depth confidence is low, fall back to the class prior: `h = depth_ratio × 2 r_t`, from `utensils_catalog`.
4. **Volume model per class** (`volume.py`):
   - katori/bowl: `frustum(r_b, r_t, h)`
   - kadhai: `spherical_cap(r_t, h)`
   - cup/glass/patila: `cylinder(r, h)`
5. **Fill level.** The content surface depth inside the rim gives the fill height `h_f`, and `fill_volume(model, h_f)` converts it to **ml**. Propagate σ from the depth noise and the fit residuals.
6. **Calibration ("teach me your bowls").** The user scans each utensil once and the result is stored in `user_utensils`. Quantities then render as fractions of *their* utensils.

### Doneness
- **Measure:** take the pan-interior ROI (from the rim ellipse), apply a gray-world white balance (`color.gray_world_gains`), and compute the mean Lab.
- **Progress:** `1 − ΔE00(now, mom_done) / ΔE00(step_start, mom_done)`, clamped to the range 0–1.
- **Smoothing:** an EMA over 5 samples.
- **Confirm:** when progress reaches 0.8, ask Nova 2 Lite to confirm against mom's `done` frame.

### Cut and grate size (P1)
- **Segment:** at the CHOP/GRATE `done` event, the W7/SAM 3 automatic masks on the board.
- **Scale:** connected components converted to mm using the plane scale.
- **Compare:** the median equivalent diameter against mom's value from capture.

## Fusion, evaluators and policy (owner: C, `services/agents/live_companion`)

**Recipe state machine.** Each step moves `pending → active → verifying → done`.
- **Advance when** the evaluators pass, or on the user's command ("next", "agla"), or on a timeout with a confirmation.
- **Time prior:** mom's `duration.expected_s` × a quantity scale factor.

| Evaluator | Trigger | Logic | Default tolerance |
|---|---|---|---|
| `portion` | Pre-emptive prompt before the step's `inputs`, then `SHOW` | `fill_ml` against the scaled target ml | `high` sensitivity ±20%, `medium` ±30%, `low` ±40% |
| `doneness` | Periodic while the step is active | Lab progress, then a Nova confirm | progress ≥ 0.85, stable for 2 samples |
| `order` | `ADD` event | The ingredient identity (Nova) isn't in the active step's inputs | — |
| `timing` | Clock | elapsed > 1.3× expected with no done-signal, or under 0.5× when the user says "next" | — |
| `cut_size` (P1) | CHOP done | median mm > 1.5× mom's | — |
| `heat` (P1) | YAMNet sizzle intensity and browning rate | a too-fast ΔE slope means "lower the flame" | — |

**Intervention policy** (`policy.py`):
- **Severity:** `urgent` (burning or safety) > `warn` (quantity, order) > `nudge` (technique, timing) > `info`.
- **Spacing:** at least 6 s between spoken interventions unless urgent, and a 20 s cooldown per `check_id`.
- **Hysteresis:** non-urgent interventions need 2 consecutive confirmations.
- **Dedupe:** by `(check_id, verdict)`.
- **Content:** every intervention carries actionable advice, plus `ref_image` and/or `mom_clip` and an optional AR `overlay`.

## Latency budget (live, from India to us-east-1)

| Path | Budget |
|---|---|
| Deterministic (metrology, timing) | ≤ 0.8 s from event to speech start (Polly audio pre-synthesised or streamed) |
| Nova 2 Lite verdict | ≤ 2.5 s |
| Astra explanation | ≤ 10 s; never used for urgent alerts |
