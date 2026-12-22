"""Issue #20: request-local recipe ID membership checks (API design §§1-3, 7-2).

The caller supplies IDs from the actual search Tool result, not from AI claims.
This module does not establish Tool execution/success or query recipe existence.
It checks main and alternative ID membership without parsing experimental or
public proposal JSON, adding search conditions, or correcting the AI response.
"""

from collections.abc import Iterable, Mapping


def _validated_id_set(values: Iterable[str], field: str) -> frozenset[str]:
    if isinstance(values, (str, bytes, bytearray, Mapping)) or not isinstance(values, Iterable):
        raise TypeError(f"{field} must be an iterable of ID strings, not a scalar or mapping")
    ids = set()
    for recipe_id in values:
        if not isinstance(recipe_id, str):
            raise TypeError(f"{field} must contain only ID strings")
        if not recipe_id.isascii() or not recipe_id.isdecimal():
            raise ValueError(f"{field} must contain nonempty ASCII digit strings")
        ids.add(recipe_id)
    return frozenset(ids)


def validate_recipe_ids(
    retrieved_ids: Iterable[str],
    proposed_ids: Iterable[str],
    alternative_ids: Iterable[str] = (),
) -> None:
    """Raise TypeError/ValueError for invalid inputs or IDs absent from this result.

    IDs remain exact digit strings; no numeric coercion, trimming or substitution
    is performed. These are internal Python errors, not public HTTP/error codes.

    Repeated IDs do not change membership. This does not decide uniqueness of
    candidates, meal slots or member assignments, nor whether an alternative is
    appropriate for its main dish. Empty selections pass membership only; they
    do not establish a valid meal plan, not_found status or quota consumption.
    """
    retrieved = _validated_id_set(retrieved_ids, "retrieved_ids")
    proposed = _validated_id_set(proposed_ids, "proposed_ids")
    alternatives = _validated_id_set(alternative_ids, "alternative_ids")
    for field, ids in (("proposed_ids", proposed), ("alternative_ids", alternatives)):
        missing = ids - retrieved
        if missing:
            raise ValueError(f"{field} contains recipe IDs not retrieved by searchRecipes: {', '.join(sorted(missing))}")
