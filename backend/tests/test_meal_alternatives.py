"""Family candidate selection and adoption must apply the same tag/relation rule."""

from copy import deepcopy
from decimal import Decimal
import unittest

from schemas.recipe_search import RecipeSearchAlternative, RecipeSearchRecipe, RecipeSearchResult
from services.meal_proposal_integration import _InvalidProposal, _requests


def recipe(recipe_id, *, tags=(), **changes):
    return RecipeSearchRecipe(id=recipe_id, code='test-' + recipe_id, name='テスト料理', servings=1,
        cook_minutes=10, steps=['テスト'], can_be_main_meal=True, cooking_method='非加熱',
        uses_fire=False, uses_microwave=False, uses_cooking_water=False, cooking_water_ml=0,
        has_staple=True, has_protein=False, has_vegetable=False, note=None, ingredients=[],
        tags=[{'code': code, 'name': code, 'kind': 'flavor', 'group_code': None} for code in tags], **changes)


def payload():
    dislike = {'tag_code': 'curry', 'kind': 'flavor', 'name': 'カレー', 'group_code': None}
    return {'kind': 'today', 'mode': 'normal', 'cooking_time_minutes': 30, 'members': [
        {'member_ref': 'm1', 'age_group': 'adult', 'portion': '1.0', 'dislikes': []},
        {'member_ref': 'm2', 'age_group': 'elementary', 'portion': '0.8', 'dislikes': [dislike]},
        {'member_ref': 'm3', 'age_group': 'infant', 'portion': '0.0', 'dislikes': [dislike]},
    ]}


def result():
    return RecipeSearchResult(candidate_ids=['1', '3'], recipes=[recipe('1', tags=['curry']), recipe('2'), recipe('3')],
        alternative_relations=[RecipeSearchAlternative(recipe_id='1', alternative_recipe_id='2', dislike_tag_code='curry')])


def ledger(found):
    return {'recipe_data': {r.id: r.model_dump() for r in found.recipes},
            'relation_tags': {(r.recipe_id, r.alternative_recipe_id): r.dislike_tag_code for r in found.alternative_relations}}


