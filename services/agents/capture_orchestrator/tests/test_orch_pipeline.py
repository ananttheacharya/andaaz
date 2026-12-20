"""run_capture_pipeline: preloaded witnesses, ablation filtering, mocked Nova 2 enrichment, voice notes."""

from __future__ import annotations

import json

import pytest
from andaaz_orchestrator_helpers import FakeBedrock, StubRouter, offline_settings

from andaaz_common.bedrock import BedrockResponse
from andaaz_common.ledger import CostLedger
from andaaz_common.models import validate_recipe_graph
from andaaz_common.router import JevRouter
from andaaz_orchestrator.pipeline import AstraInvariantError, run_capture_pipeline
from andaaz_orchestrator.tools import OrchestratorToolchain


def run(fx, catalog, settings, **kw):
    return run_capture_pipeline(
        None, preloaded_witnesses=fx["witnesses"], settings=settings, catalog=catalog, dish_hint=fx.get("dish_hint"),
        servings_hint=fx.get("servings_hint"), languages=fx.get("languages"), **kw,
    )


def test_preloaded_witnesses_offline(catalog, settings, fixtures):
    result = run(fixtures["chai_hinglish"], catalog, settings, offline=True)
    assert result.capture_id == "fx_chai_hinglish" and result.modality == "video"
    assert validate_recipe_graph(result.graph) == []
    assert result.verification is not None and result.verification.passed
    assert set(result.witnesses) == {"w1_pegasus_segments", "w3_nova_video", "w6_transcribe", "w7_geometry"}
    assert result.cost_summary["astra_calls"] == 0 and result.cost_summary["calls"] == 0
    assert result.cost_summary["witness_cost_usd"] == pytest.approx(0.02)


def test_ablation_config_a_versus_f(catalog, settings, fixtures):
    fx = fixtures["gajar_halwa_worst_case_andaaz"]
    config_a = run(fx, catalog, settings, offline=True, enabled_witnesses={"w2"})  # W2 only (absent here)
    config_c = run(fx, catalog, settings, offline=True, enabled_witnesses={"w1", "w6_transcribe"})
    config_f = run(fx, catalog, settings, offline=True)
    for result in (config_a, config_c, config_f):
        assert validate_recipe_graph(result.graph) == []
    assert config_a.witnesses == {} and config_a.modality == "audio_only"
    assert config_a.graph.ingredients == [] and len(config_a.graph.steps) == 1
    assert config_a.graph.meta.status == "needs_answers" and config_a.graph.open_questions[0].priority == 1
    assert set(config_c.witnesses) == {"w1_pegasus_segments", "w6_transcribe"}
    refs_c = {i.catalog_ref for i in config_c.graph.ingredients}
    refs_f = {i.catalog_ref for i in config_f.graph.ingredients}
    assert "cashew" not in refs_c and {"cashew", "raisins"} <= refs_f, "silent additions need W3"
    sugar_f = next(i for i in config_f.graph.ingredients if i.catalog_ref == "sugar")
    assert sugar_f.quantity.method == "geometry", "W7 pour drives sugar only when geometry is enabled"


def _enrichment_patch(graph_title: str) -> dict:
    return {
        "title": graph_title,
        "title_native": "मसाला चाय",
        "steps": [{"id": "s1_boil_water", "instruction": "Bring 1 cup of water to a boil on high heat with crushed ginger.",
                   "tips": ["Crush the ginger just before adding it."]},
                  {"id": "not_a_step", "instruction": "ignored"}],
        "ingredients": [{"id": "water", "name_native": "पानी"}],
        "questions": [{"id": "q_sugar", "question_native": "चीनी छोटे चम्मच से डाली थी या बड़े से?"}],
    }


