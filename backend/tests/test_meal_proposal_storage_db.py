"""Real PostgreSQL persistence; only use a disposable TEST_DATABASE_URL.

Synthetic fixtures are cleaned up; the full existing migration suite rebuilds
the database. Never point this at a development/production database.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from sqlalchemy import create_engine, delete, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from models import (CookLog, FamilyMember, Household, MealPlan, MealPlanAlternative, MealPlanAlternativeMember,
                    MealPlanItem, MealPlanStockUse, MealPlanUnfilledSlot, Recipe, StockItem, Category, Unit)
from schemas.meal_proposals import MealAlternativeToSave, StockUseToSave
from services.meal_proposal_storage import MealProposalStore
from tests.test_meal_proposal_storage import SLOTS, item, proposal, three_days


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class MealProposalStorageDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config

        cls.engine = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"))
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.a, self.b = Household(), Household()
        suffix = uuid4().hex
        self.main, self.alt = [Recipe(
            code=f"persist_{suffix}_{n}", name="保存テスト料理", servings=2, cook_minutes=0,
            steps=["開封する"], cooking_method="非加熱", uses_fire=False, uses_cooking_water=False,
            cooking_water_ml=0, has_staple=True, has_protein=False, has_vegetable=False,
        ) for n in range(2)]
        self.db.add_all([self.a, self.b, self.main, self.alt])
        self.db.flush()
        self.member = FamilyMember(household_id=self.a.id, age_group="preschool")
        self.other_member = FamilyMember(household_id=self.b.id, age_group="adult")
        self.db.add_all([self.member, self.other_member])
        self.db.commit()
        self.store = MealProposalStore(self.db, self.a.id)
        self.addCleanup(self.cleanup_fixtures)

    def cleanup_fixtures(self):
        self.db.rollback()
        with Session(self.engine) as db:
            db.execute(delete(Household).where(Household.id.in_([self.a.id, self.b.id])))
            db.execute(delete(Recipe).where(Recipe.id.in_([self.main.id, self.alt.id])))
            db.commit()

    def data(self, **changes):
        alternative = MealAlternativeToSave(recipe_id=str(self.alt.id), servings=Decimal("0.8"),
                                            display_reason="苦手な人はこちら", member_ids=(str(self.member.id),))
        return proposal(**(dict(items=(item(recipe_id=str(self.main.id), alternatives=(alternative,),
                                            reason="  期限が近い\n在庫を使用  "),)) | changes))

    def counts(self):
        return tuple(self.db.scalar(select(func.count()).select_from(model)) for model in
                     (MealPlan, MealPlanItem, MealPlanAlternative, MealPlanAlternativeMember, MealPlanUnfilledSlot))

    def stock(self, household=None):
        row = StockItem(household_id=household or self.a.id, name='提案時の商品名', quantity_type='count', quantity=1,
                        category_id=self.db.scalar(select(Category.id).limit(1)),
                        unit_id=self.db.scalar(select(Unit.id).where(Unit.code == 'can')),
                        expires_on=date(2090, 1, 1), expiry_precision='day', expiry_type='best_before')
        self.db.add(row)
        self.db.commit()
        use = StockUseToSave(stock_id=str(row.id), stock_version=row.version, stock_name=row.name,
                             quantity=1, calculation_status='verified', expires_on=row.expires_on,
                             expiry_precision=row.expiry_precision, unit_id=str(row.unit_id))
        return row, use

    def test_stock_snapshot_keeps_metadata_after_edit_and_delete(self):
        row, use = self.stock()
        saved = self.store.replace_latest(self.data(items=(item(recipe_id=str(self.main.id), stock_uses=(use,)),)))
        self.db.commit()
        with Session(self.engine) as other, other.begin():
            other.execute(update(StockItem).where(StockItem.id == row.id).values(name='編集後', version=2))
        self.assertEqual(self.store.get_plan(saved.plan_id).items[0].stock_uses[0].stock_name, '提案時の商品名')
        self.db.rollback()
        with Session(self.engine) as other, other.begin():
            other.execute(delete(StockItem).where(StockItem.id == row.id))
        got = self.store.get_plan(saved.plan_id).items[0].stock_uses[0]
        self.assertIsNone(got.stock_id)
        self.assertEqual((got.stock_name, got.stock_version, got.quantity), ('提案時の商品名', 1, 1))

    def test_foreign_stale_and_excess_stock_snapshots_are_rejected(self):
        row, use = self.stock()
        foreign, foreign_use = self.stock(self.b.id)
        for bad in (foreign_use, use.model_copy(update={'stock_version': 2}),
                    use.model_copy(update={'stock_name': '偽の名前'}), use.model_copy(update={'quantity': 2})):
            with self.subTest(stock=bad.stock_id), self.assertRaises(ValueError):
                self.store.save(self.data(items=(item(recipe_id=str(self.main.id), stock_uses=(bad,)),)))
        self.assertEqual(self.db.get(StockItem, row.id).quantity, 1)
        self.assertEqual(self.db.get(StockItem, foreign.id).quantity, 1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(MealPlan).where(
            MealPlan.household_id == self.a.id)), 0)

    def test_today_stock_snapshots_are_independent_but_plan_snapshots_are_cumulative(self):
        _, use = self.stock()
        today = self.data(items=tuple(item(recipe_id=str(self.main.id), rank=rank, stock_uses=(use,))
                                      for rank in (1, 2, 3)))
        self.assertEqual(len(self.store.save(today).items), 3)
        plan = three_days(2)
        plan = plan.model_copy(update={'items': tuple(i.model_copy(update={
            'recipe_id': str(self.main.id), 'stock_uses': (use,),
        }) for i in plan.items)})
        with self.assertRaises(ValueError):
            self.store.save(plan)

    def test_corrupt_foreign_stock_reference_is_not_disclosed(self):
        _, use = self.stock()
        foreign, _ = self.stock(self.b.id)
        saved = self.store.save(self.data(items=(item(recipe_id=str(self.main.id), stock_uses=(use,)),)))
        self.db.execute(update(MealPlanStockUse).where(
            MealPlanStockUse.meal_plan_item_id == int(saved.items[0].suggestion_id),
        ).values(stock_item_id=foreign.id))
        self.db.commit()
        with self.assertRaises(ValueError):
            self.store.get_plan(saved.plan_id)
        with self.assertRaises(ValueError):
            self.store.get_suggestion(saved.items[0].suggestion_id)

    def test_replace_latest_preserves_cooked_history_and_other_scopes(self):
        cooked = self.store.save(self.data())
        self.db.add(CookLog(household_id=self.a.id, meal_plan_item_id=int(cooked.items[0].suggestion_id),
                            suggestion_id=int(cooked.items[0].suggestion_id), recipe_id=self.main.id,
                            servings=Decimal('4.4'), idempotency_key='test-cooked-history', request_hash='a' * 64))
        unused = self.store.save(self.data())
        other_mode = self.store.save(self.data(mode='no_fire'))
        other_house = MealProposalStore(self.db, self.b.id).save(proposal(items=(item(recipe_id=str(self.main.id)),)))
        self.db.commit()
        saved = self.store.replace_latest(self.data())
        self.db.commit()
        self.assertEqual(self.store.get_latest(kind='today', mode='normal').plan_id, saved.plan_id)
        self.assertIsNotNone(self.store.get_plan(cooked.plan_id))
        self.assertIsNone(self.store.get_plan(unused.plan_id))
        self.assertIsNotNone(self.store.get_plan(other_mode.plan_id))
        self.assertIsNotNone(MealProposalStore(self.db, self.b.id).get_plan(other_house.plan_id))

    def test_failed_replacement_keeps_previous_plan(self):
        old = self.store.save(self.data())
        self.db.commit()
        with mock.patch.object(self.store, 'save', side_effect=RuntimeError('synthetic save failure')):
            with self.assertRaises(RuntimeError):
                self.store.replace_latest(self.data())
        self.assertEqual(self.store.get_latest(kind='today', mode='normal').plan_id, old.plan_id)
        self.assertEqual(self.store.get_plan(old.plan_id), old)

    def test_replacement_lock_serializes_an_independent_session(self):
        self.store.replace_latest(self.data())
        with Session(self.engine) as second:
            second.execute(text("SET LOCAL lock_timeout = '100ms'"))
            with self.assertRaises(OperationalError):
                MealProposalStore(second, self.a.id).replace_latest(self.data())
            second.rollback()
        self.db.commit()
        with Session(self.engine) as second:
            newer = MealProposalStore(second, self.a.id).replace_latest(self.data())
            second.commit()
        self.db.expire_all()
        self.assertEqual(self.store.get_latest(kind='today', mode='normal').plan_id, newer.plan_id)

    def test_today_commit_read_in_new_session_and_stable_suggestion_ids(self):
        saved = self.store.save(self.data())
        self.db.commit()
        self.assertIsInstance(saved.plan_id, str)
        self.assertIsInstance(saved.items[0].suggestion_id, str)
        self.assertEqual(saved.items[0].servings, Decimal("4.4"))
        self.assertEqual(saved.items[0].alternatives[0].member_ids, (str(self.member.id),))
        self.assertEqual(saved.items[0].reason, "  期限が近い\n在庫を使用  ")
        with Session(self.engine) as db:
            store = MealProposalStore(db, self.a.id)
            got = store.get_plan(saved.plan_id)
            self.assertEqual(got, saved)
            self.assertEqual(store.get_suggestion(saved.items[0].suggestion_id), saved.items[0])
            self.assertEqual(store.get_suggestion(saved.items[0].suggestion_id, recipe_id=str(self.main.id)),
                             saved.items[0])
            self.assertIsNone(store.get_suggestion(saved.items[0].suggestion_id, recipe_id=str(self.alt.id)))

    def test_all_today_candidates_are_saved_sorted_by_rank_not_recipe_uniqueness(self):
        saved = self.store.save(self.data(items=tuple(item(recipe_id=str(self.main.id), rank=r) for r in (3, 1, 2))))
        self.db.commit()
        self.assertEqual([i.rank for i in saved.items], [1, 2, 3])
        self.assertEqual(len({i.suggestion_id for i in saved.items}), 3)
        self.assertEqual({i.recipe_id for i in saved.items}, {str(self.main.id)})

    def test_three_days_partial_keeps_order_counts_and_unfilled_reasons(self):
        data = three_days(7, mode="no_fire", message="7食まで組めました", cooking_water_ml=123)
        data = data.model_copy(update={"items": tuple(i.model_copy(update={"recipe_id": str(self.main.id)})
                                                      for i in reversed(data.items))})
        saved = self.store.save(data)
        self.db.commit()
        self.assertEqual((saved.kind, saved.mode, saved.status), ("three_days", "no_fire", "partial"))
        self.assertEqual((saved.requested_meals, saved.planned_meals, saved.cooking_water_ml), (9, 7, 123))
        self.assertEqual([(i.day, i.meal) for i in saved.items], list(SLOTS[:7]))
        self.assertEqual([(i.day, i.meal, i.reason_code) for i in saved.unfilled_slots],
                         [(d, m, "INSUFFICIENT_STOCK") for d, m in SLOTS[7:]])
        self.assertEqual(len({i.suggestion_id for i in saved.items}), 7)
        self.db.expire_all()
        self.assertEqual(self.store.get_plan(saved.plan_id), saved)

    def test_three_days_complete_and_normal_empty_results_remain_distinct(self):
        for count in (9, 0):
            data = three_days(count)
            data = data.model_copy(update={"items": tuple(i.model_copy(update={"recipe_id": str(self.main.id)})
                                                          for i in data.items)})
            saved = self.store.save(data)
            self.assertEqual(saved.planned_meals, count)
            self.assertEqual(len(saved.unfilled_slots), 9 - count)
        empty = self.store.save(proposal(status="not_found", items=(), message="条件に合う候補なし"))
        self.assertEqual(empty.items, ())
        self.assertIsNone(empty.planned_meals)
        self.db.commit()

    def test_cross_household_and_absent_ids_are_indistinguishable(self):
        saved = self.store.save(self.data())
        self.db.commit()
        with Session(self.engine) as db:
            other = MealProposalStore(db, self.b.id)
            self.assertIsNone(other.get_plan(saved.plan_id))
            self.assertIsNone(other.get_suggestion(saved.items[0].suggestion_id))
            self.assertIsNone(other.get_plan("9223372036854775807"))
            self.assertIsNone(other.get_suggestion("9223372036854775807"))
        self.assertIsNotNone(self.store.get_plan(saved.plan_id))

    def test_foreign_or_missing_member_cannot_be_attached_and_nothing_is_saved(self):
        before = self.counts()
        for member_id in (str(self.other_member.id), "9223372036854775807"):
            alternative = self.data().items[0].alternatives[0].model_copy(update={"member_ids": (member_id,)})
            with self.subTest(member_id=member_id), self.assertRaises(ValueError):
                self.store.save(self.data(items=(item(recipe_id=str(self.main.id), alternatives=(alternative,)),)))
            self.assertEqual(self.counts(), before)

    def test_member_household_cannot_change_between_ownership_check_and_commit(self):
        scalars = self.db.scalars
        checked = False

        def check_lock(statement, *args, **kwargs):
            nonlocal checked
            result = scalars(statement, *args, **kwargs)
            if "family_members" in str(statement) and not checked:
                checked = True
                with Session(self.engine) as other:
                    other.execute(text("SET LOCAL lock_timeout = '100ms'"))
                    with self.assertRaises(OperationalError) as caught:
                        other.execute(update(FamilyMember).where(FamilyMember.id == self.member.id)
                                      .values(household_id=self.b.id))
                    self.assertEqual(caught.exception.orig.sqlstate, "55P03")
                    other.rollback()
            return result

        with mock.patch.object(self.db, "scalars", side_effect=check_lock):
            saved = self.store.save(self.data())
        self.assertTrue(checked)
        self.db.commit()
        self.assertEqual(saved.items[0].alternatives[0].member_ids, (str(self.member.id),))

    def test_corrupt_cross_household_member_link_is_not_returned(self):
        saved = self.store.save(self.data())
        self.db.commit()
        alternative_id = self.db.scalar(select(MealPlanAlternative.id).join(MealPlanItem).where(
            MealPlanItem.meal_plan_id == int(saved.plan_id),
        ))
        # The existing FK cannot enforce ownership across three tables. Simulate
        # another writer violating it; neither lookup may disclose the foreign ID.
        self.db.add(MealPlanAlternativeMember(alternative_id=alternative_id,
                                              family_member_id=self.other_member.id))
        self.db.commit()
        with self.assertRaises(ValueError):
            self.store.get_plan(saved.plan_id)
        with self.assertRaises(ValueError):
            self.store.get_suggestion(saved.items[0].suggestion_id)

    def test_db_failure_after_parent_and_main_insert_rolls_back_all_children(self):
        data = self.data()
        missing = data.items[0].alternatives[0].model_copy(update={"recipe_id": "9223372036854775807"})
        before = self.counts()
        with self.assertRaises(IntegrityError):
            self.store.save(self.data(items=(item(recipe_id=str(self.main.id), alternatives=(missing,)),)))
        self.assertEqual(self.counts(), before)
        # Savepoint rollback leaves the caller's transaction usable.
        saved = self.store.save(data)
        self.db.commit()
        self.assertIsNotNone(self.store.get_plan(saved.plan_id))

    def test_caller_rollback_and_commit_control_the_entire_proposal(self):
        saved = self.store.save(self.data())
        self.db.rollback()
        self.assertIsNone(self.store.get_plan(saved.plan_id))
        self.assertIsNone(self.store.get_suggestion(saved.items[0].suggestion_id))
        self.assertIsNotNone(self.store.save(self.data()))
        self.db.rollback()

    def test_not_found_expiry_and_water_null_are_not_synthesized(self):
        saved = self.store.save(proposal(status="not_found", items=()))
        self.db.commit()
        got = self.store.get_plan(saved.plan_id)
        self.assertIsNone(got.expires_at)
        self.assertIsNone(got.cooking_water_ml)
        at = datetime(2027, 1, 2, tzinfo=timezone.utc)
        second = self.store.save(self.data(expires_at=at, cooking_water_ml=0))
        self.db.commit()
        self.assertEqual(self.store.get_plan(second.plan_id).expires_at, at)

    def test_new_save_does_not_delete_or_replace_previous_today_mode_or_kind(self):
        first = self.store.save(self.data())
        second = self.store.save(self.data(mode="no_cooking_water"))
        third = self.store.save(proposal(kind="three_days", status="not_found", items=(),
                                        unfilled_slots=three_days(0).unfilled_slots))
        fourth = self.store.save(self.data())
        self.db.commit()
        self.assertEqual(len({first.plan_id, second.plan_id, third.plan_id, fourth.plan_id}), 4)
        for saved in (first, second, third, fourth):
            self.assertIsNotNone(self.store.get_plan(saved.plan_id))

    def test_member_deletion_follows_existing_cascade_without_inventing_expiry(self):
        saved = self.store.save(self.data())
        self.db.commit()
        # Prime identity map, then delete in a separate committed transaction.
        self.store.get_plan(saved.plan_id)
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.id == self.member.id))
            db.commit()
        got = self.store.get_plan(saved.plan_id)
        self.assertEqual(got.items[0].alternatives[0].member_ids, ())
        self.assertEqual(got.items[0].alternatives[0].servings, Decimal("0.8"))
        self.assertEqual(got.items[0].suggestion_id, saved.items[0].suggestion_id)

    def test_household_delete_cascades_only_its_own_proposals(self):
        a = self.store.save(self.data())
        bstore = MealProposalStore(self.db, self.b.id)
        b = bstore.save(proposal(items=(item(recipe_id=str(self.main.id)),)))
        self.db.commit()
        self.db.execute(delete(Household).where(Household.id == self.a.id))
        self.db.commit()
        self.assertIsNone(self.store.get_plan(a.plan_id))
        self.assertIsNotNone(bstore.get_plan(b.plan_id))

    def test_recipe_restrict_and_no_stock_allocation_writes(self):
        saved = self.store.save(self.data())
        self.db.commit()
        before = self.db.scalar(select(func.count()).select_from(MealPlanStockUse))
        with self.db.begin_nested():
            with self.assertRaises(IntegrityError):
                with self.db.begin_nested():
                    self.db.execute(delete(Recipe).where(Recipe.id == self.main.id))
        self.assertEqual(self.db.scalar(select(func.count()).select_from(MealPlanStockUse)), before)
        self.assertIsNotNone(self.store.get_plan(saved.plan_id))

    def test_database_outage_is_not_hidden_as_not_found_or_empty_plan(self):
        error = OperationalError("synthetic", {}, Exception("synthetic"))
        with mock.patch.object(self.db, "scalar", side_effect=error):
            with self.assertRaises(OperationalError):
                self.store.get_plan("1")
            with self.assertRaises(OperationalError):
                self.store.get_suggestion("1")

    def test_invalid_lookup_ids_and_household_scope_do_not_reach_db(self):
        for bad in (None, True, "1", 0, -1, 9223372036854775808):
            with self.subTest(scope=bad), self.assertRaises((TypeError, ValueError)):
                MealProposalStore(self.db, bad)
        with mock.patch.object(self.db, "scalar") as scalar:
            for bad in (None, True, 1, "abc", "", "0", "9223372036854775808"):
                with self.subTest(id=bad), self.assertRaises(ValueError):
                    self.store.get_plan(bad)
            scalar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
