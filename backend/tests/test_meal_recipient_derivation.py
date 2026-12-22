"""ID-only AI choices -> explicit server assignments; no raw-output rewriting."""
from copy import deepcopy
from decimal import Decimal
import unittest

from core.meal_deadline import MealDeadline, MealWorkCancelled
from services.meal_alternatives import AlternativeAssignmentError, derive_alternative_recipients
from services.meal_proposal_integration import _requests
from tests.test_meal_alternatives import ledger, payload, recipe, result


class MealRecipientDerivationTests(unittest.TestCase):
    def derive(self, choices, family=None, found=None):
        family, found = family or payload(), found or result()
        original = deepcopy((choices, family, found))
        assigned = derive_alternative_recipients(choices, family, ledger(found), deadline=MealDeadline(10))
        self.assertEqual((choices, family, found), original)
        return assigned

    def choices(self, *ids):
        return [{'recipe_id': '1', 'reason': '登録料理', 'alternatives': [{'recipe_id': i} for i in ids]}]

    def test_only_affected_member_is_assigned_infant_and_other_member_excluded(self):
        assigned = self.derive(self.choices('2'))
        self.assertEqual(assigned[0]['alternatives'], [{'recipe_id': '2', 'member_refs': ['m2']}])
        requests = _requests(assigned, payload(), ledger(result()))
        self.assertEqual([dish.portion_factors for dish in requests[0].dishes], [(Decimal('1'),), (Decimal('0.8'),)])

    def test_repeated_id_groups_all_affected_members_once_without_mutating_raw(self):
        family = payload()
        family['members'].append(dict(family['members'][1], member_ref='m4', age_group='preschool'))
        assigned = self.derive(self.choices('2', '2'), family)
        self.assertEqual(assigned[0]['alternatives'], [{'recipe_id': '2', 'member_refs': ['m2', 'm4']}])
        requests = _requests(assigned, family, ledger(result()))
        self.assertEqual(len(requests[0].dishes), 2)
        self.assertEqual(requests[0].dishes[1].portion_factors, (Decimal('0.8'), Decimal('0.8')))

    def test_no_dislikes_and_infant_only_dislikes_need_no_alternative(self):
        family = payload()
        family['members'][1]['dislikes'] = []
        self.assertEqual(self.derive(self.choices(), family)[0]['alternatives'], [])
        with self.assertRaises(AlternativeAssignmentError) as caught:
            self.derive(self.choices('2'), family)
        self.assertEqual((caught.exception.code, caught.exception.check),
                         ('ALTERNATIVE_RECIPIENT_MISMATCH', 'recipient_excess'))

    def test_missing_relation_mismatch_and_disliked_alternative_are_rejected(self):
        for case, expected in [('missing', 'MISSING_INDIVIDUAL_ALTERNATIVE'),
                               ('mismatch', 'ALTERNATIVE_RELATION_TAG_MISMATCH'),
                               ('disliked', 'ALTERNATIVE_DISLIKE_VIOLATION')]:
            found = result()
            if case == 'mismatch':
                found.alternative_relations[0].dislike_tag_code = 'milk'
            if case == 'disliked':
                found.recipes[1] = recipe('2', tags=['curry'])
            with self.subTest(case=case), self.assertRaises(AlternativeAssignmentError) as caught:
                self.derive(self.choices() if case == 'missing' else self.choices('2'), found=found)
            self.assertEqual(caught.exception.code, expected)

    def test_every_persons_complete_dislike_set_must_be_resolved(self):
        family, found = payload(), result()
        family['members'].append(dict(family['members'][1], member_ref='m4', dislikes=[{'tag_code': 'curry'}, {'tag_code': 'milk'}]))
        found.recipes[1] = recipe('2', tags=['milk'])
        with self.assertRaises(AlternativeAssignmentError) as caught:
            self.derive(self.choices('2'), family, found)
        self.assertEqual(caught.exception.code, 'ALTERNATIVE_DISLIKE_VIOLATION')

    def test_different_alternative_ids_are_explicitly_unsupported_in_both_orders(self):
        for ids in [('2', '3'), ('3', '2')]:
            with self.subTest(ids=ids), self.assertRaises(AlternativeAssignmentError) as caught:
                self.derive(self.choices(*ids))
            self.assertEqual((caught.exception.code, caught.exception.check),
                             ('MULTIPLE_ALTERNATIVE_RECIPES_UNSUPPORTED', 'multiple_alternative_recipes'))

    def test_main_without_eaters_and_all_infants_remain_rejected(self):
        family = payload()
        family['members'][0]['dislikes'] = [{'tag_code': 'curry'}]
        with self.assertRaises(AlternativeAssignmentError) as caught:
            self.derive(self.choices('2'), family)
        self.assertEqual(caught.exception.code, 'MAIN_HAS_NO_RECIPIENTS')
        family['members'] = [family['members'][2]]
        with self.assertRaises(AlternativeAssignmentError) as caught:
            self.derive(self.choices(), family)
        self.assertEqual(caught.exception.code, 'NO_NORMAL_MEAL_RECIPIENTS')

    def test_equipment_water_and_time_checks_are_preserved(self):
        for mode, changes in [('no_fire', {'uses_fire': True}), ('no_fire', {'uses_microwave': True}),
                              ('no_cooking_water', {'uses_cooking_water': True}),
                              ('no_cooking_water', {'cooking_water_ml': 1}), ('normal', {'cook_minutes': 31})]:
            family, found = payload(), result()
            family['mode'] = mode
            found.recipes[1] = found.recipes[1].model_copy(update=changes)
            with self.subTest(mode=mode, changes=changes), self.assertRaises(AlternativeAssignmentError):
                self.derive(self.choices('2'), family, found)

    def test_free_text_policy_is_not_changed(self):
        family = payload()
        family['members'][1]['dislikes'] = [{'tag_code': None}]
        with self.assertRaises(AlternativeAssignmentError) as caught:
            self.derive(self.choices('2'), family)
        self.assertEqual(caught.exception.code, 'FREE_TEXT_DISLIKE_MATCHING_PENDING')

    def test_empty_and_three_day_slots_preserved(self):
        self.assertEqual(self.derive([]), [])
        choices = self.choices('2', '2')
        choices[0].update(day=3, meal='dinner')
        assigned = self.derive(choices, dict(payload(), kind='three_days'))
        self.assertEqual((assigned[0]['day'], assigned[0]['meal']), (3, 'dinner'))

    def test_cancelled_derivation_cannot_produce_assignments(self):
        deadline = MealDeadline(10)
        deadline.cancel()
        with self.assertRaises(MealWorkCancelled):
            derive_alternative_recipients(self.choices('2'), payload(), ledger(result()), deadline=deadline)

    def test_existing_adoption_guard_rejects_corrupt_derived_recipient_lists(self):
        from services.meal_proposal_integration import _InvalidProposal
        for refs, check in [(['m2', 'm2'], 'recipient_duplicate'), (['m1', 'm2'], 'recipient_excess'),
                            (['m3'], 'recipient_infant_assignment')]:
            derived = self.derive(self.choices('2'))
            derived[0]['alternatives'][0]['member_refs'] = refs
            with self.subTest(check=check), self.assertRaises(_InvalidProposal) as caught:
                _requests(derived, payload(), ledger(result()))
            self.assertEqual(caught.exception.check, check)

    def test_grouped_fractional_material_and_water_keep_local_decimal_precision(self):
        from datetime import date
        from decimal import getcontext
        from services.meal_stock_allocation import AvailableStock, calculate_today
        family, found = payload(), result()
        family['members'].append(dict(family['members'][1], member_ref='m4'))
        found.recipes[1] = type(found.recipes[1]).model_validate({**found.recipes[1].model_dump(),
            'servings': 3, 'cooking_water_ml': 1,
            'ingredients': [{'id': '200', 'name': '登録材料', 'from_stock': True,
                'category_major_code': 'staple', 'category_minor_code': 'rice', 'amount': Decimal('1'), 'unit_code': 'bag'}]})
        context = getcontext().copy()
        assigned = self.derive(self.choices('2', '2'), family, found)
        requests = _requests(assigned, family, ledger(found))
        calc = calculate_today(requests, [AvailableStock('1', 'rice', 'bag', Decimal('10'), date(2090, 1, 1))],
                               whole_package_units=frozenset({'bag'}))[0]
        expected = Decimal('0.5333333333333333333333333333')
        self.assertEqual(calc.dishes[1].target_portions, Decimal('1.6'))
        self.assertEqual(calc.dishes[1].ingredients[0].required_amount, expected)
        self.assertEqual(calc.cooking_water_ml, expected)
        # The existing ledger refuses inexact stock subtraction: do not invent
        # a physical package count from a recurring decimal allocation.
        self.assertEqual(calc.stock_usage_totals, ())
        self.assertIsNone(calc.dishes[1].ingredients[0].allocated_amount)
        self.assertEqual([issue.code for issue in calc.dishes[1].ingredients[0].issues],
                         ['ALLOCATION_PRECISION_UNKNOWN'])
        self.assertEqual((getcontext().prec, getcontext().rounding, getcontext().flags),
                         (context.prec, context.rounding, context.flags))
