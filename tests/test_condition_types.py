"""How checks and Conditions treat text, whole numbers, decimals and true / false."""
from api_chain_runner.models import ConditionConfig
from api_chain_runner.runner import ChainRunner
from tests.tables import check_table


def matches(actual, operator, expected):
    return ChainRunner.condition_matches(actual, ConditionConfig(step="s", key_path="k", expected_value=expected, operator=operator))


def _expect(actual, operator, expected, result):
    assert matches(actual, operator, expected) is result, f"{actual!r} {operator} {expected!r} gave {not result}"


def test_true_and_false_match_in_any_letter_case_and_not_each_other():
    check_table([
        (False, "equals", "false", True), (False, "equals", "False", True), (False, "equals", " FALSE ", True),
        (True, "equals", "true", True), (True, "equals", "True", True), (True, "equals", " TRUE ", True),
        (False, "not_equals", "false", False), (True, "not_equals", "true", False), (True, "not_equals", "false", True),
        (False, "equals", "true", False), (True, "equals", "false", False),
        ("true", "equals", "True", False),             # a JSON string stays an exact text match
        (0, "equals", "false", False), (1, "equals", "true", False), (None, "equals", "null", False),
    ], _expect)


def test_text_operators_work_on_numbers_and_booleans():
    """contains / starts_with / ends_with read a number as the text it prints as, and a list by its whole items."""
    check_table([
        (500, "contains", "5", True), (500, "contains", "9", False), (500, "not_contains", "5", False), (500, "not_contains", "9", True),
        (0.82, "contains", ".8", True), ("abc500", "contains", "500", True),
        ([5, 6], "contains", "5", True), ([5, 6], "contains", "7", False), ([1.0], "contains", "1", True),
        (["a", "b"], "contains", "a", True), (["ab"], "contains", "a", False),           # list items match whole, not by substring
        ([True], "contains", "true", True), (True, "contains", "TRU", True), (False, "contains", "alse", True),
        ({"a": 1}, "contains", "a", True), ({"a": 1}, "contains", "b", False),             # an object: the names of its keys
        (None, "contains", "x", False), (None, "not_contains", "x", True),
        (200, "starts_with", "2", True), (200, "starts_with", "0", False), (200, "ends_with", "00", True),
        (True, "starts_with", "TR", True), (False, "ends_with", "SE", True), ("200", "starts_with", "2", True),
        (None, "starts_with", "x", False), ([2], "starts_with", "2", False), ({"a": 1}, "ends_with", "a", False),
    ], _expect)


def test_equals_is_text_for_text_and_the_same_number_for_numbers():
    def check(actual, expected, result):
        assert matches(actual, "equals", expected) is result
        assert matches(actual, "not_equals", expected) is (not result)

    check_table([
        (200, "200", True), ("200", "200", True), (1.0, "1", True), (1, "1.0", True), (0.82, ".82", True), (0.82, "0.820", True),
        (3, "three", False), (3, "4", False),
        ("1.0", "1", False), ("007", "7", False), ("abc", "ABC", False),                  # text is compared as written
    ], check)


def test_comparisons_work_for_text_whole_numbers_and_decimals():
    """Numbers compare by value, text that is a number does too, other text letter by letter (so dates work)."""
    check_table([
        (10, "greater_than", "9", True), (10, "greater_than", "9.5", True), (10, "less_than", "9.5", False),
        (9.5, "less_than", "10", True), (9.5, "greater_than_or_equal", "9.5", True), (9.5, "less_than_or_equal", "9", False),
        ("10", "greater_than", "9", True), ("10", "less_than", "9", False), ("10", "greater_than", "9.5", True),
        ("9.5", "less_than_or_equal", "9.5", True), ("-3", "less_than", "0", True), (".5", "greater_than", "0.4", True),
        ("b", "greater_than", "a", True), ("apple", "less_than", "banana", True), ("a", "greater_than_or_equal", "a", True),
        ("2024-02-01", "greater_than", "2024-01-15", True), ("2024-01-01", "less_than", "2024-01-15", True),
        ("10", "greater_than", "abc", False), ("abc", "greater_than", "9", True),          # not both numbers: alphabetical
        (True, "greater_than_or_equal", "true", True), (False, "less_than", "true", True),
        (10, "greater_than", "abc", False), (None, "greater_than", "1", False), ([1], "less_than", "2", False),
        ({"a": 1}, "greater_than", "1", False), ("inf", "greater_than", "5", True),        # "inf" is text, not a number
    ], _expect)
