"""SQLite + FTS5 + RapidFuzz multilingual culinary knowledge base store."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from rapidfuzz import fuzz, process

from andaaz_catalog.transliterate import normalize_indic_roman, phonetic_key

_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _load_yaml_file(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_LOADER)

_SLUG_RE = re.compile(r"^[a-z0-9_]+$")
_VALID_UNIT_KINDS = frozenset(
    {"volume", "mass", "count", "length", "event_count", "time", "vague"}
)
_VALID_SENSITIVITIES = frozenset({"high", "medium", "low"})
_VALID_UTENSIL_SHAPES = frozenset(
    {"frustum", "spherical_cap", "cylinder", "flat", "other"}
)
_SEED_FILES: tuple[tuple[str, str, str], ...] = (
    ("unit", "units.yaml", "units"),
    ("ingredient", "ingredients.yaml", "ingredients"),
    ("utensil", "utensils.yaml", "utensils"),
    ("technique", "techniques.yaml", "techniques"),
    ("dish", "dishes.yaml", "dishes"),
)
_CACHE_SCHEMA_VERSION = "1"


def _default_seeds_dir() -> Path:
    """Walk upward from this module to locate repo-root db/seeds."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "db" / "seeds"
        if (candidate / "units.yaml").is_file():
            return candidate
    raise FileNotFoundError(
        f"Could not locate db/seeds/units.yaml walking upward from {here}"
    )


def _normalize_lang(lang: str | None) -> str | None:
    if not lang:
        return None
    cleaned = lang.strip().lower()
    if not cleaned:
        return None
    # Fold BCP-47 locale codes like 'hi-IN' or 'kn_IN' -> 'hi', 'kn'
    return re.split(r"[-_]", cleaned, maxsplit=1)[0]


class LookupHit(BaseModel):
    """Ranked catalog entity match returned by CatalogStore lookup methods."""

    id: str
    name: str
    score: float
    matched_term: str
    record: dict[str, Any]


@dataclass(slots=True, frozen=True)
class _AliasEntry:
    entity_id: str
    lang: str
    term: str
    term_lower: str
    norm_term: str
    phon_term: str
    is_canonical: bool