def test_mocked_nova_enrichment_uses_jev_and_never_astra(catalog, settings, fixtures):
    tool_turn = BedrockResponse(text="Checking the transcript.", model_id="x", stop_reason="tool_use", tool_uses=[
        {"toolUseId": "tu1", "name": "transcript_window", "input": {"t0": 0, "t1": 10}},
        {"toolUseId": "tu2", "name": "inspect_clip", "input": {"t0": 12, "t1": 20, "question": "tea spoon size?"}},
    ])
    fake = FakeBedrock(settings, converse_script=[tool_turn], synthesis=_enrichment_patch("Mummy ki masala chai"))
    router = StubRouter(tier="nova_pro_high", escalate="inspect_clip")
    result = run(fixtures["chai_hinglish"], catalog, settings, bedrock=fake, router=router)
    graph = result.graph
    assert validate_recipe_graph(graph) == []
    assert graph.meta.title == "Mummy ki masala chai" and graph.meta.title_native == "मसाला चाय"
    step = next(s for s in graph.steps if s.id == "s1_boil_water")
    assert step.instruction.startswith("Bring 1 cup") and step.tips == ["Crush the ginger just before adding it."]
    sugar_q = next(q for q in graph.open_questions if q.id == "q_sugar")
    assert sugar_q.question_native.startswith("चीनी")
    # Quantities and structure are untouched by the language model.
    sugar = next(i for i in graph.ingredients if i.catalog_ref == "sugar")
    assert sugar.quantity.unit == "chammach" and sugar.quantity.method == "speech"

    points = router.points()  # J6 may come first: ASR fusion asks Jev for language weights
    assert points.count("J1") == 1 and points.count("J5") >= 1
    assert points.index("J1") < points.index("J5")
    assert result.cost_summary["enrichment"]["tool_calls"] == ["transcript_window", "inspect_clip"]
    tool_calls = [c for c in fake.calls if c.get("purpose") == "orchestrator_tools"]
    synthesis = [c for c in fake.calls if c.get("purpose") == "orchestrator_synthesis"]
    assert 1 <= len(tool_calls) <= 4 and len(synthesis) == 1
    assert tool_calls[0]["reasoning_effort"] == "high" and tool_calls[0]["model_id"] == settings.model_nova_pro
    assert {t["toolSpec"]["name"] for t in tool_calls[0]["tools"]} >= {"inspect_clip", "transcript_window", "measure"}
    second = tool_calls[1]["messages"]
    assert any("toolResult" in block for msg in second for block in msg["content"]), "tool results fed back"
    assert all("astra" not in c.get("model_id", "").lower() for c in fake.calls)
    assert fake.ledger.astra_call_count(result.capture_id) == 0
    assert result.cost_summary["astra_calls"] == 0 and result.cost_summary["calls"] >= 3
    nova = next(w for w in graph.provenance.witnesses if w.name == "orchestrator_nova")
    assert nova.version == "applied" and nova.model_id == settings.model_nova_pro
    assert graph.provenance.cost_usd > 0
    assert any(c.get("purpose") == "verifier_falsify" for c in fake.calls)


def test_malformed_nova_output_falls_back_to_deterministic_draft(catalog, settings, fixtures):
    fx = fixtures["chai_hinglish"]
    offline = run(fx, catalog, settings, offline=True, verify=False).graph
    fake = FakeBedrock(settings, synthesis=None)  # synthesis returns no parsable JSON
    result = run(fx, catalog, settings, bedrock=fake, router=StubRouter(), verify=False)
    assert validate_recipe_graph(result.graph) == []
    assert result.graph.meta.title == offline.meta.title
    nova = next(w for w in result.graph.provenance.witnesses if w.name == "orchestrator_nova")
    assert nova.version.startswith("fallback")
    assert "+" in result.graph.provenance.pipeline_version


def test_patch_that_breaks_schema_is_rejected(catalog, settings, fixtures):
    bad = {"title": "", "steps": [{"id": "s1_boil_water", "instruction": 42, "tips": "not a list"}],
           "ingredients": [{"id": "water", "catalog_ref": "definitely_not_in_catalog"}]}
    fake = FakeBedrock(settings, synthesis=bad)
    result = run(fixtures["chai_hinglish"], catalog, settings, bedrock=fake, router=StubRouter(), verify=False)
    assert validate_recipe_graph(result.graph) == []
    water = next(i for i in result.graph.ingredients if i.id == "water")
    assert water.catalog_ref == "water"
    assert result.graph.meta.title == "Masala chai"


