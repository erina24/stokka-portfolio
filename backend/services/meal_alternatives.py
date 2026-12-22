"""Agreed tag/relation/member rules shared by search filtering and adoption.

No quantity, free-text/group matching, independent recipe combinations or cache
policy is introduced here. Only validated DB recipes and server family input.
"""

from decimal import Decimal

from schemas.recipe_search import RecipeSearchRecipe, RecipeSearchResult


def normal_meal_members(payload):
    return [m for m in payload['members'] if m['age_group'] != 'infant' and Decimal(m['portion']) > 0]


def matched_dislike_tags(member, recipe):
    return {d['tag_code'] for d in member['dislikes'] if d['tag_code'] is not None} & {t.code for t in recipe.tags}


def cooking_condition_failure(recipe, payload):
    if payload['mode'] == 'no_fire' and (recipe.uses_fire or recipe.uses_microwave):
        return 'EQUIPMENT_CONDITION_VIOLATION'
    if payload['mode'] == 'no_cooking_water' and (recipe.uses_cooking_water or recipe.cooking_water_ml):
        return 'COOKING_WATER_CONDITION_VIOLATION'
    minutes = payload['cooking_time_minutes']
    if minutes is not None and recipe.cook_minutes > minutes:
        return 'COOKING_TIME_VIOLATION'
    return None


def alternative_matches(member, main, alternative, relation_tag, payload):
    # A matching relation must resolve ALL of this member's disliked recipe tags.
    # NULL/unrelated relation tags do not license an arbitrary alternative.
    return (relation_tag in matched_dislike_tags(member, main)
            and not matched_dislike_tags(member, alternative)
            and cooking_condition_failure(alternative, payload) is None)


def filter_family_candidates(result: RecipeSearchResult, payload) -> RecipeSearchResult:
    members = normal_meal_members(payload)
    if not members or any(d['tag_code'] is None for m in members for d in m['dislikes']):
        # Keep the existing unresolved-policy/domain rejection path intact.
        # Do not silently treat free text as matched or as no available meals.
        return result
    recipes = {r.id: r for r in result.recipes}
    by_main = {}
    for relation in result.alternative_relations:
        by_main.setdefault(relation.recipe_id, []).append(relation)
    candidates = []
    for recipe_id in result.candidate_ids:
        main = recipes[recipe_id]
        if not main.can_be_main_meal or cooking_condition_failure(main, payload):
            continue
        affected = [m for m in members if matched_dislike_tags(m, main)]
        if len(affected) == len(members):
            continue  # A main with no eaters cannot become an all-alternative meal.
        if all(any(alternative_matches(m, main, recipes[r.alternative_recipe_id], r.dislike_tag_code, payload)
                   for r in by_main.get(recipe_id, ())) for m in affected):
            candidates.append(recipe_id)
    relations = [r for r in result.alternative_relations if r.recipe_id in candidates]
    retained = set(candidates) | {r.alternative_recipe_id for r in relations}
    # Make a new projection AFTER the raw master cache lookup. Never mutate or
    # cache family-dependent decisions or turn DB/validation failures into [].
    return RecipeSearchResult(candidate_ids=candidates, recipes=[r for r in result.recipes if r.id in retained],
                              alternative_relations=relations)


class AlternativeAssignmentError(ValueError):
    """Fixed diagnostic values only; never include IDs, family or model text."""

    def __init__(self, code, *, check):
        super().__init__(code)
        self.code, self.check = code, check


def derive_alternative_recipients(selections, payload, ledger, *, deadline):
    """Project validated ID-only choices into a NEW server-owned selection list.

    Called only after original/formatter equality, strict schema, acquired IDs and
    direct relations were checked, and the family was rechecked under DB locks.
    Repeated identical IDs mean one selected dish, never additional portions.
    Multiple distinct alternatives within one meal are explicitly unsupported;
    neither ID order nor output order chooses recipients. Saved legacy splits are
    untouched. Adoption must still run the existing recipient safety checks.
    """
    deadline.check()
    members = normal_meal_members(payload)
    if selections and not members:
        raise AlternativeAssignmentError('NO_NORMAL_MEAL_RECIPIENTS', check='no_positive_portion_recipients')
    if selections and any(d['tag_code'] is None for m in members for d in m['dislikes']):
        raise AlternativeAssignmentError('FREE_TEXT_DISLIKE_MATCHING_PENDING', check='free_text_dislike_pending')
    recipes = {rid: RecipeSearchRecipe.model_validate(data) for rid, data in ledger['recipe_data'].items()}
    derived = []
    for selected in selections:
        deadline.check()
        main = recipes[selected['recipe_id']]
        affected = [m for m in members if matched_dislike_tags(m, main)]
        if affected and len(affected) == len(members):
            raise AlternativeAssignmentError('MAIN_HAS_NO_RECIPIENTS', check='main_no_recipients')
        # All occurrences have already passed the boundary. This is the agreed
        # choice-set interpretation, not Stage2 deleting/repairing raw output.
        ids = set(a['recipe_id'] for a in selected['alternatives'])
        if ids and not affected:
            raise AlternativeAssignmentError('ALTERNATIVE_RECIPIENT_MISMATCH', check='recipient_excess')
        if len(ids) > 1:
            raise AlternativeAssignmentError('MULTIPLE_ALTERNATIVE_RECIPES_UNSUPPORTED',
                                             check='multiple_alternative_recipes')
        if affected and not ids:
            raise AlternativeAssignmentError('MISSING_INDIVIDUAL_ALTERNATIVE', check='recipient_missing')
        alternatives = []
        if ids:
            # Exactly one distinct value: no arbitrary tie-breaking.
            recipe_id = selected['alternatives'][0]['recipe_id']
            alternative = recipes[recipe_id]
            code = cooking_condition_failure(alternative, payload)
            if code is not None:
                raise AlternativeAssignmentError(code, check='alternative_cooking_condition')
            relation_tag = ledger['relation_tags'].get((main.id, recipe_id))
            for member in affected:
                deadline.check()
                if matched_dislike_tags(member, alternative):
                    raise AlternativeAssignmentError('ALTERNATIVE_DISLIKE_VIOLATION', check='alternative_still_disliked')
                if not alternative_matches(member, main, alternative, relation_tag, payload):
                    raise AlternativeAssignmentError('ALTERNATIVE_RELATION_TAG_MISMATCH',
                                                     check='alternative_relation_tag_mismatch')
            alternatives.append({'recipe_id': recipe_id, 'member_refs': [m['member_ref'] for m in affected]})
        derived.append({**selected, 'alternatives': alternatives})
    deadline.check()
    return derived
