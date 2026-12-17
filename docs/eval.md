# Evaluation (owner: D, with everyone contributing labels)

The numbers in `eval/report.md` go into the writeup and demo video. They show that the pipeline is accurate.

## Datasets (media in `s3://<bucket>/eval/`, labels in git under `eval/labels/`)

| Set | Contents | Ground truth |
|---|---|---|
| `capture_gt` | 3–4 mom recordings: chai (hi), hero dish (hi), a Kannada dish, 1 YouTube (P1) | Mom-verified ingredient list with quantities, ordered steps with time ranges, done-cues → `eval/labels/<video>.recipe.yaml` |
| `asr_gt` | 2-minute clips × {hi, kn} (+ mr/ta/te if available) | Hand transcripts in `eval/labels/<clip>.txt` |
| `metrology_gt` | Our katoris and bowls: ruler diameter and depth, water fills at 50, 100 and 150 ml, scanned with the recorder | `eval/labels/metrology.yaml` |
| `live_attempts` | Scripted-mistake cooking sessions, recorded with the Android recorder | `eval/labels/<session>.mistakes.yaml` (see the template) |

## Metrics and targets

| Area | Metric | Target |
|---|---|---|
| Capture | Ingredient F1, matched by catalog ID | ≥ 0.90 |
| Capture | Quantity within the ground-truth range (or ±25%) | ≥ 80% |
| Capture | Step-order accuracy (Kendall τ) and mean boundary error | τ ≥ 0.9, ≤ 10 s |
| Capture | Done-cue recall | ≥ 0.8 |
| ASR | WER and CER per witness and for the fused output, per language | fused beats the best single witness |
| Metrology | Diameter MAE / capacity error / fill error | ≤ 1 cm / ≤ 15% / ≤ 20% |
| Live | Mistake recall within 10 s of onset | ≥ 80% |
| Live | False interventions per 10 minutes | ≤ 1 |
| Live | Median alert latency (deterministic + Nova path) | ≤ 3 s |
| Cost | $ per capture-minute and per live session (`llm_calls` ledger) | capture ≤ $0.35/min; live ≤ $3/session |

## Ablation (the headline table)

`tools/cli.py eval ablation --set capture_gt` re-runs the orchestrator over cached witnesses for each configuration.

| Config | Witnesses used |
|---|---|
| A | W2 (Pegasus whole-video hypothesis) only |
| B | + W1 segments |
| C | + ASR ensemble (W4–W6) |
| D | + W3 Nova (second video witness) |
| E | + W7 geometry |
| F | + verifier pass |
| G | + mom's answers |

Because the witnesses are cached, each configuration only costs one orchestrator run.

## Label formats
See `eval/labels/_template.recipe.yaml` and `eval/labels/_template.mistakes.yaml`.
