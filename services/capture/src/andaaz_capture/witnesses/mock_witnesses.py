"""Deterministic offline witnesses so ``andaaz ingest video.mp4 --mock`` works without AWS.

The scenario is a two-cup masala chai told in Hinglish, spread proportionally over the clip's
duration. Output shapes match ``eval/fixtures/*.json`` and the real witnesses.
"""

from __future__ import annotations

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem

from . import w3_nova_video, w6_transcribe, w7_geometry
from ._asr_common import spread_words

MOCK_MODEL = "mock"
DEFAULT_TRANSCRIPT = (
    "ek cup paani daalo aur ubaal aane do phir thoda sa adrak kootke daalo "
    "do chammach chai patti daalo dedh chammach cheeni daalo "
    "utna hi doodh daalo aur do baar ubaal aane do chai ready hai"
)

# (fraction of clip, ingredient, form, container, spoken amount, visual amount)
_ADDS = (
    (0.10, "water", "liquid", "steel glass", "ek cup", "one glass"),
    (0.30, "ginger", "crushed", "hand", "thoda sa", "a small piece"),
    (0.45, "tea_leaves", "powder", "steel spoon", "do chammach", "two level spoons"),
    (0.55, "sugar", "powder", "steel spoon", "dedh chammach", "one and a half spoons"),
    (0.70, "milk", "liquid", "steel glass", "utna hi", "one glass"),
)


def _at(duration_s: float, fraction: float) -> float:
    return round(duration_s * fraction, 3)


def _envelope(
    witness: str, version: str, prep: PreprocessResult, items: list[WitnessItem], model: str = MOCK_MODEL
) -> WitnessEnvelope:
    return WitnessEnvelope(
        witness=witness,
        witness_version=version,
        capture_id=prep.capture_id,
        model_id=model,
        input={"mock": True, "sha256": prep.sha256},
        items=items,
    )


def mock_w6(prep: PreprocessResult, transcript: str | None = None) -> WitnessEnvelope:
    text = (transcript or "").strip() or DEFAULT_TRANSCRIPT
    return _envelope(
        w6_transcribe.WITNESS,
        w6_transcribe.VERSION,
        prep,
        spread_words(text, 0.0, max(prep.duration_s, 1.0), w6_transcribe.OVERRIDE_CONFIDENCE),
    )


def mock_w3(prep: PreprocessResult) -> WitnessEnvelope:
    d = max(prep.duration_s, 1.0)
    items = [
        WitnessItem(t=0.0, kind="recipe_hypothesis", data={"dish_hypothesis": "masala chai", "servings_hint": "2"}, confidence=0.7),
        WitnessItem(t=0.0, t_end=_at(d, 0.1), kind="segment", data={"summary": "steel patila on a gas burner, hand-held camera"}, confidence=0.8),
    ]
    for frac, ingredient, form, container, spoken, visual in _ADDS:
        t = _at(d, frac)
        items.append(
            WitnessItem(
                t=t,
                t_end=round(t + min(3.0, d * 0.05), 3),
                kind="ingredient_add",
                data={
                    "ingredient": ingredient,
                    "form": form,
                    "container": container,
                    "amount_spoken": spoken,
                    "amount_visual": visual,
                },
                confidence=0.8,
            )
        )
    items += [
        WitnessItem(t=_at(d, 0.2), kind="technique", data={"name": "boil", "heat": "high", "utensil": "patila"}, confidence=0.8),
        WitnessItem(t=_at(d, 0.8), kind="state_change", data={"what": "milk", "cue": "rises and settles twice"}, confidence=0.75),
        WitnessItem(t=_at(d, 0.3), kind="prep", data={"ingredient": "ginger", "action": "crush", "size_hint": "coarse"}, confidence=0.7),
        WitnessItem(t=_at(d, 0.85), kind="utterance_tip", data={"quote": "do baar ubaal aane do", "meaning_en": "let it rise twice"}, confidence=0.7),
    ]
    items.sort(key=lambda i: i.t)
    return _envelope(w3_nova_video.WITNESS, w3_nova_video.VERSION, prep, items, "mock-nova-video")


def mock_w7(prep: PreprocessResult) -> WitnessEnvelope:
    d = max(prep.duration_s, 1.0)
    t_water, t_milk = _at(d, 0.10), _at(d, 0.70)
    items = [
        WitnessItem(t=t_water, kind="scale", data={"mm_per_px": 0.42, "sigma_mm_per_px": 0.06, "anchors_used": ["steel_glass_rim"]}, confidence=0.72),
        WitnessItem(
            t=t_water,
            kind="container",
            data={"utensil_class": "patila", "diameter_cm": 14.0, "height_cm": 7.0, "capacity_ml": 1000.0,
                  "fill_fraction": 0.24, "fill_ml": 240.0, "sigma_ml": 30.0, "ingredient": "water"},
            confidence=0.7,
        ),
        WitnessItem(t=t_milk, kind="pour", data={"ingredient": "milk", "ml": 235.0, "sigma_ml": 40.0, "method": "stream_integration", "scoop_count": None}, confidence=0.5),
    ]
    for phase, frac, lab in (("start", 0.1, [84.1, 1.8, 10.4]), ("mid", 0.5, [52.0, 14.0, 30.0]), ("done", 0.9, [62.0, 12.0, 28.0])):
        items.append(
            WitnessItem(
                t=_at(d, frac),
                kind="color",
                data={"lab": lab, "white_balance_gains": [1.02, 1.0, 0.96], "specular_fraction": 0.04, "phase": phase},
                confidence=0.6,
            )
        )
    items.sort(key=lambda i: i.t)
    return _envelope(w7_geometry.WITNESS, w7_geometry.VERSION, prep, items, "mock-geometry")


def mock_witnesses(
    prep: PreprocessResult, *, transcript_override: str | None = None
) -> dict[str, WitnessEnvelope]:
    """``w3`` + ``w6`` + ``w7`` for video, just ``w6`` for ``audio_only``."""
    if prep.modality == "audio_only":
        return {w6_transcribe.WITNESS: mock_w6(prep, transcript_override)}
    return {
        w3_nova_video.WITNESS: mock_w3(prep),
        w6_transcribe.WITNESS: mock_w6(prep, transcript_override),
        w7_geometry.WITNESS: mock_w7(prep),
    }
