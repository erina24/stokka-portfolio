"""Versioned audience snapshots; no new public retrieval contract."""

from decimal import Decimal
import unittest

from pydantic import TypeAdapter, ValidationError

from schemas.meal_proposals import (CalculationSnapshot, CalculationSnapshotV2, MealAlternativeToSave,
                                    MealItemToSave, SnapshotAlternativeAudience)
from schemas.meal_suggestions import AgeGroupCounts


def counts(adult=1, elementary=0, preschool=0):
    return AgeGroupCounts(adult=adult, elementary=elementary, preschool=preschool)


def snapshot(**changes):
    return CalculationSnapshotV2(**(dict(schema_version=2, member_ids=('1',), age_group_counts=counts(),
                                         alternatives=(), additional_ingredients=(), shortages=(),
                                         cooking_water_ml=Decimal('0.3333333333333333333333333333')) | changes))


class SnapshotV2Tests(unittest.TestCase):
    def test_v1_and_v2_keep_exact_decimal_and_distinct_formats(self):
        v2 = snapshot()
        self.assertEqual(v2.schema_version, 2)
        self.assertEqual(v2.cooking_water_ml, Decimal('0.3333333333333333333333333333'))
        self.assertEqual(CalculationSnapshotV2.model_validate_json(v2.model_dump_json()), v2)
        raw = dict(schema_version=1, member_ids=('1',), additional_ingredients=(), shortages=(), cooking_water_ml=None)
        v1 = CalculationSnapshot(**raw)
        self.assertEqual(set(v1.model_dump()), set(raw))
        self.assertNotIn('nickname', v2.model_dump_json())
        self.assertNotIn('stock_version', v2.model_dump_json())

    def test_counts_require_three_strict_nonnegative_integers(self):
        for value in (-1, True, 1.5, '1', None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                counts(adult=value)
        with self.assertRaises(ValidationError):
            AgeGroupCounts(adult=1, elementary=0)
        with self.assertRaises(ValidationError):
            snapshot(age_group_counts=counts(adult=0))

    def test_unknown_version_missing_v2_fields_and_duplicates_fail_closed(self):
        for changes in (dict(schema_version=1), dict(schema_version=3), dict(schema_version=True),
                        dict(age_group_counts=None), dict(alternatives=None)):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                snapshot(**changes)
        alt = SnapshotAlternativeAudience(recipe_id='2', age_group_counts=counts(adult=0, preschool=1))
        with self.assertRaises(ValidationError):
            snapshot(alternatives=(alt, alt))
        adapter = TypeAdapter(CalculationSnapshot | CalculationSnapshotV2)
        self.assertEqual(adapter.validate_json(snapshot().model_dump_json()).schema_version, 2)
        with self.assertRaises(ValidationError):
            adapter.validate_json('{"schema_version":3}')

    def test_new_item_requires_exact_main_and_alternative_audience_correspondence(self):
        alt = MealAlternativeToSave(recipe_id='2', servings=Decimal('0.8'), display_reason='苦手な人はこちら',
                                    member_ids=('2',))
        alt_counts = SnapshotAlternativeAudience(recipe_id='2', age_group_counts=counts(adult=0, preschool=1))
        good = dict(recipe_id='1', servings=Decimal('1'), rank=1, alternatives=(alt,),
                    calculation_snapshot=snapshot(alternatives=(alt_counts,)))
        self.assertEqual(MealItemToSave(**good).calculation_snapshot.schema_version, 2)
        for changes in (dict(calculation_snapshot=snapshot()),
                        dict(calculation_snapshot=snapshot(age_group_counts=counts(adult=2), alternatives=(alt_counts,))),
                        dict(alternatives=(alt, alt))):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                MealItemToSave(**(good | changes))

    def test_read_session_close_failure_is_sanitized(self):
        from unittest import mock
        from core.auth import CurrentUser
        from core.errors import ApiException
        from services.meal_proposal_read import MealProposalReadService
        session = mock.MagicMock()
        session.__exit__.side_effect = RuntimeError('PRIVATE_SESSION_CLOSE')
        with mock.patch('services.meal_proposal_read._account') as account, \
             mock.patch('services.meal_proposal_read.MealProposalStore') as store:
            account.return_value.household_id = 1
            store.return_value.get_latest.return_value = None
            with self.assertRaises(ApiException) as caught:
                MealProposalReadService(session_factory=lambda:session).get_latest(
                    CurrentUser('synthetic-uid', None), kind='today', mode='normal')
        self.assertEqual((caught.exception.status_code, caught.exception.code), (500, 'INTERNAL_SERVER_ERROR'))
        self.assertNotIn('PRIVATE_SESSION_CLOSE', str(caught.exception))

    def test_detail_age_counts_are_required_nullable_response_keys(self):
        from schemas.recipe_detail import RecipeDetailResponse
        defs = RecipeDetailResponse.model_json_schema(mode='serialization')['$defs']
        for name in ('RecipeSuggestionContext', 'RecipeDetailSuggestedAlternative'):
            self.assertIn('age_group_counts', defs[name]['required'])
            self.assertIn({'type':'null'}, defs[name]['properties']['age_group_counts']['anyOf'])
