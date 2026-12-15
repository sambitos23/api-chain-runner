"""Helpers for tests that check one rule against many inputs.

A rule with 8 example inputs does not need to be 8 tests. These helpers keep every example and check all of them;
when something fails, the message names each example that went wrong, so nothing is hidden. The suite just reports
one test per rule instead of one per example.
"""
import functools
import inspect


def check_table(rows, check):
    """Run ``check(*row)`` for every row (a tuple, or a single value) and fail once, listing every row that failed."""
    failed = []
    for row in rows:
        args = row if isinstance(row, tuple) else (row,)
        try:
            check(*args)
        except Exception as exc:  # noqa: BLE001 - report the row, whatever went wrong
            failed.append(f"  {row!r}\n      -> {type(exc).__name__}: {exc}")
    assert not failed, f"{len(failed)} of {len(rows)} rows failed:\n" + "\n".join(failed)


def rows_as_one_test(argnames, argvalues, **_ignored):
    """Like ``pytest.mark.parametrize``, but all rows run inside one test (same arguments, same fixtures).

    The test body is unchanged. Fixtures such as ``tmp_path`` or a client are created once and shared by the rows,
    so use it for rules whose rows do not depend on a clean slate (rejecting bad input, round trips, and so on).
    """
    names = [n.strip() for n in argnames.split(",")] if isinstance(argnames, str) else list(argnames)
    rows = [getattr(r, "values", r) for r in argvalues]                    # accept pytest.param(...) rows

    def decorate(fn):
        signature = inspect.signature(fn)
        kept = [p for p in signature.parameters.values() if p.name not in names]

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            failed = []
            for row in rows:
                values = tuple(row) if len(names) > 1 else (row[0] if isinstance(row, (tuple, list)) and len(row) == 1 else row,)
                try:
                    fn(*args, **kwargs, **dict(zip(names, values)))
                except Exception as exc:  # noqa: BLE001 - report the row, whatever went wrong
                    failed.append(f"  {values!r}\n      -> {type(exc).__name__}: {exc}")
            assert not failed, f"{len(failed)} of {len(rows)} rows failed:\n" + "\n".join(failed)

        wrapper.__signature__ = signature.replace(parameters=kept)
        del wrapper.__wrapped__                                            # pytest must see the shorter signature
        return wrapper

    return decorate