class MealAlternativeEligibilityTests(unittest.TestCase):
    def filter(self, found, family):
        from services.meal_alternatives import filter_family_candidates
        before = deepcopy((found, family))
        filtered = filter_family_candidates(found, family)
        self.assertEqual((found, family), before, 'Never mutate cached master data or family input')
        return filtered

    def test_valid_alternative_keeps_candidate_and_only_disliking_member_is_assigned(self):
        found = self.filter(result(), payload())
        self.assertEqual(found.candidate_ids, ['1', '3'])
        requests = _requests([{'recipe_id': '1', 'alternatives': [{'recipe_id': '2', 'member_refs': ['m2']}]}], payload(), ledger(found))
        self.assertEqual([dish.portion_factors for dish in requests[0].dishes], [(Decimal('1'),), (Decimal('0.8'),)])

    def test_unavailable_unmatched_null_or_disliked_alternative_excludes_main_not_other_candidates(self):
        for case in ('missing', 'mismatch', 'null', 'still_disliked'):
            found = result()
            if case == 'missing':
                found.alternative_relations = []
            elif case in ('mismatch', 'null'):
                found.alternative_relations[0].dislike_tag_code = 'milk' if case == 'mismatch' else None
            else:
                found.recipes[1] = recipe('2', tags=['curry'])
            for kind in ('today', 'three_days'):
                with self.subTest(case=case, kind=kind):
                    family = dict(payload(), kind=kind)
                    filtered = self.filter(found, family)
                    self.assertEqual(filtered.candidate_ids, ['3'])
                    self.assertEqual([r.id for r in filtered.recipes], ['3'])
                    self.assertEqual(filtered.alternative_relations, [])

    def test_alternative_must_avoid_all_of_that_members_disliked_tags(self):
        family = payload()
        family['members'][1]['dislikes'].append({'tag_code': 'milk'})
        found = result()
        found.recipes[1] = recipe('2', tags=['milk'])
        self.assertEqual(self.filter(found, family).candidate_ids, ['3'])

    def test_every_disliking_member_needs_a_valid_alternative_and_main_needs_an_eater(self):
        family = payload()
        family['members'][0]['dislikes'] = [{'tag_code': 'curry'}]
        self.assertEqual(self.filter(result(), family).candidate_ids, ['3'])
        # An unrelated member can eat the main, but each affected member still
        # needs an alternative avoiding their own complete dislike set.
        family['members'].append({'member_ref': 'm4', 'age_group': 'adult', 'portion': '1', 'dislikes': []})
        family['members'][0]['dislikes'].append({'tag_code': 'milk'})
        found = result()
        found.recipes[1] = recipe('2', tags=['milk'])
        self.assertEqual(self.filter(found, family).candidate_ids, ['3'])

    def test_alt_equipment_water_and_time_limits_are_not_relaxed(self):
        for mode, changes in (
            ('no_fire', {'uses_fire': True}), ('no_fire', {'uses_microwave': True}),
            ('no_cooking_water', {'uses_cooking_water': True}), ('no_cooking_water', {'cooking_water_ml': 1}),
            ('normal', {'cook_minutes': 31}),
        ):
            with self.subTest(mode=mode, changes=changes):
                found = result()
                found.recipes[1] = found.recipes[1].model_copy(update=changes)
                self.assertEqual(self.filter(found, dict(payload(), mode=mode)).candidate_ids, ['3'])
        found = result()
        found.recipes[1] = found.recipes[1].model_copy(update={'cook_minutes': 30})
        self.assertEqual(self.filter(found, payload()).candidate_ids, ['1', '3'])

    def test_no_family_eligible_candidates_is_successful_empty_search(self):
        found = result()
        found.candidate_ids = ['1']
        found.alternative_relations = []
        self.assertEqual(self.filter(found, payload()).model_dump(),
                         {'candidate_ids': [], 'recipes': [], 'alternative_relations': []})

    def test_empty_dislikes_do_not_require_an_alternative_and_infants_are_not_eaters(self):
        family = payload()
        family['members'][1]['dislikes'] = []
        found = result()
        found.alternative_relations = []
        self.assertEqual(self.filter(found, family).candidate_ids, ['1', '3'])

    def test_free_text_and_all_infant_policies_are_not_decided_by_candidate_filter(self):
        family = payload()
        family['members'][1]['dislikes'].append({'tag_code': None})
        found = result()
        found.alternative_relations = []
        self.assertEqual(self.filter(found, family), found)
        family['members'] = [family['members'][2]]
        self.assertEqual(self.filter(found, family), found)

    def test_adoption_rejects_unmatched_relation_even_if_recipe_pair_exists(self):
        found = result()
        found.alternative_relations[0].dislike_tag_code = 'milk'
        with self.assertRaises(_InvalidProposal) as caught:
            _requests([{'recipe_id': '1', 'alternatives': [{'recipe_id': '2', 'member_refs': ['m2']}]}], payload(), ledger(found))
        self.assertEqual(caught.exception.code, 'ALTERNATIVE_RELATION_TAG_MISMATCH')

    def test_adoption_still_rejects_missing_extra_infant_disliked_and_no_main_recipients(self):
        cases = [([], payload(), result(), 'MISSING_INDIVIDUAL_ALTERNATIVE'),
                 ([{'recipe_id': '2', 'member_refs': ['m1', 'm2']}], payload(), result(), 'ALTERNATIVE_RECIPIENT_MISMATCH'),
                 ([{'recipe_id': '2', 'member_refs': ['m3']}], payload(), result(), 'ALTERNATIVE_RECIPIENT_MISMATCH')]
        found = result()
        found.recipes[1] = recipe('2', tags=['curry'])
        cases.append(([{'recipe_id': '2', 'member_refs': ['m2']}], payload(), found, 'ALTERNATIVE_DISLIKE_VIOLATION'))
        family = payload()
        family['members'][0]['dislikes'] = [{'tag_code': 'curry'}]
        cases.append(([{'recipe_id': '2', 'member_refs': ['m1', 'm2']}], family, result(), 'MAIN_HAS_NO_RECIPIENTS'))
        for alternatives, family, found, code in cases:
            with self.subTest(code=code), self.assertRaises(_InvalidProposal) as caught:
                _requests([{'recipe_id': '1', 'alternatives': alternatives}], family, ledger(found))
            self.assertEqual(caught.exception.code, code)
