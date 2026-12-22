"""マイグレーション 0010(家族の表・DB設計 v0.6)のテスト。

family_members(家族1人ずつ)・member_dislikes(苦手な物)・meal_plan_alternative_members(代わりを食べる人)。
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

NEW_TABLES = {"family_members", "member_dislikes", "meal_plan_alternative_members"}


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class FamilyMembersMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # database.py は import したときに DATABASE_URL を読むので、先に入れかえる
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        cls.command = command
        cls.config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(cls.config, "base")
        command.upgrade(cls.config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from models import FoodTag, FoodTagGroup, Household

        self.session = Session(self.engine)
        self.household = Household()
        # food_tags の中身はひとみさんの seed で入る。テストでは自分で1つずつ作る
        self.group = FoodTagGroup(code="test_vegetables", name="野菜(テスト)")
        self.tag = FoodTag(code="test_celery", name="セロリ", kind="ingredient", group_code="test_vegetables")
        self.flavor = FoodTag(code="test_spicy", name="からい", kind="flavor")
        self.session.add_all([self.household, self.group])
        self.session.flush()
        self.session.add_all([self.tag, self.flavor])
        self.session.flush()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    # --- 手伝い ---

    def assert_rejected(self, obj):
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def member(self, **overrides):
        from models import FamilyMember

        values = {"household_id": self.household.id, "age_group": "adult"}
        values.update(overrides)
        return FamilyMember(**values)

    def dislike(self, member, **overrides):
        from models import MemberDislike

        values = {"family_member_id": member.id, "kind": "ingredient", "name": "セロリ"}
        values.update(overrides)
        return MemberDislike(**values)

    def saved_member(self, **overrides):
        m = self.member(**overrides)
        self.session.add(m)
        self.session.flush()
        return m

    # --- family_members ---

    def test_all_age_groups_can_be_used(self):
        # 0〜2歳(infant)もふくめて、4つの区分で作れる(11/15 決定)
        for code in ("adult", "elementary", "preschool", "infant"):
            self.session.add(self.member(age_group=code))
        self.session.flush()
        self.assertEqual(len(self.household.family_members), 4)

    def test_unknown_age_group_is_rejected(self):
        self.assert_rejected(self.member(age_group="senior"))

    def test_nickname_is_optional_but_not_blank(self):
        self.session.add(self.member(nickname=None))
        self.session.add(self.member(nickname="パパ"))
        self.session.flush()
        self.assert_rejected(self.member(nickname="  "))

    def test_nickname_max_10_chars(self):
        from sqlalchemy.exc import DataError

        savepoint = self.session.begin_nested()
        self.session.add(self.member(nickname="あ" * 11))
        with self.assertRaises(DataError):
            self.session.flush()
        savepoint.rollback()

    def test_portion_total_from_age_groups(self):
        # 何人分かは age_groups.portion の合計(大人2+小学生1+0〜2歳1 = 2.8)
        from sqlalchemy import func, select

        from models import AgeGroup, FamilyMember

        for code in ("adult", "adult", "elementary", "infant"):
            self.session.add(self.member(age_group=code))
        self.session.flush()
        total = self.session.scalar(
            select(func.sum(AgeGroup.portion))
            .join(FamilyMember, FamilyMember.age_group == AgeGroup.code)
            .where(FamilyMember.household_id == self.household.id)
        )
        self.assertEqual(total, Decimal("2.8"))

    def test_used_age_group_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        self.saved_member(age_group="infant")
        savepoint = self.session.begin_nested()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM age_groups WHERE code = 'infant'"))
        savepoint.rollback()

    def test_deleting_household_deletes_members_and_dislikes(self):
        from sqlalchemy import func, select

        from models import FamilyMember, MemberDislike

        m = self.saved_member()
        self.session.add(self.dislike(m))
        self.session.flush()
        self.session.delete(self.household)
        self.session.flush()
        self.assertEqual(self.session.scalar(select(func.count()).select_from(FamilyMember)), 0)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(MemberDislike)), 0)

    # --- member_dislikes ---

    def test_dislike_with_tag_and_free_text(self):
        m = self.saved_member()
        self.session.add_all([
            # 候補から選んだ(tag_code あり)
            self.dislike(m, tag_code="test_celery"),
            # グループの「+ ここに追加」から自由入力(tag_code なし・group_code あり)
            self.dislike(m, name="パクチー", group_code="test_vegetables"),
            # グループの外の自由入力(どちらも NULL)
            self.dislike(m, name="ゴーヤ"),
            # 味付け
            self.dislike(m, kind="flavor", name="からい", tag_code="test_spicy"),
        ])
        self.session.flush()
        self.session.refresh(m)
        self.assertEqual(len(m.dislikes), 4)

    def test_same_name_twice_is_rejected(self):
        m = self.saved_member()
        self.session.add(self.dislike(m))
        self.session.flush()
        self.assert_rejected(self.dislike(m))

    def test_same_name_in_other_kind_or_member_is_ok(self):
        m1 = self.saved_member()
        m2 = self.saved_member()
        self.session.add_all([
            self.dislike(m1, name="からい"),
            self.dislike(m1, kind="flavor", name="からい", tag_code="test_spicy"),
            self.dislike(m2, name="からい"),
        ])
        self.session.flush()

    def test_unknown_kind_is_rejected(self):
        # other(デザートなど)は苦手な物に入れない。アレルギーの種類もない
        m = self.saved_member()
        self.assert_rejected(self.dislike(m, kind="other"))
        self.assert_rejected(self.dislike(m, kind="allergy"))

    def test_blank_name_is_rejected(self):
        m = self.saved_member()
        self.assert_rejected(self.dislike(m, name=" "))

    def test_unknown_tag_or_group_is_rejected(self):
        m = self.saved_member()
        self.assert_rejected(self.dislike(m, tag_code="no_such_tag"))
        self.assert_rejected(self.dislike(m, name="なす", group_code="no_such_group"))

    def test_group_only_for_ingredient(self):
        m = self.saved_member()
        self.assert_rejected(self.dislike(m, kind="flavor", name="すっぱい", group_code="test_vegetables"))

    def test_flavor_needs_tag(self):
        # 味付けは候補から選ぶだけ。tag_code なしの味付けは入れられない(#99 と同じ)
        m = self.saved_member()
        self.assert_rejected(self.dislike(m, kind="flavor", name="すっぱい"))

    def test_tag_with_group_is_ok(self):
        # 候補から選んだ食材は、food_tags のグループも入る(#99 の整え方)
        m = self.saved_member()
        self.session.add(self.dislike(m, tag_code="test_celery", group_code="test_vegetables"))
        self.session.flush()

    def test_used_tag_cannot_be_deleted(self):
        from sqlalchemy.exc import IntegrityError

        m = self.saved_member()
        self.session.add(self.dislike(m, tag_code="test_celery"))
        self.session.flush()
        savepoint = self.session.begin_nested()
        self.session.delete(self.tag)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def test_deleting_member_deletes_dislikes(self):
        from sqlalchemy import func, select

        from models import MemberDislike

        m = self.saved_member()
        self.session.add(self.dislike(m))
        self.session.flush()
        self.session.delete(m)
        self.session.flush()
        self.assertEqual(self.session.scalar(select(func.count()).select_from(MemberDislike)), 0)

    # --- meal_plan_alternative_members ---

    def alternative(self):
        from models import MealPlan, MealPlanAlternative, MealPlanItem, Recipe

        recipe = Recipe(
            code="test_wakame_rice",
            name="わかめ飯",
            servings=2,
            cook_minutes=5,
            steps=["まぜる"],
            cooking_method="非加熱",
            uses_fire=False,
            uses_cooking_water=False,
            cooking_water_ml=0,
            has_staple=True,
            has_protein=False,
            has_vegetable=False,
        )
        plan = MealPlan(household_id=self.household.id, kind="today", status="success")
        self.session.add_all([recipe, plan])
        self.session.flush()
        item = MealPlanItem(meal_plan_id=plan.id, rank=1, recipe_id=recipe.id, servings=Decimal("2.0"))
        self.session.add(item)
        self.session.flush()
        alt = MealPlanAlternative(
            meal_plan_item_id=item.id, recipe_id=recipe.id, servings=Decimal("1.0"),
            display_reason="カレーが苦手な人はこちら",
        )
        self.session.add(alt)
        self.session.flush()
        return alt

    def test_alternative_members(self):
        from models import MealPlanAlternativeMember

        alt = self.alternative()
        m1, m2 = self.saved_member(), self.saved_member(age_group="elementary")
        self.session.add_all([
            MealPlanAlternativeMember(alternative_id=alt.id, family_member_id=m1.id),
            MealPlanAlternativeMember(alternative_id=alt.id, family_member_id=m2.id),
        ])
        self.session.flush()
        self.session.refresh(alt)
        self.assertEqual({x.family_member_id for x in alt.members}, {m1.id, m2.id})
        # 同じ人を2回入れない
        self.assert_rejected(MealPlanAlternativeMember(alternative_id=alt.id, family_member_id=m1.id))

    def test_deleting_member_removes_from_alternatives(self):
        from sqlalchemy import func, select

        from models import MealPlanAlternative, MealPlanAlternativeMember

        alt = self.alternative()
        m = self.saved_member()
        self.session.add(MealPlanAlternativeMember(alternative_id=alt.id, family_member_id=m.id))
        self.session.flush()
        self.session.delete(m)
        self.session.flush()
        self.assertEqual(self.session.scalar(select(func.count()).select_from(MealPlanAlternativeMember)), 0)
        # 代わりのレシピの行は残る
        self.assertIsNotNone(self.session.get(MealPlanAlternative, alt.id))

    # --- downgrade ---

    def test_downgrade_to_0009_and_upgrade_again(self):
        from sqlalchemy import inspect

        self.session.close()
        try:
            self.command.downgrade(self.config, "0009")
            names = set(inspect(self.engine).get_table_names())
            self.assertFalse(NEW_TABLES & names)
            # 0009 までの表は残る
            self.assertTrue({"meal_plan_alternatives", "food_tags", "age_groups", "households"} <= names)
        finally:
            self.command.upgrade(self.config, "head")
        self.assertTrue(NEW_TABLES <= set(inspect(self.engine).get_table_names()))
        self.setUp()


if __name__ == "__main__":
    unittest.main()
