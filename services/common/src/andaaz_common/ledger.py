"""Cost & latency ledger (thread-safe SQLite) with budget guardrails."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import JevDecision


class BudgetExceededError(RuntimeError):
    """Raised before a model call when the capture or session budget is already spent."""


# USD per 1M tokens: (input, output). First substring match against the lower-cased model id wins,
# so more specific names come first. Estimates reflect Dec 2026 Bedrock on-demand pricing.
_TOKEN_PRICES: tuple[tuple[str, tuple[float, float]], ...] = (
    ("nova-2-pro", (1.25, 10.00)),
    ("nova-2-lite", (0.30, 2.50)),
    ("nova-pro", (0.80, 3.20)),
    ("nova-lite", (0.06, 0.24)),
    ("nova-micro", (0.035, 0.14)),
    ("titan-embed", (0.02, 0.0)),
    ("astra", (5.00, 30.00)),
    ("jev", (0.05, 0.0)),
)
# USD per media minute for media-priced services.
_MEDIA_PRICES_PER_MIN: tuple[tuple[str, float], ...] = (
    ("pegasus", 0.03),
    ("marengo", 0.04),
    ("transcribe", 0.024),
)
# Unknown models are priced like Nova 2 Pro so budgets err on the safe side.
_DEFAULT_TOKEN_PRICE = (1.25, 10.00)


def estimate_cost_usd(
    model_id: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    media_seconds: float = 0.0,
) -> float:
    """Estimated USD cost of one call, from public per-token / per-media-minute prices."""
    name = model_id.lower()
    cost = 0.0
    for marker, per_min in _MEDIA_PRICES_PER_MIN:
        if marker in name:
            cost += media_seconds / 60.0 * per_min
            break
    price_in, price_out = _DEFAULT_TOKEN_PRICE
    for marker, price in _TOKEN_PRICES:
        if marker in name:
            price_in, price_out = price
            break
    else:
        if any(marker in name for marker, _ in _MEDIA_PRICES_PER_MIN):
            price_in = price_out = 0.0
    cost += input_tokens / 1_000_000 * price_in + output_tokens / 1_000_000 * price_out
    return round(cost, 8)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,
    capture_id    TEXT,
    purpose       TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    media_seconds REAL NOT NULL DEFAULT 0,
    cost_usd      REAL NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0,
    ok            INTEGER NOT NULL DEFAULT 1,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS llm_calls_capture ON llm_calls (capture_id);
CREATE TABLE IF NOT EXISTS jev_decisions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    capture_id     TEXT,
    point          TEXT NOT NULL,
    provider       TEXT NOT NULL,
    min_confidence REAL NOT NULL,
    latency_ms     INTEGER NOT NULL DEFAULT 0,
    state_chars    INTEGER NOT NULL DEFAULT 0,
    answers        TEXT NOT NULL,
    confidences    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jev_decisions_capture ON jev_decisions (capture_id);
"""


