"""The YouTube suites' checks catch what they claim to (no media or network needed)."""

from __future__ import annotations

import copy

from andaaz_eval.ingest_suite import robustness
from andaaz_eval.live_score import score as live_score
from andaaz_eval.output_suite import live_modes, scaling_problems, voice_problems


def _graph() -> dict:
    return {
        "meta": {"title": "Masala chai", "servings_base": 2},
        "ingredients": [
            {"id": "water", "name": "Water", "quantity": {"ml": 240}},
            {"id": "milk", "name": "Milk", "quantity": {"ml": 120}},
            {"id": "salt", "name": "Salt", "quantity": {"to_taste": True}},
        ],
        "steps": [
            {"index": 0, "id": "s0", "instruction": "Boil 1 cup water.", "inputs": [{"ref": "water"}],
             "checks": [{"kind": "portion", "target": {"ml": 120, "ingredient": "milk"}}]},
            {"index": 1, "id": "s1", "instruction": "Boil till light brown.", "duration": {"expected_s": 120},
             "checks": [{"kind": "doneness", "target": {"color_ref_lab": [60, 10, 28]}, "tolerance": {"delta_e": 8}}]},
        ],
        "open_questions": [],
    }


def test_robustness_flags_what_mom_and_the_learner_would_hit():
    g = _graph()
    assert robustness(g, []) == []
    g["ingredients"].append({"id": "bell", "name": "Bell"})
    g["open_questions"] = [{"question": "Was it about 5 ml?", "status": "open"}] * 4
    g["steps"][0]["instruction"] = "Add {ing_3}."
    problems = " | ".join(robustness(g, []))
    assert "filler word" in problems and "4 questions" in problems
    assert "metric unit" in problems and "placeholder" in problems


def test_scaling_catches_wrong_direction_and_stale_step_text(monkeypatch):
    monkeypatch.setattr("andaaz_eval.output_suite._schema_errors", lambda graph: [])  # a minimal graph on purpose
    base = _graph()
    doubled = copy.deepcopy(base)
    doubled["ingredients"][0]["quantity"]["ml"] = 480
    doubled["ingredients"][1]["quantity"]["ml"] = 240
    doubled["steps"][0]["instruction"] = "Boil 2 cups water."
    assert scaling_problems(base, doubled, 2.0) == []
    wrong = copy.deepcopy(doubled)
    wrong["ingredients"][1]["quantity"]["ml"] = 60
    wrong["steps"][0]["instruction"] = base["steps"][0]["instruction"]
    found = " | ".join(scaling_problems(base, wrong, 2.0))
    assert "milk went the wrong way" in found and "no step text changed" in found


def test_live_modes_follow_the_phone_rules():
    rows, problems = live_modes(_graph())
    assert [r["mode"] for r in rows] == ["fill_line", "doneness"] and problems == []
    g = _graph()
    g["steps"][0]["checks"][0]["target"]["ml"] = 30  # a spoon's worth: no fill line in a 260 ml katori
    g["steps"][1]["checks"][0]["target"]["color_ref_lab"] = [160, 10]
    rows, problems = live_modes(g)
    assert rows[0]["mode"] == "none" and any("not a Lab colour" in p for p in problems)


def test_voice_lines_need_one_speakable_line_per_step():
    g = _graph()
    lines = [{"kind": "step", "text": "Boil 1 cup water.", "audio_url": None},
             {"kind": "step", "text": "Add None.", "audio_url": None}]
    assert voice_problems(lines, g) == ["unspeakable step line: 'Add None.'"]
    assert "1 step lines for 2 steps" in voice_problems(lines[:1], g)


def _events(*rows: tuple[float, str, str]) -> list[tuple[float, str, str]]:
    frames = [(t / 4, "frame", "1,-,,0.000,") for t in range(0, 120)]
    return sorted(frames + [(0.0, "mom_lab", "60,10,28"), *rows])


def test_live_score_checks_timing_answers_and_steps():
    sc = {"id": "x", "step": {"check": "doneness"}, "expect": {
        "done_said": {"after_s": 20, "before_s": 30}, "answers": [{"t": 5, "contains": "oil"}],
        "step_after": {"t": 28, "index": 1}, "no_pan_windows": [[0, 2]]}}
    good = live_score(sc, _events((5.5, "say", "Mom used oil 2 tbsp here."),
                                  (24.0, "say", "That looks like mom's colour. Say next when you're happy with it."),
                                  (28.0, "step", "1")))
    assert good["checks"] == {"mom_ref_found": True, "no_pan@0": False, "done_in_window": True, "answer@5": True,
                              "step_after": True, "chatter": True}
    early = live_score(sc, _events((10.0, "say", "That looks like mom's colour.")))
    assert not early["checks"]["done_in_window"] and not early["checks"]["answer@5"]