def test_astra_invariant_is_enforced(catalog, settings, fixtures):
    ledger = CostLedger(None)
    ledger.record_llm_call(purpose="rogue", model_id=settings.model_astra, capture_id="fx_chai_hinglish")
    with pytest.raises(AstraInvariantError):
        run(fixtures["chai_hinglish"], catalog, settings, offline=True, ledger=ledger)


def test_voice_note_end_to_end_maps_visual_escalations_to_ask_mom(catalog, settings, fixtures):
    fx = fixtures["rava_upma_grain_voice_note"]
    fake = FakeBedrock(settings, synthesis={"steps": []})
    router = JevRouter(settings, bedrock=None, ledger=fake.ledger)  # static rules, real J5 mapping
    result = run(fx, catalog, settings, bedrock=fake, router=router)
    assert result.modality == "audio_only" and result.graph.meta.source.modality == "audio_only"
    assert validate_recipe_graph(result.graph) == []
    tools_offered = {t["toolSpec"]["name"] for c in fake.calls if c.get("purpose") == "orchestrator_tools"
                     for t in c["tools"]}
    assert tools_offered and not tools_offered & {"inspect_clip", "second_opinion", "inspect_frames", "measure"}
    actions = {p["action"] for p in result.cost_summary["enrichment"]["probes"]}
    assert actions and actions <= {"accept", "ask_mom"}, "voice notes never trigger visual probes"
    assert result.cost_summary["jev_decisions"]["static_rule"] >= len(result.cost_summary["enrichment"]["probes"])
    assert len(result.graph.open_questions or []) <= 5
    assert fake.ledger.astra_call_count() == 0


def test_nova_text_only_bounds_calls_and_skips_visual_tools(catalog, fixtures):
    fx = fixtures["chai_hinglish"]  # has video witnesses (W1/W3/W7); text-only must skip them anyway
    text_only_settings = offline_settings(nova_text_only=True)
    fake = FakeBedrock(text_only_settings, synthesis={"steps": []})
    router = JevRouter(text_only_settings, bedrock=None, ledger=fake.ledger)  # static rules, real J5 mapping
    result = run(fx, catalog, text_only_settings, bedrock=fake, router=router)
    assert validate_recipe_graph(result.graph) == []
    assert result.cost_summary["enrichment"]["nova_text_only"] is True
    tool_calls = [c for c in fake.calls if c.get("purpose") == "orchestrator_tools"]
    synthesis = [c for c in fake.calls if c.get("purpose") == "orchestrator_synthesis"]
    assert len(tool_calls) == 1, "text-only takes exactly one tool turn, never the full budget"
    assert len(synthesis) == 1
    assert len(tool_calls) + len(synthesis) <= 4, "stay inside the tight Bedrock per-minute quota"
    offered = {t["toolSpec"]["name"] for c in tool_calls for t in c["tools"]}
    assert offered and not offered & {"inspect_clip", "second_opinion", "inspect_frames", "measure"}
    actions = {p["action"] for p in result.cost_summary["enrichment"]["probes"]}
    assert actions <= {"accept", "ask_mom"}, "text-only never escalates to a visual tool"


def test_nova_text_only_falls_back_to_rule_builder_on_throttle(catalog, fixtures):
    fx = fixtures["chai_hinglish"]
    text_only_settings = offline_settings(nova_text_only=True)
    offline_graph = run(fx, catalog, text_only_settings, offline=True, verify=False).graph

    class ThrottledBedrock(FakeBedrock):
        def converse(self, **kwargs):
            raise RuntimeError("ThrottlingException: rate exceeded")

    fake = ThrottledBedrock(text_only_settings)
    result = run(fx, catalog, text_only_settings, bedrock=fake, router=StubRouter(), verify=False)
    assert validate_recipe_graph(result.graph) == []
    assert result.graph.meta.title == offline_graph.meta.title, "mom never sees the throttle error"
    nova = next(w for w in result.graph.provenance.witnesses if w.name == "orchestrator_nova")
    assert nova.version.startswith("fallback")


