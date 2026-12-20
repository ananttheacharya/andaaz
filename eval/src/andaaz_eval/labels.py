"""Ground-truth recipe labels (eval/labels/*.recipe.yaml); see eval/labels/_template.recipe.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from andaaz_common.config import REPO_ROOT

LABEL_DIR = REPO_ROOT / "eval" / "labels"
MANIFEST_DIR = REPO_ROOT / "eval" / "manifests"


@dataclass(frozen=True)
class LabelIngredient:
    catalog_ref: str | None
    name: str
    raw_quantity: str | None = None
    g: float | None = None
    ml: float | None = None
    count: float | None = None
    range_g: tuple[float, float] | None = None
    range_ml: tuple[float, float] | None = None
    range_count: tuple[float, float] | None = None
    to_taste: bool = False
    amount_stated: bool = True
    ambiguous_unit: bool = False
    essential: bool = True


@dataclass(frozen=True)
class RecipeLabel:
    slug: str
    dish_id: str | None
    modality: str
    gt_status: str
    ingredients: list[LabelIngredient] = field(default_factory=list)
    reference_transcript: str | None = None


def _range(value: Any) -> tuple[float, float] | None:
    if not value:
        return None
    lo, hi = value
    return float(lo), float(hi)


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


def parse_label(data: dict[str, Any], slug: str) -> RecipeLabel:
    ingredients = [
        LabelIngredient(
            catalog_ref=item.get("catalog_ref"),
            name=str(item.get("name") or item.get("catalog_ref") or ""),
            raw_quantity=item.get("raw_quantity"),
            g=_num(item.get("g")),
            ml=_num(item.get("ml")),
            count=_num(item.get("count")),
            range_g=_range(item.get("range_g")),
            range_ml=_range(item.get("range_ml")),
            range_count=_range(item.get("range_count")),
            to_taste=bool(item.get("to_taste", False)),
            amount_stated=bool(item.get("amount_stated", True)),
            ambiguous_unit=bool(item.get("ambiguous_unit", False)),
            essential=bool(item.get("essential", True)),
        )
        for item in data.get("ingredients") or []
    ]
    return RecipeLabel(
        slug=slug,
        dish_id=data.get("dish_id"),
        modality=str(data.get("modality") or "video"),
        gt_status=str(data.get("gt_status") or "needs_review"),
        ingredients=ingredients,
        reference_transcript=data.get("reference_transcript"),
    )


def load_label(path: Path) -> RecipeLabel:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return parse_label(data, path.name.removesuffix(".recipe.yaml"))


def load_manifest(name: str) -> dict[str, Any]:
    return yaml.safe_load((MANIFEST_DIR / name).read_text(encoding="utf-8")) or {}
