"""The rows_as_one_test helper passes each row the way pytest.mark.parametrize would."""
import pytest

from tests.tables import rows_as_one_test

seen = []


@rows_as_one_test("value", [{"a": 1}, [{"b": 2}], pytest.param("p"), (1, 2)])
def test_single_name_rows_are_passed_whole(value):
    seen.append(value)


def test_rows_arrived_unchanged():
    # A dict is not unwrapped through its .values method, and a one-item list stays a list.
    assert seen == [{"a": 1}, [{"b": 2}], "p", (1, 2)]


@rows_as_one_test("a, b", [(1, 2), pytest.param(3, 4)])
def test_several_names_take_tuples(a, b):
    assert b == a + 1


def test_a_failing_row_is_reported():
    @rows_as_one_test("n", [1, 2, 3])
    def check(n):
        assert n != 2

    with pytest.raises(AssertionError, match=r"1 of 3 rows failed:\n  \(2,\)"):
        check()
