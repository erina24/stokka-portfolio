"""Validate ID membership only; no DB, Tool execution or proposal JSON contract."""

from copy import deepcopy
import unittest

from services.recipe_id_validation import validate_recipe_ids


class RecipeIdValidationTests(unittest.TestCase):
    def test_proposed_and_alternative_ids_must_come_from_retrieved_ids(self):
        self.assertIsNone(validate_recipe_ids(["101", "102", "103"], ["101", "102"], ["103"]))

    def test_alternatives_can_be_omitted(self):
        self.assertIsNone(validate_recipe_ids(["101"], ["101"]))

    def test_not_all_retrieved_ids_need_to_be_selected(self):
        self.assertIsNone(validate_recipe_ids(["101", "102", "103"], ["102"], []))

    def test_unretrieved_proposed_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "proposed_ids.*102"):
            validate_recipe_ids(["101"], ["102"])

    def test_unretrieved_alternative_id_is_rejected_even_with_valid_main(self):
        with self.assertRaisesRegex(ValueError, "alternative_ids.*103"):
            validate_recipe_ids(["101", "102"], ["101"], ["103"])

    def test_known_and_unknown_ids_are_not_partially_accepted(self):
        for selected in (["101", "102"], ["102", "101"]):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                validate_recipe_ids(["101"], selected)

    def test_empty_inputs_only_pass_the_membership_check(self):
        # This does not establish that the Tool ran or that a meal plan is valid.
        self.assertIsNone(validate_recipe_ids([], [], []))

    def test_empty_selection_with_retrieved_candidates_is_representable(self):
        self.assertIsNone(validate_recipe_ids(["101"], [], []))

    def test_empty_retrieved_ids_reject_nonempty_proposals(self):
        with self.assertRaisesRegex(ValueError, "proposed_ids.*101"):
            validate_recipe_ids([], ["101"])

    def test_empty_retrieved_ids_reject_nonempty_alternatives(self):
        with self.assertRaisesRegex(ValueError, "alternative_ids.*102"):
            validate_recipe_ids([], [], ["102"])

    def test_duplicate_retrieved_ids_do_not_change_membership(self):
        self.assertIsNone(validate_recipe_ids(["101", "101", "102"], ["101"], ["102"]))

    def test_repeated_recipe_ids_are_not_a_meal_uniqueness_rule(self):
        # Reuse across meal slots/members must not be rejected by an ID-only check.
        self.assertIsNone(validate_recipe_ids(["101", "102"], ["101"] * 9, ["102", "102"]))

    def test_main_and_alternative_can_reference_the_same_retrieved_id_for_membership(self):
        # Whether this is a valid alternative relationship is a separate check.
        self.assertIsNone(validate_recipe_ids(["101"], ["101"], ["101"]))

    def test_duplicate_unknown_ids_are_still_rejected(self):
        with self.assertRaises(ValueError):
            validate_recipe_ids(["101"], ["102", "102"])
        with self.assertRaises(ValueError):
            validate_recipe_ids(["101"], ["101"], ["102", "102"])

    def test_large_database_ids_are_not_converted_to_numbers(self):
        ids = ["9007199254740993", "9223372036854775807"]
        self.assertIsNone(validate_recipe_ids(ids, ids[:1], ids[1:]))

    def test_neighboring_large_ids_do_not_compare_equal(self):
        with self.assertRaises(ValueError):
            validate_recipe_ids(["9007199254740992"], ["9007199254740993"])

    def test_id_strings_are_compared_without_normalization(self):
        with self.assertRaises(ValueError):
            validate_recipe_ids(["101"], ["0101"])

    def test_retrieved_ids_do_not_leak_between_requests(self):
        validate_recipe_ids(["101"], ["101"])
        with self.assertRaises(ValueError):
            validate_recipe_ids(["102"], ["101"])

    def test_accepts_sets_tuples_and_generators(self):
        self.assertIsNone(validate_recipe_ids(frozenset({"101", "102"}), ("101",), {"102"}))
        self.assertIsNone(validate_recipe_ids(
            (value for value in ["101", "102"]),
            (value for value in ["101"]),
            (value for value in ["102"]),
        ))

    def test_valid_inputs_are_not_modified(self):
        values = [["102", "101", "101"], ["101", "101"], ["102"]]
        original = deepcopy(values)
        validate_recipe_ids(*values)
        self.assertEqual(values, original)

    def test_invalid_inputs_are_not_corrected_or_modified(self):
        values = [["101"], ["999", "101"], ["101"]]
        original = deepcopy(values)
        with self.assertRaises(ValueError):
            validate_recipe_ids(*values)
        self.assertEqual(values, original)

    def test_invalid_collection_types_are_rejected_in_every_argument(self):
        for index, field in enumerate(("retrieved_ids", "proposed_ids", "alternative_ids")):
            for invalid in (None, 101, 1.0, True, "101", b"101", bytearray(b"101"), {"101": "recipe"}):
                values = [["101"], ["101"], []]
                values[index] = invalid
                with self.subTest(field=field, invalid=invalid), self.assertRaisesRegex(TypeError, field):
                    validate_recipe_ids(*values)

    def test_non_string_id_values_are_not_coerced(self):
        for index, field in enumerate(("retrieved_ids", "proposed_ids", "alternative_ids")):
            for invalid in (None, 101, 101.0, True, b"101", ["101"], {"id": "101"}):
                values = [["101"], ["101"], []]
                values[index] = [invalid]
                with self.subTest(field=field, invalid=invalid), self.assertRaisesRegex(TypeError, field):
                    validate_recipe_ids(*values)

    def test_invalid_id_strings_are_rejected_without_trimming_or_guessing(self):
        for index, field in enumerate(("retrieved_ids", "proposed_ids", "alternative_ids")):
            for invalid in ("", " ", " 101", "101 ", "101\n", "-1", "+1", "1.0", "1e2", "R001", "１２３", "١٠١"):
                values = [["101"], ["101"], []]
                values[index] = [invalid]
                with self.subTest(field=field, invalid=invalid), self.assertRaisesRegex(ValueError, field):
                    validate_recipe_ids(*values)

    def test_empty_selection_does_not_hide_invalid_retrieved_ids(self):
        with self.assertRaises(TypeError):
            validate_recipe_ids([101], [], [])
        with self.assertRaises(ValueError):
            validate_recipe_ids([""], [], [])

    def test_all_id_values_are_validated_including_later_entries(self):
        for index in range(3):
            values = [["101"], ["101"], []]
            values[index] = ["101", None]
            with self.subTest(index=index), self.assertRaises(TypeError):
                validate_recipe_ids(*values)


if __name__ == "__main__":
    unittest.main()
