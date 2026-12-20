"""Deterministic multi-witness ASR fusion: temporal alignment plus weighted ROVER voting."""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from andaaz_common import FusedTranscript, FusedWord, JevRouter, WitnessEnvelope, WordToken

_LOG = logging.getLogger(__name__)

_INDIC_MIX = {"w4_saaras": 1.25, "w5_deepgram": 1.1, "w6_transcribe": 0.95, "w10_whisper": 0.9, "w11_gpu_asr": 1.15, "w0_captions": 0.7}
_OTHER_INDIC = {"w4_saaras": 1.2, "w5_deepgram": 1.0, "w6_transcribe": 0.95, "w10_whisper": 0.9, "w11_gpu_asr": 1.05, "w0_captions": 0.7}
_ENGLISH = {"w5_deepgram": 1.2, "w6_transcribe": 1.1, "w4_saaras": 0.95, "w10_whisper": 1.0, "w11_gpu_asr": 1.1, "w0_captions": 0.75}
_NEUTRAL = {"w4_saaras": 1.0, "w5_deepgram": 1.0, "w6_transcribe": 1.0, "w10_whisper": 0.95, "w11_gpu_asr": 1.0, "w0_captions": 0.75}

DEFAULT_WITNESS_PRIORS: dict[str, dict[str, float]] = {
    "hi": dict(_INDIC_MIX),
    "hinglish": dict(_INDIC_MIX),
    "kn": dict(_INDIC_MIX),
    "kanglish": dict(_INDIC_MIX),
    "mr": dict(_OTHER_INDIC),
    "ta": dict(_OTHER_INDIC),
    "te": dict(_OTHER_INDIC),
    "en": dict(_ENGLISH),
    "other": dict(_NEUTRAL),
    "unknown": dict(_NEUTRAL),
}

CONFLICT_SHARE = 0.6
NULL_VOTE_CONFIDENCE = 0.5
KEYTERM_DEEPGRAM_BOOST = 1.1
SAMPLE_WORDS = 200


def extract_word_tokens(env: WitnessEnvelope) -> list[WordToken]:
    """Word tokens from ``kind == "word"`` items (``data.word``, ``t``, ``t_end``, ``confidence``)."""
    tokens: list[WordToken] = []
    for item in env.items:
        if item.kind != "word":
            continue
        word = str(item.data.get("word") or item.data.get("text") or "").strip()
        if not word:
            continue
        end = item.t_end if item.t_end is not None else item.t + 0.25
        speaker = item.data.get("speaker")
        tokens.append(
            WordToken(
                word=word,
                start=float(item.t),
                end=float(max(end, item.t)),
                confidence=float(item.confidence if item.confidence is not None else 0.8),
                speaker=None if speaker is None else str(speaker),
                witness=env.witness,
            )
        )
    tokens.sort(key=lambda tok: (tok.start, tok.end))
    return tokens


def _normalize(word: str) -> str:
    text = unicodedata.normalize("NFKC", word).casefold()
    kept = "".join(ch for ch in text if unicodedata.category(ch)[0] not in ("P", "S", "Z", "C"))
    return kept or text.strip()


@dataclass
class _Slot:
    tokens: list[WordToken] = field(default_factory=list)
    mid_sum: float = 0.0

    @property
    def mid(self) -> float:
        return self.mid_sum / len(self.tokens)

    def witnesses(self) -> set[str]:
        return {t.witness for t in self.tokens}

    def add(self, token: WordToken) -> None:
        self.tokens.append(token)
        self.mid_sum += (token.start + token.end) / 2


def _align(tokens: list[WordToken], bucket_s: float, sim_threshold: float) -> list[_Slot]:
    """Group tokens from different witnesses that refer to the same spoken word.

    Tokens join a slot when their midpoints are within ``bucket_s / 2`` (time dominates), or within
    ``3 * bucket_s`` when the normalised text is similar (``fuzz.ratio >= sim_threshold``). A slot
    holds at most one token per witness.
    """
    slots: list[_Slot] = []
    for token in sorted(tokens, key=lambda t: (t.start + t.end) / 2):
        mid = (token.start + token.end) / 2
        norm = _normalize(token.word)
        best: tuple[float, _Slot] | None = None
        for slot in reversed(slots):
            gap = mid - slot.mid
            if gap > 4 * bucket_s:
                break
            if token.witness in slot.witnesses():
                continue
            dt = abs(gap)
            sim = max(fuzz.ratio(norm, _normalize(t.word)) for t in slot.tokens)
            joinable = dt <= bucket_s / 2 or (dt <= 3 * bucket_s and sim >= sim_threshold)
            if not joinable:
                continue
            score = sim - 40.0 * dt / bucket_s
            if best is None or score > best[0]:
                best = (score, slot)
        if best is None:
            slot = _Slot()
            slots.append(slot)
            slot.add(token)
        else:
            best[1].add(token)
    slots.sort(key=lambda s: s.mid)
    return slots