class CatalogStore:
    """Multilingual culinary ontology backed by YAML seeds and a SHA-256 cached SQLite/FTS5 index."""

    def __init__(
        self,
        seeds_dir: Path | str | None = None,
        db_path: Path | str | None = None,
    ) -> None:
        self.seeds_dir: Path = (
            Path(seeds_dir).resolve() if seeds_dir is not None else _default_seeds_dir()
        )
        self.db_path: str = ":memory:" if db_path is None else str(Path(db_path))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._seeds_stat: tuple[tuple[int, int], ...] = self._compute_seeds_stat()
        self.seeds_sha256: str = self._compute_seeds_sha256()
        self.cache_rebuilt: bool = False

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

        self._records: dict[str, dict[str, dict[str, Any]]] = {
            "unit": {},
            "ingredient": {},
            "utensil": {},
            "technique": {},
            "dish": {},
        }
        self._aliases: dict[str, list[_AliasEntry]] = {
            "unit": [],
            "ingredient": [],
            "utensil": [],
            "technique": [],
            "dish": [],
        }
        self._aliases_by_entity: dict[str, dict[str, list[_AliasEntry]]] = {
            "unit": {},
            "ingredient": {},
            "utensil": {},
            "technique": {},
            "dish": {},
        }
        self._norm_terms: dict[str, list[str]] = {
            "unit": [],
            "ingredient": [],
            "utensil": [],
            "technique": [],
            "dish": [],
        }
        self._phon_terms: dict[str, list[str]] = {
            "unit": [],
            "ingredient": [],
            "utensil": [],
            "technique": [],
            "dish": [],
        }

        self._init_or_load_cache()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _compute_seeds_stat(self) -> tuple[tuple[int, int], ...]:
        stats: list[tuple[int, int]] = []
        for _, filename, _ in _SEED_FILES:
            fpath = self.seeds_dir / filename
            if not fpath.is_file():
                raise FileNotFoundError(f"Missing required seed file: {fpath}")
            st = fpath.stat()
            stats.append((st.st_mtime_ns, st.st_size))
        return tuple(stats)

    def _compute_seeds_sha256(self) -> str:
        hasher = hashlib.sha256()
        hasher.update(f"schema:{_CACHE_SCHEMA_VERSION}\n".encode())
        for _, filename, _ in _SEED_FILES:
            fpath = self.seeds_dir / filename
            if not fpath.is_file():
                raise FileNotFoundError(f"Missing required seed file: {fpath}")
            hasher.update(f"file:{filename}\n".encode())
            hasher.update(fpath.read_bytes())
            hasher.update(b"\n")
        return hasher.hexdigest()

    def _cache_is_fresh(self) -> bool:
        if self.db_path == ":memory:":
            return False
        try:
            cur = self._conn.execute(
                "SELECT value FROM catalog_meta WHERE key = 'seeds_sha256'"
            )
            row = cur.fetchone()
            if row is None or row["value"] != self.seeds_sha256:
                return False
            # Ensure FTS and alias tables are also present
            self._conn.execute("SELECT 1 FROM catalog_records LIMIT 1").fetchone()
            self._conn.execute("SELECT 1 FROM catalog_aliases LIMIT 1").fetchone()
            self._conn.execute("SELECT 1 FROM catalog_fts LIMIT 1").fetchone()
            return True
        except sqlite3.OperationalError:
            return False

    def _init_or_load_cache(self) -> None:
        with self._lock:
            if self._cache_is_fresh():
                self.cache_rebuilt = False
                self._hydrate_memory_from_sqlite()
            else:
                self._rebuild_sqlite_from_yaml()
                self.cache_rebuilt = True

    def _ensure_fresh_if_disk_changed(self) -> None:
        """Auto-rebuild if any seed YAML file changed on disk since initialization."""
        cur_stat = self._compute_seeds_stat()
        if cur_stat == self._seeds_stat:
            return
        current_sha = self._compute_seeds_sha256()
        with self._lock:
            self._seeds_stat = cur_stat
            if current_sha != self.seeds_sha256:
                self.seeds_sha256 = current_sha
                self._rebuild_sqlite_from_yaml()
                self.cache_rebuilt = True

    def _rebuild_term_vectors(self) -> None:
        for kind, aliases in self._aliases.items():
            self._norm_terms[kind] = [a.norm_term for a in aliases]
            self._phon_terms[kind] = [a.phon_term for a in aliases]
            by_ent: dict[str, list[_AliasEntry]] = {}
            for a in aliases:
                by_ent.setdefault(a.entity_id, []).append(a)
            self._aliases_by_entity[kind] = by_ent

    def _hydrate_memory_from_sqlite(self) -> None:
        for kind in self._records:
            self._records[kind].clear()
            self._aliases[kind].clear()

        for row in self._conn.execute(
            "SELECT kind, id, json_data FROM catalog_records ORDER BY rowid"
        ):
            self._records[row["kind"]][row["id"]] = json.loads(row["json_data"])

        for row in self._conn.execute(
            "SELECT kind, entity_id, lang, term, term_lower, norm_term, phon_term, is_canonical "
            "FROM catalog_aliases ORDER BY alias_id"
        ):
            self._aliases[row["kind"]].append(
                _AliasEntry(
                    entity_id=row["entity_id"],
                    lang=row["lang"],
                    term=row["term"],
                    term_lower=row["term_lower"],
                    norm_term=row["norm_term"],
                    phon_term=row["phon_term"],
                    is_canonical=bool(row["is_canonical"]),
                )
            )
        self._rebuild_term_vectors()

    @staticmethod
    def _entity_id_and_name(kind: str, rec: dict[str, Any]) -> tuple[str, str]:
        if kind == "unit":
            code = str(rec.get("code", ""))
            return code, code
        if kind == "ingredient":
            return str(rec.get("id", "")), str(rec.get("canonical_name", ""))
        return str(rec.get("id", "")), str(rec.get("name", ""))

    @classmethod
    def _extract_aliases_for_record(
        cls, kind: str, rec: dict[str, Any]
    ) -> list[_AliasEntry]:
        entity_id, display_name = cls._entity_id_and_name(kind, rec)
        entries: list[_AliasEntry] = []
        seen: set[tuple[str, str]] = set()

        def _add(term: str, lang: str, is_canonical: bool = False) -> None:
            t_clean = unicodedata.normalize("NFC", str(term).strip())
            if not t_clean:
                return
            t_lower = t_clean.lower()
            key = (lang, t_lower)
            if key in seen:
                return
            seen.add(key)
            entries.append(
                _AliasEntry(
                    entity_id=entity_id,
                    lang=lang,
                    term=t_clean,
                    term_lower=t_lower,
                    norm_term=normalize_indic_roman(t_clean),
                    phon_term=phonetic_key(t_clean),
                    is_canonical=is_canonical,
                )
            )

        _add(entity_id, "id", is_canonical=True)
        if entity_id and "_" in entity_id:
            _add(entity_id.replace("_", " "), "en", is_canonical=True)
        if display_name:
            _add(display_name, "en", is_canonical=True)
            # Also index primary parenthetical-stripped display name, e.g. 'Khoya (mawa)' -> 'Khoya'
            if "(" in display_name:
                base_name = display_name.split("(", 1)[0].strip()
                if len(base_name) >= 2:
                    _add(base_name, "en", is_canonical=True)
                for inner in re.findall(r"\(([^)]+)\)", display_name):
                    for part in re.split(r"[/,]", inner):
                        p = part.strip()
                        if len(p) >= 2 and len(p.split()) <= 4:
                            _add(p, "en", is_canonical=False)

        synonyms = rec.get("synonyms") or {}
        if isinstance(synonyms, dict):
            for raw_lang, terms in synonyms.items():
                norm_lang = _normalize_lang(str(raw_lang)) or "en"
                if isinstance(terms, list):
                    for term in terms:
                        if term is not None:
                            _add(str(term), norm_lang, is_canonical=False)

        return entries

    def _rebuild_sqlite_from_yaml(self) -> None:
        raw_tables: dict[str, list[dict[str, Any]]] = {}
        for kind, filename, top_key in _SEED_FILES:
            data = _load_yaml_file(self.seeds_dir / filename)
            rows = (data or {}).get(top_key) or []
            raw_tables[kind] = rows

        for kind in self._records:
            self._records[kind].clear()
            self._aliases[kind].clear()

        cur = self._conn.cursor()
        cur.executescript(
            """
            DROP TABLE IF EXISTS catalog_meta;
            DROP TABLE IF EXISTS catalog_records;
            DROP TABLE IF EXISTS catalog_aliases;
            DROP TABLE IF EXISTS catalog_fts;

            CREATE TABLE catalog_meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE catalog_records (
                kind      TEXT NOT NULL,
                id        TEXT NOT NULL,
                name      TEXT NOT NULL,
                json_data TEXT NOT NULL,
                PRIMARY KEY (kind, id)
            );

            CREATE TABLE catalog_aliases (
                alias_id     INTEGER PRIMARY KEY AUTOINCREMENT,
                kind         TEXT NOT NULL,
                entity_id    TEXT NOT NULL,
                lang         TEXT NOT NULL,
                term         TEXT NOT NULL,
                term_lower   TEXT NOT NULL,
                norm_term    TEXT NOT NULL,
                phon_term    TEXT NOT NULL,
                is_canonical INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX idx_aliases_kind_lower ON catalog_aliases (kind, term_lower);
            CREATE INDEX idx_aliases_kind_norm  ON catalog_aliases (kind, norm_term);
            CREATE INDEX idx_aliases_kind_phon  ON catalog_aliases (kind, phon_term);

            CREATE VIRTUAL TABLE catalog_fts USING fts5(
                kind UNINDEXED,
                entity_id UNINDEXED,
                lang UNINDEXED,
                term,
                norm_term,
                phon_term,
                tokenize='unicode61'
            );
            """
        )

        record_rows: list[tuple[str, str, str, str]] = []
        alias_rows: list[tuple[str, str, str, str, str, str, str, int]] = []
        fts_rows: list[tuple[str, str, str, str, str, str]] = []

        for kind, _, _ in _SEED_FILES:
            for rec in raw_tables[kind]:
                entity_id, display_name = self._entity_id_and_name(kind, rec)
                if not entity_id:
                    continue
                # Store first occurrence in lookup map (validate_seeds inspects raw YAML for duplicates)
                if entity_id not in self._records[kind]:
                    self._records[kind][entity_id] = rec
                    record_rows.append(
                        (
                            kind,
                            entity_id,
                            display_name,
                            json.dumps(rec, ensure_ascii=False),
                        )
                    )
                    aliases = self._extract_aliases_for_record(kind, rec)
                    self._aliases[kind].extend(aliases)
                    for al in aliases:
                        alias_rows.append(
                            (
                                kind,
                                al.entity_id,
                                al.lang,
                                al.term,
                                al.term_lower,
                                al.norm_term,
                                al.phon_term,
                                int(al.is_canonical),
                            )
                        )
                        fts_rows.append(
                            (
                                kind,
                                al.entity_id,
                                al.lang,
                                al.term_lower,
                                al.norm_term,
                                al.phon_term,
                            )
                        )

        with self._conn:
            self._conn.executemany(
                "INSERT INTO catalog_records (kind, id, name, json_data) VALUES (?, ?, ?, ?)",
                record_rows,
            )
            self._conn.executemany(
                "INSERT INTO catalog_aliases "
                "(kind, entity_id, lang, term, term_lower, norm_term, phon_term, is_canonical) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                alias_rows,
            )
            self._conn.executemany(
                "INSERT INTO catalog_fts (kind, entity_id, lang, term, norm_term, phon_term) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                fts_rows,
            )
            self._conn.executemany(
                "INSERT INTO catalog_meta (key, value) VALUES (?, ?)",
                [
                    ("seeds_sha256", self.seeds_sha256),
                    ("schema_version", _CACHE_SCHEMA_VERSION),
                ],
            )
        self._rebuild_term_vectors()

    @staticmethod
    def _score_alias(
        q_lower: str,
        q_slug: str,
        q_norm: str,
        q_phon: str,
        q_norm_tokens: set[str],
        q_phon_tokens: set[str],
        alias: _AliasEntry,
        target_lang: str | None,
    ) -> float:
        lang_boost = 3.0 if (target_lang and alias.lang == target_lang) else 0.0

        # 1. Exact ID / name / synonym match -> 100.0
        if alias.term_lower == q_lower or (
            alias.is_canonical and alias.entity_id == q_slug
        ):
            return 100.0

        # 2. Exact normalized or phonetic match -> 96.0 (+lang boost up to 99.0)
        if q_norm and alias.norm_term and alias.norm_term == q_norm:
            return min(99.5, 96.5 + lang_boost)
        if q_phon and alias.phon_term and alias.phon_term == q_phon:
            return min(99.0, 96.0 + lang_boost)

        t_norm = alias.norm_term or alias.term_lower
        t_phon = alias.phon_term or t_norm
        if not t_norm or not q_norm:
            return 0.0

        min_len = min(len(q_norm), len(t_norm))
        max_len = max(len(q_norm), len(t_norm))

        # Guard very short abbreviations ('g', 'l', 'ml', 'kg', 'in', 'oz') against partial-substring false hits
        if min_len <= 3:
            raw_r = max(
                fuzz.ratio(q_norm, t_norm),
                fuzz.ratio(q_phon, t_phon) if (q_phon and t_phon) else 0.0,
            )
            return min(95.0, raw_r + lang_boost) if raw_r >= 72.0 else raw_r

        # 3. Token-subset & prefix match
        t_norm_tokens = set(t_norm.split())
        t_phon_tokens = set(t_phon.split())
        best = 0.0

        if t_norm_tokens and q_norm_tokens:
            if q_norm_tokens <= t_norm_tokens or t_norm_tokens <= q_norm_tokens:
                smaller_chars = min(len(q_norm), len(t_norm))
                coverage = smaller_chars / max_len
                if smaller_chars >= 4 and coverage >= 0.35:
                    best = max(best, 84.0 + 10.0 * coverage)
            elif q_phon_tokens and (
                q_phon_tokens <= t_phon_tokens or t_phon_tokens <= q_phon_tokens
            ):
                smaller_chars = min(len(q_phon), len(t_phon))
                coverage = smaller_chars / max(len(q_phon), len(t_phon))
                if smaller_chars >= 4 and coverage >= 0.35:
                    best = max(best, 82.0 + 10.0 * coverage)

        if len(q_norm) >= 4 and (
            t_norm.startswith(q_norm) or (q_phon and t_phon.startswith(q_phon))
        ):
            coverage = len(q_norm) / max_len
            best = max(best, 82.0 + 12.0 * coverage)

        # 4. RapidFuzz WRatio blended with full-string ratio when length disparity is large
        w_norm = fuzz.WRatio(q_norm, t_norm)
        r_norm = fuzz.ratio(q_norm, t_norm)
        w_phon = fuzz.WRatio(q_phon, t_phon) if (q_phon and t_phon) else 0.0
        r_phon = fuzz.ratio(q_phon, t_phon) if (q_phon and t_phon) else 0.0

        if max_len > 1.8 * min_len:
            # Dampen pure partial_ratio inflation when strings differ sharply in length without token overlap
            has_token_overlap = bool(
                (q_norm_tokens & t_norm_tokens) or (q_phon_tokens & t_phon_tokens)
            )
            weight_w = 0.65 if has_token_overlap else 0.35
            fuzzy_norm = weight_w * w_norm + (1.0 - weight_w) * r_norm
            fuzzy_phon = (weight_w * w_phon + (1.0 - weight_w) * r_phon) * 0.98
        else:
            fuzzy_norm = 0.75 * w_norm + 0.25 * r_norm
            fuzzy_phon = (0.75 * w_phon + 0.25 * r_phon) * 0.99

        best = max(best, fuzzy_norm, fuzzy_phon)
        if best <= 0.0:
            return 0.0
        return min(95.5, best + lang_boost)

    def _fts_candidate_ids(self, kind: str, q_norm: str, q_phon: str) -> set[str]:
        tokens: list[str] = []
        for raw_tok in (q_norm + " " + q_phon).split():
            # Keep only word chars safe for FTS5 quoted prefix token
            clean = re.sub(r'["\'\*\^\(\)\:\-\+]', "", raw_tok).strip()
            if len(clean) >= 2 and clean not in tokens:
                tokens.append(clean)
        if not tokens:
            return set()

        fts_expr = " OR ".join(f'"{tok}"*' for tok in tokens[:8])
        out: set[str] = set()
        try:
            rows = self._conn.execute(
                "SELECT DISTINCT entity_id FROM catalog_fts "
                "WHERE catalog_fts MATCH ? AND kind = ? LIMIT 80",
                (fts_expr, kind),
            ).fetchall()
            for r in rows:
                out.add(r["entity_id"])
        except sqlite3.OperationalError:
            return set()
        return out

    def _lookup(
        self,
        kind: str,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 60.0,
    ) -> list[LookupHit]:
        if not query or not query.strip() or limit <= 0:
            return []

        self._ensure_fresh_if_disk_changed()

        q_raw = unicodedata.normalize("NFC", query.strip())
        q_lower = q_raw.lower()
        q_slug = re.sub(r"[^a-z0-9]+", "_", q_lower).strip("_")
        q_norm = normalize_indic_roman(q_raw)
        q_phon = phonetic_key(q_raw)
        q_norm_tokens = {t for t in q_norm.split() if len(t) >= 3}
        q_phon_tokens = {t for t in q_phon.split() if len(t) >= 3}
        target_lang = _normalize_lang(lang)

        best_by_id: dict[str, tuple[float, int, str]] = {}

        def _consider(alias: _AliasEntry) -> None:
            sc = self._score_alias(
                q_lower,
                q_slug,
                q_norm,
                q_phon,
                q_norm_tokens,
                q_phon_tokens,
                alias,
                target_lang,
            )
            if sc < min_score:
                return
            # Tie-breaker preference: target_lang match (2), canonical/en (1), other (0)
            pref = (
                2
                if (target_lang and alias.lang == target_lang)
                else (1 if alias.is_canonical else 0)
            )
            prev = best_by_id.get(alias.entity_id)
            if prev is None or (sc, pref) > (prev[0], prev[1]):
                best_by_id[alias.entity_id] = (
                    sc,
                    pref,
                    alias.term if alias.lang != "id" else alias.entity_id,
                )

        with self._lock:
            # Stage 1: indexed SQLite exact + normalized + phonetic + FTS5 candidate set
            candidate_ids: set[str] = set()
            exact_rows = self._conn.execute(
                "SELECT DISTINCT entity_id FROM catalog_aliases "
                "WHERE kind = ? AND (term_lower = ? OR entity_id = ? OR norm_term = ? OR phon_term = ?)",
                (kind, q_lower, q_slug, q_norm, q_phon),
            ).fetchall()
            for r in exact_rows:
                candidate_ids.add(r["entity_id"])

            candidate_ids |= self._fts_candidate_ids(kind, q_norm, q_phon)

            if candidate_ids:
                by_ent = self._aliases_by_entity[kind]
                for cid in candidate_ids:
                    for al in by_ent.get(cid, ()):
                        _consider(al)

            # Stage 2: C++ vectorized RapidFuzz candidate retrieval for fuzzy/typo queries
            top_score = max((sc for sc, _, _ in best_by_id.values()), default=0.0)
            if top_score < 96.0:
                aliases_list = self._aliases[kind]
                fuzzy_indices: set[int] = set()
                if q_norm:
                    for _, _, idx in process.extract(
                        q_norm,
                        self._norm_terms[kind],
                        scorer=fuzz.WRatio,
                        score_cutoff=max(45.0, min_score - 15.0),
                        limit=max(limit * 8, 35),
                    ):
                        fuzzy_indices.add(idx)
                if q_phon and q_phon != q_norm:
                    for _, _, idx in process.extract(
                        q_phon,
                        self._phon_terms[kind],
                        scorer=fuzz.WRatio,
                        score_cutoff=max(45.0, min_score - 15.0),
                        limit=max(limit * 8, 35),
                    ):
                        fuzzy_indices.add(idx)
                for idx in fuzzy_indices:
                    al = aliases_list[idx]
                    if al.entity_id not in candidate_ids:
                        _consider(al)

            ranked = sorted(
                best_by_id.items(),
                key=lambda kv: (-round(kv[1][0], 4), -kv[1][1], len(kv[0]), kv[0]),
            )[:limit]

            hits: list[LookupHit] = []
            for entity_id, (score, _, matched_term) in ranked:
                rec = self._records[kind][entity_id]
                _, display_name = self._entity_id_and_name(kind, rec)
                hits.append(
                    LookupHit(
                        id=entity_id,
                        name=display_name,
                        score=round(float(score), 2),
                        matched_term=matched_term,
                        record=dict(rec),
                    )
                )
            return hits

    # ── Public lookup API (Section 2 contract) ─────────────────────────────────

    def lookup_ingredient(
        self,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 60.0,
    ) -> list[LookupHit]:
        return self._lookup(
            "ingredient", query, lang=lang, limit=limit, min_score=min_score
        )

    def lookup_dish(
        self,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 60.0,
    ) -> list[LookupHit]:
        return self._lookup("dish", query, lang=lang, limit=limit, min_score=min_score)

    def lookup_unit(
        self,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 65.0,
    ) -> list[LookupHit]:
        return self._lookup("unit", query, lang=lang, limit=limit, min_score=min_score)

    def lookup_utensil(
        self,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 60.0,
    ) -> list[LookupHit]:
        return self._lookup(
            "utensil", query, lang=lang, limit=limit, min_score=min_score
        )

    def lookup_technique(
        self,
        query: str,
        *,
        lang: str | None = None,
        limit: int = 5,
        min_score: float = 60.0,
    ) -> list[LookupHit]:
        return self._lookup(
            "technique", query, lang=lang, limit=limit, min_score=min_score
        )

    # ── Direct getters & maps ──────────────────────────────────────────────────

    def get_ingredient(self, ing_id: str) -> dict[str, Any] | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["ingredient"].get(ing_id)
        return dict(rec) if rec is not None else None

    def get_dish(self, dish_id: str) -> dict[str, Any] | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["dish"].get(dish_id)
        return dict(rec) if rec is not None else None

    def get_unit(self, code: str) -> dict[str, Any] | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["unit"].get(code)
        return dict(rec) if rec is not None else None

    def get_utensil(self, utensil_id: str) -> dict[str, Any] | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["utensil"].get(utensil_id)
        return dict(rec) if rec is not None else None

    def get_technique(self, technique_id: str) -> dict[str, Any] | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["technique"].get(technique_id)
        return dict(rec) if rec is not None else None

    def get_density(self, ing_id: str, form: str | None = None) -> float | None:
        self._ensure_fresh_if_disk_changed()
        rec = self._records["ingredient"].get(ing_id)
        if rec is None:
            return None
        if form:
            form_map = rec.get("form_densities")
            if isinstance(form_map, dict) and form_map:
                f_key = re.sub(r"[^a-z0-9]+", "_", form.strip().lower()).strip("_")
                if f_key in form_map:
                    return float(form_map[f_key])
                # Handle common culinary suffix variants (e.g. 'powdered' -> 'powder', 'finely chopped' -> 'finely_chopped')
                alt_map = {
                    "powdered": "powder",
                    "ground": "powder",
                    "shredded": "grated",
                    "diced": "chopped",
                    "minced": "finely_chopped",
                    "melted": "liquid",
                    "boiled": "cooked",
                    "raw": "whole",
                }
                mapped = alt_map.get(f_key)
                if mapped and mapped in form_map:
                    return float(form_map[mapped])
        base = rec.get("density_g_per_ml")
        return float(base) if base is not None else None

    def all_units_map(self) -> dict[str, dict[str, Any]]:
        self._ensure_fresh_if_disk_changed()
        return {k: dict(v) for k, v in self._records["unit"].items()}

    def ingredient_meta_map(self) -> dict[str, dict[str, Any]]:
        self._ensure_fresh_if_disk_changed()
        return {k: dict(v) for k, v in self._records["ingredient"].items()}

    def export_keyterms(
        self, langs: list[str] | None = None, limit: int = 500
    ) -> list[str]:
        """Export deduplicated ASR keyterms prioritized across units, techniques, utensils, ingredients & dishes."""
        if limit <= 0:
            return []
        self._ensure_fresh_if_disk_changed()

        allowed_langs: set[str] | None = None
        if langs:
            allowed_langs = {
                nl for raw in langs if (nl := _normalize_lang(raw)) is not None
            }

        results: list[str] = []
        seen_lower: set[str] = set()

        def _push(term: str) -> bool:
            t = term.strip()
            if len(t) < 2 or len(t) > 48:
                return False
            tl = t.lower()
            if tl in seen_lower:
                return False
            seen_lower.add(tl)
            results.append(t)
            return len(results) >= limit

        # Round-robin across priority kinds so units, techniques, utensils, staples & hero dishes all appear
        priority_kinds = ("unit", "technique", "utensil", "ingredient", "dish")
        # Pass 1: primary synonym per requested language (or 'hi', 'en' first when langs is None)
        pref_langs = (
            list(allowed_langs)
            if allowed_langs is not None
            else ["hi", "en", "kn", "mr", "ta", "te"]
        )

        for plang in pref_langs:
            for kind in priority_kinds:
                for rec in self._records[kind].values():
                    syns = rec.get("synonyms") or {}
                    terms = syns.get(plang) or []
                    for term in terms[:2]:
                        if _push(str(term)):
                            return results
                    if plang == "en":
                        _, disp = self._entity_id_and_name(kind, rec)
                        base_disp = disp.split("(", 1)[0].strip()
                        if _push(base_disp):
                            return results

        # Pass 2: remaining synonyms matching allowed_langs
        for kind in priority_kinds:
            for al in self._aliases[kind]:
                if al.lang == "id":
                    continue
                if allowed_langs is not None and al.lang not in allowed_langs:
                    continue
                if _push(al.term):
                    return results

        return results

    def stats(self) -> dict[str, int]:
        self._ensure_fresh_if_disk_changed()
        dishes_with_ratios = sum(
            1
            for d in self._records["dish"].values()
            if isinstance(d.get("typical_ratios"), dict) and d["typical_ratios"]
        )
        total_aliases = sum(len(v) for v in self._aliases.values())
        return {
            "units": len(self._records["unit"]),
            "ingredients": len(self._records["ingredient"]),
            "utensils": len(self._records["utensil"]),
            "techniques": len(self._records["technique"]),
            "dishes": len(self._records["dish"]),
            "dishes_with_ratios": dishes_with_ratios,
            "aliases": total_aliases,
        }

    def validate_seeds(self) -> list[str]:
        """Validate all 5 YAML seed files against DB CHECK/FK invariants and physical bounds."""
        errors: list[str] = []
        raw: dict[str, list[dict[str, Any]]] = {}

        for kind, filename, top_key in _SEED_FILES:
            fpath = self.seeds_dir / filename
            if not fpath.is_file():
                errors.append(f"Missing seed file: {fpath}")
                continue
            try:
                loaded = _load_yaml_file(fpath)
            except yaml.YAMLError as exc:
                errors.append(f"{filename}: YAML parse error: {exc}")
                continue
            if not isinstance(loaded, dict) or not isinstance(
                loaded.get(top_key), list
            ):
                errors.append(f"{filename}: top-level '{top_key}' must be a list")
                continue
            raw[kind] = loaded[top_key]
            if not raw[kind]:
                errors.append(f"{filename}: '{top_key}' list is empty")

        if errors:
            return errors

        def _check_synonyms(label: str, syns: Any) -> None:
            if syns is None:
                return
            if not isinstance(syns, dict):
                errors.append(f"{label}: synonyms must be a mapping")
                return
            for lk, terms in syns.items():
                if not isinstance(lk, str) or not lk.strip():
                    errors.append(f"{label}: empty synonym language key")
                if not isinstance(terms, list) or not all(
                    isinstance(t, str) and t.strip() for t in terms
                ):
                    errors.append(
                        f"{label}: synonyms[{lk!r}] must be a list of non-empty strings"
                    )

        # 1. Units
        unit_codes: set[str] = set()
        for idx, u in enumerate(raw["unit"]):
            code = u.get("code")
            label = f"units[{idx}]({code!r})"
            if not isinstance(code, str) or not _SLUG_RE.match(code):
                errors.append(f"{label}: invalid code (must match ^[a-z0-9_]+$)")
                continue
            if code in unit_codes:
                errors.append(f"{label}: duplicate unit code {code!r}")
            unit_codes.add(code)

            ukind = u.get("kind")
            if ukind not in _VALID_UNIT_KINDS:
                errors.append(f"{label}: invalid kind {ukind!r}")
            if ukind == "volume":
                lo, nom, hi = u.get("ml_lo"), u.get("ml_nominal"), u.get("ml_hi")
                if not all(isinstance(x, (int, float)) for x in (lo, nom, hi)):
                    errors.append(
                        f"{label}: volume unit requires numeric ml_lo, ml_nominal, ml_hi"
                    )
                elif not (0 < lo <= nom <= hi):
                    errors.append(
                        f"{label}: volume bounds violated (0 < {lo} <= {nom} <= {hi})"
                    )
            if ukind == "mass":
                gnom = u.get("g_nominal")
                if not isinstance(gnom, (int, float)) or gnom <= 0:
                    errors.append(f"{label}: mass unit requires positive g_nominal")
            _check_synonyms(label, u.get("synonyms"))

        # 2. Ingredients
        ing_ids: set[str] = set()
        for idx, ing in enumerate(raw["ingredient"]):
            iid = ing.get("id")
            label = f"ingredients[{idx}]({iid!r})"
            if not isinstance(iid, str) or not _SLUG_RE.match(iid):
                errors.append(f"{label}: invalid id (must match ^[a-z0-9_]+$)")
                continue
            if iid in ing_ids:
                errors.append(f"{label}: duplicate ingredient id {iid!r}")
            ing_ids.add(iid)

            if not isinstance(ing.get("canonical_name"), str) or not ing["canonical_name"].strip():
                errors.append(f"{label}: missing canonical_name")
            if not isinstance(ing.get("category"), str) or not ing["category"].strip():
                errors.append(f"{label}: missing category")
            sens = ing.get("sensitivity")
            if sens not in _VALID_SENSITIVITIES:
                errors.append(f"{label}: invalid sensitivity {sens!r}")
            dunit = ing.get("default_unit")
            if dunit is not None and dunit not in unit_codes:
                errors.append(
                    f"{label}: default_unit {dunit!r} does not exist in units.yaml"
                )

            dens = ing.get("density_g_per_ml")
            if dens is not None and (
                not isinstance(dens, (int, float)) or not (0.05 <= dens <= 2.5)
            ):
                errors.append(
                    f"{label}: density_g_per_ml {dens!r} out of range [0.05, 2.5]"
                )
            f_dens = ing.get("form_densities")
            if f_dens is not None:
                if not isinstance(f_dens, dict):
                    errors.append(f"{label}: form_densities must be a dict")
                else:
                    for fk, fv in f_dens.items():
                        if not isinstance(fv, (int, float)) or not (0.05 <= fv <= 2.5):
                            errors.append(
                                f"{label}: form_densities[{fk!r}]={fv!r} out of range [0.05, 2.5]"
                            )
            for opt_num in ("typical_piece_g", "typical_grain_mm"):
                val = ing.get(opt_num)
                if val is not None and (
                    not isinstance(val, (int, float)) or val <= 0
                ):
                    errors.append(f"{label}: {opt_num} must be > 0, got {val!r}")
            _check_synonyms(label, ing.get("synonyms"))

        # 3. Utensils
        ut_ids: set[str] = set()
        for idx, ut in enumerate(raw["utensil"]):
            uid = ut.get("id")
            label = f"utensils[{idx}]({uid!r})"
            if not isinstance(uid, str) or not _SLUG_RE.match(uid):
                errors.append(f"{label}: invalid id (must match ^[a-z0-9_]+$)")
                continue
            if uid in ut_ids:
                errors.append(f"{label}: duplicate utensil id {uid!r}")
            ut_ids.add(uid)

            if not isinstance(ut.get("name"), str) or not ut["name"].strip():
                errors.append(f"{label}: missing name")
            shape = ut.get("shape")
            if shape not in _VALID_UTENSIL_SHAPES:
                errors.append(f"{label}: invalid shape {shape!r}")
            br = ut.get("base_ratio")
            if br is not None and (not isinstance(br, (int, float)) or not (0 < br <= 1.0)):
                errors.append(f"{label}: base_ratio {br!r} must be in (0, 1]")
            _check_synonyms(label, ut.get("synonyms"))

        # 4. Techniques
        tc_ids: set[str] = set()
        for idx, tc in enumerate(raw["technique"]):
            tid = tc.get("id")
            label = f"techniques[{idx}]({tid!r})"
            if not isinstance(tid, str) or not _SLUG_RE.match(tid):
                errors.append(f"{label}: invalid id (must match ^[a-z0-9_]+$)")
                continue
            if tid in tc_ids:
                errors.append(f"{label}: duplicate technique id {tid!r}")
            tc_ids.add(tid)

            if not isinstance(tc.get("name"), str) or not tc["name"].strip():
                errors.append(f"{label}: missing name")
            if not isinstance(tc.get("description"), str) or not tc["description"].strip():
                errors.append(f"{label}: missing description")
            for cue_key in ("visual_cues", "audio_cues"):
                cues = tc.get(cue_key)
                if cues is not None and (
                    not isinstance(cues, list)
                    or not all(isinstance(c, str) for c in cues)
                ):
                    errors.append(f"{label}: {cue_key} must be a list of strings")
            _check_synonyms(label, tc.get("synonyms"))

        # 5. Dishes
        dish_ids: set[str] = set()
        for idx, d in enumerate(raw["dish"]):
            did = d.get("id")
            label = f"dishes[{idx}]({did!r})"
            if not isinstance(did, str) or not _SLUG_RE.match(did):
                errors.append(f"{label}: invalid id (must match ^[a-z0-9_]+$)")
                continue
            if did in dish_ids:
                errors.append(f"{label}: duplicate dish id {did!r}")
            dish_ids.add(did)

            if not isinstance(d.get("name"), str) or not d["name"].strip():
                errors.append(f"{label}: missing name")
            tr = d.get("typical_ratios")
            if tr is not None:
                if not isinstance(tr, dict):
                    errors.append(f"{label}: typical_ratios must be a dict")
                elif tr:
                    basis = tr.get("basis")
                    if not isinstance(basis, str) or not basis.strip():
                        errors.append(
                            f"{label}: typical_ratios requires non-empty string 'basis'"
                        )
                    for rk, rv in tr.items():
                        if rk == "basis":
                            continue
                        if not rk.endswith(("_g", "_ml", "_count")):
                            errors.append(
                                f"{label}: typical_ratios key {rk!r} must end in _g, _ml, or _count"
                            )
                        else:
                            ing_ref = re.sub(r"_(g|ml|count)$", "", rk)
                            if ing_ref not in ing_ids:
                                errors.append(
                                    f"{label}: typical_ratios key {rk!r} references unknown ingredient {ing_ref!r}"
                                )
                        if (
                            not isinstance(rv, list)
                            or len(rv) != 2
                            or not isinstance(rv[0], (int, float))
                            or not isinstance(rv[1], (int, float))
                            or rv[0] < 0
                            or rv[0] > rv[1]
                            or rv[1] <= 0
                        ):
                            errors.append(
                                f"{label}: typical_ratios[{rk!r}]={rv!r} must be [lo, hi] with 0 <= lo <= hi and hi > 0"
                            )
            _check_synonyms(label, d.get("synonyms"))

        return errors