class CostLedger:
    """Append-only record of every model call and Jev decision."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self._session_cost = 0.0
        target = ":memory:" if path is None else str(path)
        self.path = target
        if target != ":memory:":
            Path(target).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._tx() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._conn as conn:
            yield conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="milliseconds")

    def record_llm_call(
        self,
        *,
        purpose: str,
        model_id: str,
        capture_id: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        media_seconds: float = 0.0,
        cost_usd: float | None = None,
        latency_ms: int = 0,
        ok: bool = True,
        error: str | None = None,
    ) -> float:
        """Persist one call and return its cost (estimated when ``cost_usd`` is ``None``)."""
        cost = (
            estimate_cost_usd(model_id, input_tokens, output_tokens, media_seconds)
            if cost_usd is None
            else float(cost_usd)
        )
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO llm_calls (ts, capture_id, purpose, model_id, input_tokens, "
                "output_tokens, media_seconds, cost_usd, latency_ms, ok, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self._now(),
                    capture_id,
                    purpose,
                    model_id,
                    int(input_tokens),
                    int(output_tokens),
                    float(media_seconds),
                    cost,
                    int(latency_ms),
                    1 if ok else 0,
                    error,
                ),
            )
            self._session_cost += cost
        return cost

    def record_decision(
        self, decision: JevDecision, *, capture_id: str | None = None, state_chars: int = 0
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO jev_decisions (ts, capture_id, point, provider, min_confidence, "
                "latency_ms, state_chars, answers, confidences) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self._now(),
                    capture_id,
                    decision.point,
                    decision.provider,
                    decision.min_confidence,
                    decision.latency_ms,
                    state_chars,
                    json.dumps(decision.answers, ensure_ascii=False, default=str),
                    json.dumps(decision.confidences),
                ),
            )

    def capture_cost(self, capture_id: str) -> float:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE capture_id = ?",
                (capture_id,),
            ).fetchone()
        return float(row[0])

    def session_cost(self) -> float:
        """Spend recorded through this ledger instance since it was created."""
        with self._lock:
            return self._session_cost

    def check_budget(self, capture_id: str | None, limit_usd: float) -> None:
        """Raise :class:`BudgetExceededError` if the capture has already spent ``limit_usd``."""
        if capture_id is None:
            return
        spent = self.capture_cost(capture_id)
        if spent >= limit_usd:
            raise BudgetExceededError(
                f"capture {capture_id!r} spent ${spent:.4f} of its ${limit_usd:.2f} budget"
            )

    def check_session_budget(self, limit_usd: float) -> None:
        spent = self.session_cost()
        if spent >= limit_usd:
            raise BudgetExceededError(f"session spent ${spent:.4f} of its ${limit_usd:.2f} budget")

    def astra_call_count(self, capture_id: str | None = None) -> int:
        sql = "SELECT COUNT(*) FROM llm_calls WHERE LOWER(model_id) LIKE '%astra%'"
        params: tuple[Any, ...] = ()
        if capture_id is not None:
            sql += " AND capture_id = ?"
            params = (capture_id,)
        with self._tx() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def summary(self, capture_id: str | None = None) -> dict[str, Any]:
        where, params = ("WHERE capture_id = ?", (capture_id,)) if capture_id else ("", ())
        with self._tx() as conn:
            total = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(cost_usd), 0), COALESCE(SUM(input_tokens), 0), "
                "COALESCE(SUM(output_tokens), 0), COALESCE(SUM(media_seconds), 0), "
                "COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0), "
                f"COALESCE(AVG(latency_ms), 0) FROM llm_calls {where}",
                params,
            ).fetchone()
            by_model = {
                row["model_id"]: {"calls": row["n"], "cost_usd": row["c"]}
                for row in conn.execute(
                    f"SELECT model_id, COUNT(*) AS n, SUM(cost_usd) AS c FROM llm_calls {where} "
                    "GROUP BY model_id ORDER BY c DESC",
                    params,
                )
            }
            by_purpose = {
                row["purpose"]: {"calls": row["n"], "cost_usd": row["c"]}
                for row in conn.execute(
                    f"SELECT purpose, COUNT(*) AS n, SUM(cost_usd) AS c FROM llm_calls {where} "
                    "GROUP BY purpose ORDER BY c DESC",
                    params,
                )
            }
            decisions = {
                row["provider"]: row["n"]
                for row in conn.execute(
                    f"SELECT provider, COUNT(*) AS n FROM jev_decisions {where} GROUP BY provider",
                    params,
                )
            }
        return {
            "capture_id": capture_id,
            "calls": total[0],
            "cost_usd": round(float(total[1]), 8),
            "input_tokens": total[2],
            "output_tokens": total[3],
            "media_seconds": total[4],
            "failed_calls": total[5],
            "avg_latency_ms": round(float(total[6]), 1),
            "astra_calls": self.astra_call_count(capture_id),
            "by_model": by_model,
            "by_purpose": by_purpose,
            "jev_decisions": decisions,
        }
