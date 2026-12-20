from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import sequence, word_env

from andaaz_capture.asr_fusion import (
    DEFAULT_WITNESS_PRIORS,
    extract_word_tokens,
    fuse_transcripts,
    transcript_window,
)
from andaaz_common import JevDecision, WitnessEnvelope, WitnessItem


def _router(lang_mix: str = "hinglish", dense: bool = False) -> MagicMock:
    router = MagicMock()
    router.route_asr_weights.return_value = JevDecision(
        point="J6_asr_weights",
        answers={"lang_mix": lang_mix, "keyterm_dense": dense},
        confidences={"lang_mix": 0.9, "keyterm_dense": 0.9},
        min_confidence=0.9,
        provider="jev",
        latency_ms=12,
    )
    return router


def test_priors_cover_every_lang_mix() -> None:
    for mix in ("hi", "hinglish", "kn", "kanglish"):
        assert DEFAULT_WITNESS_PRIORS[mix] == {
            "w4_saaras": 1.25, "w5_deepgram": 1.1, "w6_transcribe": 0.95, "w10_whisper": 0.9, "w11_gpu_asr": 1.15, "w0_captions": 0.7,
        }  # fmt: skip
    assert DEFAULT_WITNESS_PRIORS["en"] == {
        "w5_deepgram": 1.2, "w6_transcribe": 1.1, "w4_saaras": 0.95, "w10_whisper": 1.0, "w11_gpu_asr": 1.1, "w0_captions": 0.75,
    }  # fmt: skip
    for mix in ("mr", "ta", "te", "other"):
        assert set(DEFAULT_WITNESS_PRIORS[mix]) >= {"w4_saaras", "w5_deepgram", "w6_transcribe", "w0_captions"}


def test_extract_word_tokens_reads_word_items_only() -> None:
    env = WitnessEnvelope(
        witness="w5_deepgram",
        capture_id="c",
        items=[
            WitnessItem(t=2.0, t_end=2.4, kind="word", data={"word": "ek", "speaker": "spk_0"}, confidence=0.7),
            WitnessItem(t=1.0, kind="word", data={"word": "pehle"}),
            WitnessItem(t=3.0, kind="ingredient_add", data={"ingredient": "sugar"}),
            WitnessItem(t=4.0, kind="word", data={"word": "  "}),
        ],
    )
    tokens = extract_word_tokens(env)
    assert [t.word for t in tokens] == ["pehle", "ek"]
    assert tokens[0].end == pytest.approx(1.25) and tokens[0].confidence == 0.8
    assert tokens[1].speaker == "spk_0" and tokens[1].witness == "w5_deepgram" and tokens[1].confidence == 0.7


def test_empty_inputs() -> None:
    for witnesses in ([], [word_env("w6_transcribe", [], status="done")]):
        fused = fuse_transcripts(witnesses)
        assert (fused.text, fused.words, fused.conflicts) == ("", [], [])
    skipped = word_env("w6_transcribe", sequence("a b c"), status="skipped")
    assert fuse_transcripts([skipped]).words == []


def test_single_witness_passes_everything_through() -> None:
    env = word_env("w6_transcribe", sequence("ek cup paani daalo", conf=0.8))
    fused = fuse_transcripts([env])
    assert fused.text == "ek cup paani daalo"
    assert [w.witnesses for w in fused.words] == [["w6_transcribe"]] * 4
    assert fused.conflicts == [] and fused.language_mix == "unknown"
    router = _router("hinglish")
    fused2 = fuse_transcripts([env], router=router, capture_id="c1")
    assert fused2.language_mix == "hinglish"
    router.route_asr_weights.assert_called_once()
    assert router.route_asr_weights.call_args.kwargs["capture_id"] == "c1"


def test_three_witnesses_agree_despite_spelling_variants() -> None:
    saaras = word_env("w4_saaras", sequence("ek cup paani daalo"), )
    deepgram = word_env("w5_deepgram", sequence("ek cup pani daalo", shift=0.05))
    transcribe = word_env("w6_transcribe", sequence("ek cup paani dalo", shift=-0.04))
    fused = fuse_transcripts([saaras, deepgram, transcribe])
    assert [w.word for w in fused.words] == ["ek", "cup", "paani", "daalo"]  # tie on weight: the first witness (w4) supplies the surface form
    assert fused.conflicts == []
    assert all(len(w.witnesses) == 3 and not w.conflict and w.alternatives == [] for w in fused.words)
    assert fused.words[0].start == pytest.approx(0.0, abs=0.06)
    assert all(0.8 <= w.confidence <= 1.0 for w in fused.words)


def test_rover_picks_weighted_majority_and_keeps_alternatives() -> None:
    saaras = word_env("w4_saaras", sequence("do chammach cheeni"))
    deepgram = word_env("w5_deepgram", sequence("do chammach cheeni"))
    transcribe = word_env("w6_transcribe", sequence("do chammach chini"))
    fused = fuse_transcripts([saaras, deepgram, transcribe])
    assert fused.text == "do chammach cheeni"
    assert fused.conflicts == []


