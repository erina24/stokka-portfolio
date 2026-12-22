"""家族の条件の入出力(#32):形のチェックと、苦手な物の整え方。DB は使わない"""

import unittest

from pydantic import ValidationError

from schemas.family import DislikeIn, FamilyPutRequest
from services.family_dislikes import FoodTagInfo, normalize_dislikes

TAGS = {
    "green_pepper": FoodTagInfo(name="ピーマン", kind="ingredient", group_code="vegetables_mushrooms"),
    "spicy": FoodTagInfo(name="からめ", kind="flavor", group_code=None),
    "curry": FoodTagInfo(name="カレー", kind="ingredient", group_code="snacks_other"),
}
GROUPS = {"vegetables_mushrooms", "fish_meat", "egg_dairy_soy", "fruit_nuts", "snacks_other"}


def member(**overrides) -> dict:
    return {"member_id": None, "nickname": "こども1", "age_group": "preschool", "dislikes": []} | overrides


def body(**overrides) -> dict:
    return {"cooking_time_minutes": 20, "members": [member()]} | overrides


class FamilyPutRequestTests(unittest.TestCase):
    def test_valid_body(self):
        request = FamilyPutRequest.model_validate(
            body(
                members=[
                    member(member_id="401", nickname="おとな1", age_group="adult"),
                    member(
                        dislikes=[
                            {"kind": "ingredient", "name": "セロリ", "tag_code": None, "group_code": "vegetables_mushrooms"},
                            {"kind": "ingredient", "name": "ピーマン", "tag_code": "green_pepper"},
                            {"kind": "flavor", "name": "からめ", "tag_code": "spicy"},
                        ]
                    ),
                ]
            )
        )
        self.assertEqual(len(request.members), 2)
        self.assertEqual(request.members[1].dislikes[0].group_code, "vegetables_mushrooms")

    def test_member_count_must_be_1_to_10(self):
        for members in ([], [member() for _ in range(11)]):
            with self.subTest(count=len(members)), self.assertRaises(ValidationError):
                FamilyPutRequest.model_validate(body(members=members))

    def test_invalid_bodies_are_rejected(self):
        cases = {
            "cooking_time": body(cooking_time_minutes=15),
            "age_group": body(members=[member(age_group="baby")]),
            "nickname": body(members=[member(nickname="あ" * 11)]),
            "member_id": body(members=[member(member_id="abc")]),
            "repeated member_id": body(members=[member(member_id="401"), member(member_id="401")]),
            "unknown key": body(members=[member(disliked_ingredients=[])]),
            "flavor without tag": body(members=[member(dislikes=[{"kind": "flavor", "name": "からめ"}])]),
            "flavor with group": body(
                members=[member(dislikes=[{"kind": "flavor", "name": "からめ", "tag_code": "spicy", "group_code": "fish_meat"}])]
            ),
            "blank name": body(members=[member(dislikes=[{"kind": "ingredient", "name": "  "}])]),
            "long name": body(members=[member(dislikes=[{"kind": "ingredient", "name": "あ" * 21}])]),
            "bad code": body(members=[member(dislikes=[{"kind": "ingredient", "name": "x", "tag_code": "Bad-Code"}])]),
        }
        for label, data in cases.items():
            with self.subTest(label), self.assertRaises(ValidationError):
                FamilyPutRequest.model_validate(data)

    def test_member_id_boundaries(self):
        # bigint の上限(2^63-1)までは通る・1つ大きいと 422(#99 ゆりさんの指摘)
        for value in ("1", "9223372036854775807"):
            with self.subTest(value=value):
                request = FamilyPutRequest.model_validate(body(members=[member(member_id=value)]))
                self.assertEqual(request.members[0].member_id, value)
        for value in ("0", "01", "-1", "9223372036854775808", "99999999999999999999", "401\n", " 401", "4 01", ""):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                FamilyPutRequest.model_validate(body(members=[member(member_id=value)]))

    def test_trailing_newline_cannot_slip_past_the_repeat_check(self):
        # 「401」と「401\n」は、文字としてはちがうが同じ人。改行つきは形のチェックで止める
        with self.assertRaises(ValidationError):
            FamilyPutRequest.model_validate(body(members=[member(member_id="401"), member(member_id="401\n")]))

    def test_codes_with_trailing_newline_are_rejected(self):
        for field in ("tag_code", "group_code"):
            dislike = {"kind": "ingredient", "name": "x", field: "fish_meat\n"}
            with self.subTest(field=field), self.assertRaises(ValidationError):
                FamilyPutRequest.model_validate(body(members=[member(dislikes=[dislike])]))

    def test_blank_nickname_becomes_none(self):
        request = FamilyPutRequest.model_validate(body(members=[member(nickname="  ")]))
        self.assertIsNone(request.members[0].nickname)


class NormalizeDislikesTests(unittest.TestCase):
    def dislikes(self, *items: dict) -> list[DislikeIn]:
        return [DislikeIn.model_validate(item) for item in items]

    def test_tagged_items_use_food_tag_name_and_group(self):
        result, errors = normalize_dislikes(
            self.dislikes({"kind": "ingredient", "name": "ぴーまん", "tag_code": "green_pepper", "group_code": "fish_meat"}),
            TAGS,
            GROUPS,
        )
        self.assertEqual(errors, [])
        self.assertEqual((result[0].name, result[0].group_code), ("ピーマン", "vegetables_mushrooms"))

    def test_free_input_keeps_name_and_group(self):
        result, errors = normalize_dislikes(
            self.dislikes(
                {"kind": "ingredient", "name": "セロリ", "group_code": "vegetables_mushrooms"},
                {"kind": "ingredient", "name": "辛いスナック菓子"},
            ),
            TAGS,
            GROUPS,
        )
        self.assertEqual(errors, [])
        self.assertEqual([(d.name, d.tag_code, d.group_code) for d in result],
                         [("セロリ", None, "vegetables_mushrooms"), ("辛いスナック菓子", None, None)])

    def test_unknown_or_mismatched_codes_are_errors(self):
        _, errors = normalize_dislikes(
            self.dislikes(
                {"kind": "ingredient", "name": "x", "tag_code": "no_such_tag"},
                {"kind": "ingredient", "name": "x", "tag_code": "spicy"},
                {"kind": "ingredient", "name": "x", "group_code": "no_such_group"},
            ),
            TAGS,
            GROUPS,
        )
        self.assertEqual([(e.index, e.field, e.reason) for e in errors],
                         [(0, "tag_code", "unknown"), (1, "tag_code", "kind_mismatch"), (2, "group_code", "unknown")])

    def test_duplicates_are_merged_and_tagged_item_wins(self):
        result, errors = normalize_dislikes(
            self.dislikes(
                {"kind": "ingredient", "name": "ピーマン"},
                {"kind": "ingredient", "name": "ピーマン", "tag_code": "green_pepper"},
                {"kind": "ingredient", "name": "ピーマン", "tag_code": "green_pepper"},
                {"kind": "flavor", "name": "からめ", "tag_code": "spicy"},
            ),
            TAGS,
            GROUPS,
        )
        self.assertEqual(errors, [])
        self.assertEqual([(d.kind, d.name, d.tag_code) for d in result],
                         [("ingredient", "ピーマン", "green_pepper"), ("flavor", "からめ", "spicy")])


if __name__ == "__main__":
    unittest.main()
