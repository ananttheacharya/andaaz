"""Pegasus 1.5 ``time_based_metadata`` segment definitions (W1).

Pegasus documents only ``string`` fields (plus an optional ``enum``), so every field is a string and
numbers are parsed downstream. Each definition becomes one ``kind`` of witness item.
"""

from __future__ import annotations

from typing import Any


def _field(name: str, description: str, *, enum: list[str] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"name": name, "type": "string", "description": description}
    if enum:
        spec["enum"] = enum
    return spec


SEGMENT_DEFINITIONS: list[dict[str, Any]] = [
    {
        "id": "ingredient_add",
        "description": "A cook adds an ingredient to a pan, pot, bowl or any container.",
        "fields": [
            _field("ingredient", "Ingredient added, in plain English (e.g. sugar, ghee, jeera)."),
            _field(
                "form",
                "Physical form: whole, chopped, grated, powder, paste or liquid.",
            ),
            _field("container", "Utensil used to measure or carry it (e.g. steel katori, tablespoon, hand)."),
            _field("amount_spoken", "The amount said aloud, verbatim, in the cook's own words. Empty if silent."),
            _field("amount_visual", "The amount judged by eye (e.g. 'half a katori', 'two pinches')."),
            _field("label_text", "Any text visible on a packet or jar being used. Empty if none."),
        ],
    },
    {
        "id": "technique",
        "description": "A cooking technique being performed (frying, boiling, kneading, tempering...).",
        "fields": [
            _field("name", "Technique name in English (e.g. saute, simmer, tadka, roll)."),
            _field("heat", "Flame or heat level.", enum=["off", "low", "medium", "high"]),
            _field("utensil", "Main utensil used (e.g. kadhai, tawa, patila)."),
            _field("intensity", "How vigorous: gentle, steady or vigorous."),
        ],
    },
    {
        "id": "state_change",
        "description": "A visible or audible change in the food that signals progress or doneness.",
        "fields": [
            _field("what", "What changed (e.g. onions, milk, batter)."),
            _field("cue", "The cue observed (e.g. 'ghee separates at the edges', 'turns golden')."),
        ],
    },
    {
        "id": "utterance_tip",
        "description": "The cook gives a tip, rule of thumb or warning while speaking.",
        "fields": [
            _field("quote", "What was said, verbatim, in the original language."),
            _field("meaning_en", "The meaning in plain English."),
        ],
    },
    {
        "id": "prep",
        "description": "Preparing an ingredient before cooking: cutting, grating, grinding, soaking, kneading.",
        "fields": [
            _field("ingredient", "Ingredient being prepared, in plain English."),
            _field("action", "Action performed: chop, grate, grind, soak, knead, crush or peel."),
            _field("size_hint", "Size of pieces or coarseness (e.g. fine, 1 cm cubes, coarse)."),
        ],
    },
]

SEGMENT_KINDS: tuple[str, ...] = tuple(d["id"] for d in SEGMENT_DEFINITIONS)