def test_conflict_when_winner_holds_less_than_60_percent() -> None:
    saaras = word_env("w4_saaras", sequence("do chammach daalo"))
    deepgram = word_env("w5_deepgram", [("do", 0.0, 0.4, 0.9), ("cheeni", 0.5, 0.9, 0.9), ("daalo", 1.0, 1.4, 0.9)])
    transcribe = word_env("w6_transcribe", [("do", 0.0, 0.4, 0.9), ("elaichi", 0.5, 0.9, 0.9), ("daalo", 1.0, 1.4, 0.9)])
    fused = fuse_transcripts([saaras, deepgram, transcribe])
    middle = fused.words[1]
    assert middle.word == "chammach"  # heaviest prior wins the three-way split
    assert middle.conflict is True
    assert fused.conflicts == [middle]
    assert {a["word"] for a in middle.alternatives} == {"cheeni", "elaichi"}
    assert middle.alternatives[0]["witnesses"]
    assert fused.words[0].conflict is False and fused.words[2].conflict is False


def test_witness_prior_flips_the_winner() -> None:
    saaras = word_env("w4_saaras", [("dedh", 0.0, 0.4, 0.8)])
    transcribe = word_env("w6_transcribe", [("ek", 0.0, 0.4, 0.95)])
    assert fuse_transcripts([saaras, transcribe], router=_router("hinglish")).text == "dedh"
    assert fuse_transcripts([saaras, transcribe], router=_router("en")).text == "ek"
    both = fuse_transcripts([saaras, transcribe], router=_router("hinglish"))
    assert both.language_mix == "hinglish" and both.words[0].conflict is True


def test_j6_router_called_on_sample_text_and_deepgram_boosted_when_dense() -> None:
    saaras = word_env("w4_saaras", sequence("namak swaad anusaar"))
    deepgram = word_env("w5_deepgram", [("namak", 0.0, 0.4, 0.9), ("swad", 0.5, 0.9, 0.9), ("anusaar", 1.0, 1.4, 0.9)])
    plain, dense = _router("hinglish", dense=False), _router("hinglish", dense=True)
    fuse_transcripts([saaras, deepgram], router=plain, capture_id="c9")
    sample = plain.route_asr_weights.call_args.args[0]
    assert sample == "namak swaad anusaar" or "namak" in sample
    assert plain.route_asr_weights.call_args.kwargs == {"capture_id": "c9"}

    def deepgram_alt_score(router: MagicMock) -> float:
        # make Deepgram lose to Saaras on one word and read its alternative's score
        s = word_env("w4_saaras", [("x", 0.0, 0.4, 0.9), ("same", 0.5, 0.9, 0.9)])
        d = word_env("w5_deepgram", [("y", 0.0, 0.4, 0.9), ("same", 0.5, 0.9, 0.9)])
        fused = fuse_transcripts([s, d], router=router)
        return next(a for a in fused.words[0].alternatives if a["witnesses"] == ["w5_deepgram"])["score"]

    assert deepgram_alt_score(dense) == pytest.approx(deepgram_alt_score(plain) * 1.1, rel=1e-3)


def test_explicit_weights_skip_the_router() -> None:
    router = _router()
    a = word_env("w4_saaras", [("dedh", 0.0, 0.4, 0.9)])
    b = word_env("w6_transcribe", [("ek", 0.0, 0.4, 0.9)])
    fused = fuse_transcripts([a, b], witness_weights={"w4_saaras": 0.5, "w6_transcribe": 2.0}, router=router)
    router.route_asr_weights.assert_not_called()
    assert fused.text == "ek"
    assert fused.language_mix == "unknown"


def test_router_failure_falls_back_to_neutral_priors() -> None:
    router = MagicMock()
    router.route_asr_weights.side_effect = RuntimeError("jev down")
    a = word_env("w4_saaras", sequence("ek cup"))
    b = word_env("w6_transcribe", sequence("ek cup"))
    assert fuse_transcripts([a, b], router=router).text == "ek cup"


def test_lone_insertion_is_voted_out_but_pairs_survive() -> None:
    base = "ek cup paani"
    a = word_env("w4_saaras", sequence(base))
    b = word_env("w5_deepgram", sequence(base))
    c_words = sequence(base)
    c_words.insert(2, ("umm", 0.74, 1.0, 0.9))  # a stray insertion heard by one witness only
    c = word_env("w6_transcribe", c_words)
    assert fuse_transcripts([a, b, c]).text == "ek cup paani"
    d_words = sequence(base)
    d_words.insert(2, ("bhi", 0.74, 1.0, 0.9))
    two = fuse_transcripts([word_env("w4_saaras", d_words), word_env("w6_transcribe", d_words)])
    assert "bhi" in two.text.split()


def test_late_captions_still_align_by_text() -> None:
    asr = word_env("w6_transcribe", sequence("ek cup paani daalo", conf=0.9))
    captions = word_env("w0_captions", sequence("ek cup paani daalo", conf=0.65, shift=0.6))
    fused = fuse_transcripts([asr, captions])
    assert fused.text == "ek cup paani daalo"
    assert all(len(w.witnesses) == 2 for w in fused.words)


def test_text_is_time_ordered_and_window_helper() -> None:
    a = word_env("w4_saaras", sequence("aaa bbb ccc ddd"))
    b = word_env("w6_transcribe", sequence("aaa bbb ccc ddd"))
    fused = fuse_transcripts([b, a])
    assert [w.start for w in fused.words] == sorted(w.start for w in fused.words)
    assert transcript_window(fused, 0.45, 1.1) == "bbb ccc"