def test_transcript_override_voice_note(catalog, settings):
    text = "ek katori mota rava lo. teen katori paani garam karo. swaad anusaar namak daalo. phir rava daalo."
    result = run_capture_pipeline(None, preloaded_witnesses={}, transcript_override=text, settings=settings,
                                  catalog=catalog, dish_hint="upma", offline=True, modality_override="audio_only")
    refs = {i.catalog_ref for i in result.graph.ingredients}
    assert {"rava_coarse", "water", "salt"} <= refs
    salt = next(i for i in result.graph.ingredients if i.catalog_ref == "salt")
    assert salt.quantity.to_taste
    assert validate_recipe_graph(result.graph) == []


def test_bundle_is_written(catalog, settings, fixtures, tmp_path):
    result = run(fixtures["unseen_aglio_olio"], catalog, settings, offline=True, out_dir=tmp_path)
    graph_path = result.bundle_paths.get("graph.json")
    assert graph_path is not None and graph_path.exists()
    assert validate_recipe_graph(json.loads(graph_path.read_text(encoding="utf-8"))) == []


def test_toolchain_dispatch_is_safe(catalog, settings, fixtures):
    tools = OrchestratorToolchain(catalog=catalog, settings=settings, witnesses=fixtures["chai_hinglish"]["witnesses"])
    assert tools.dispatch("no_such_tool", {})["ok"] is False
    assert tools.dispatch("convert", {"value": "abc", "unit": "cup"})["ok"] is False
    converted = tools.dispatch("convert", {"value": 2, "unit": "tbsp", "ingredient": "ghee"})
    assert converted["ok"] and converted["ml"][1] == pytest.approx(30) and converted["g"][1] == pytest.approx(27.3)
    clip = tools.dispatch("inspect_clip", {"t0": 30, "t1": 10, "question": "what is added?"})
    assert clip["ok"] and clip["source"] == "cached_witnesses" and clip["t0"] < clip["t1"]
    measured = tools.dispatch("measure", {"t": 24, "object": "patila"})
    assert measured["ok"] and measured["items"][0]["kind"] == "container"
    looked = tools.dispatch("catalog_lookup", {"kind": "ingredient", "term": "elaichi"})
    assert looked["hits"][0]["id"] == "cardamom"
    priors = tools.dispatch("dish_priors", {"dish": "masala chai"})
    assert priors["found"] and "milk_ml" in priors["typical_ratios"]
    added = tools.dispatch("add_question", {"question": "Which tea brand?", "priority": 9})
    assert added["ok"] and tools.questions[0]["priority"] == 5
    assert tools.to_strands_tools() == [] or len(tools.to_strands_tools()) == len(tools.bedrock_tool_specs())


def test_music_only_captions_warn_instead_of_a_silent_blank_recipe(catalog, settings):
    """A YouTube video with only [Music] captions (poha, khichdi in eval/manifests/wild_videos.yaml) names nothing."""
    words = [{"t": float(i), "kind": "word", "data": {"word": w}, "t_end": i + 0.5, "confidence": 0.9}
             for i, w in enumerate(["[Music]", "oh", "[Music]"])]
    w0 = {"witness": "w0_captions", "witness_version": "1", "capture_id": "fx_music_only", "model_id": "youtube.captions",
          "input": {}, "items": words, "raw_uri": None, "status": "done", "skip_reason": None,
          "usage": {"input_tokens": 0, "output_tokens": 0, "media_seconds": 3.0, "cost_usd": 0.0},
          "created_at": "2026-12-20T00:00:00Z"}
    result = run_capture_pipeline(None, preloaded_witnesses={"w0_captions": w0}, settings=settings, catalog=catalog,
                                  offline=True)
    assert result.graph.ingredients == []
    assert any("recipe came out empty" in w or "will be empty" in w for w in result.warnings)