def _vote(
    slot: _Slot,
    weights: dict[str, float],
    spans: dict[str, tuple[float, float]],
    sim_threshold: float,
) -> FusedWord | None:
    scored = [(t, t.confidence * weights.get(t.witness, 1.0)) for t in slot.tokens]
    clusters: list[list[tuple[WordToken, float]]] = []
    for token, score in sorted(scored, key=lambda x: (-x[1], x[0].witness)):
        norm = _normalize(token.word)
        for cluster in clusters:
            if fuzz.ratio(norm, _normalize(cluster[0][0].word)) >= sim_threshold:
                cluster.append((token, score))
                break
        else:
            clusters.append([(token, score)])

    totals = [sum(s for _, s in cluster) for cluster in clusters]
    total_weight = sum(totals) or 1e-9
    win_index = max(range(len(clusters)), key=lambda i: totals[i])
    winner = clusters[win_index]

    # Null (deletion) votes from covering witnesses that heard nothing here.
    null_score = sum(
        weights.get(w, 1.0) * NULL_VOTE_CONFIDENCE
        for w, (lo, hi) in spans.items()
        if w not in slot.witnesses() and lo <= slot.mid <= hi
    )
    if null_score > totals[win_index]:
        return None

    share = totals[win_index] / total_weight
    win_weight = totals[win_index]
    surface = winner[0][0].word
    start = sum(t.start * s for t, s in winner) / win_weight
    end = sum(t.end * s for t, s in winner) / win_weight
    mean_conf = sum(t.confidence * s for t, s in winner) / win_weight
    alternatives = [
        {
            "word": cluster[0][0].word,
            "witnesses": sorted({t.witness for t, _ in cluster}),
            "score": round(totals[i], 4),
        }
        for i, cluster in enumerate(clusters)
        if i != win_index
    ]
    return FusedWord(
        word=surface,
        start=round(start, 3),
        end=round(max(end, start), 3),
        confidence=round(min(1.0, mean_conf * (0.6 + 0.4 * share)), 4),
        witnesses=sorted({t.witness for t, _ in winner}),
        alternatives=alternatives,
        conflict=share < CONFLICT_SHARE and len(clusters) >= 2,
    )


def _sample_text(per_witness: list[tuple[WitnessEnvelope, list[WordToken]]]) -> str:
    _, tokens = max(per_witness, key=lambda item: len(item[1]))
    return " ".join(t.word for t in tokens[:SAMPLE_WORDS])


def _route(router: JevRouter | None, sample: str, capture_id: str | None) -> tuple[str, bool]:
    if router is None or not sample.strip():
        return "unknown", False
    try:
        decision = router.route_asr_weights(sample, capture_id=capture_id)
    except Exception as err:  # routing must never break fusion
        _LOG.warning("J6 routing failed (%s); using neutral priors", err)
        return "unknown", False
    lang_mix = str(decision.answers.get("lang_mix") or "other")
    return lang_mix, bool(decision.answers.get("keyterm_dense"))


def _text(words: list[FusedWord]) -> str:
    return " ".join(w.word for w in words)


def fuse_transcripts(
    witnesses: list[WitnessEnvelope],
    *,
    witness_weights: dict[str, float] | None = None,
    router: JevRouter | None = None,
    capture_id: str | None = None,
    bucket_s: float = 0.35,
    sim_threshold: float = 72.0,
) -> FusedTranscript:
    """ROVER-style fusion of word-level ASR witnesses (W0/W4/W5/W6) into one transcript."""
    per_witness = [
        (env, tokens)
        for env in witnesses
        if env.status == "done" and (tokens := extract_word_tokens(env))
    ]
    if not per_witness:
        return FusedTranscript(text="", words=[], conflicts=[])

    cid = capture_id or per_witness[0][0].capture_id
    if len(per_witness) == 1:
        env, tokens = per_witness[0]
        lang_mix, _ = _route(router, _sample_text(per_witness), cid)
        words = [
            FusedWord(word=t.word, start=t.start, end=t.end, confidence=t.confidence, witnesses=[env.witness])
            for t in tokens
        ]
        return FusedTranscript(text=_text(words), words=words, conflicts=[], language_mix=lang_mix)

    lang_mix = "unknown"
    if witness_weights is None:
        lang_mix, dense = _route(router, _sample_text(per_witness), cid)
        weights = dict(DEFAULT_WITNESS_PRIORS.get(lang_mix, DEFAULT_WITNESS_PRIORS["other"]))
        if dense and "w5_deepgram" in weights:
            weights["w5_deepgram"] *= KEYTERM_DEEPGRAM_BOOST
    else:
        weights = dict(witness_weights)

    spans = {env.witness: (tokens[0].start, max(t.end for t in tokens)) for env, tokens in per_witness}
    all_tokens = [t for _, tokens in per_witness for t in tokens]
    words: list[FusedWord] = []
    for slot in _align(all_tokens, bucket_s, sim_threshold):
        fused = _vote(slot, weights, spans, sim_threshold)
        if fused is not None:
            words.append(fused)
    words.sort(key=lambda w: (w.start, w.end))
    return FusedTranscript(
        text=_text(words),
        words=words,
        conflicts=[w for w in words if w.conflict],
        language_mix=lang_mix,
    )


def transcript_window(transcript: FusedTranscript, t0: float, t1: float) -> str:
    """Fused text between ``t0`` and ``t1`` (used by the orchestrator's ``transcript_window`` tool)."""
    return " ".join(w.word for w in transcript.words if w.end >= t0 and w.start <= t1)


