"""ResultLogger — logs every API call to CSV or Excel."""

from __future__ import annotations

import csv
import dataclasses
import threading
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from api_chain_runner.models import LogEntry

COLUMNS = [
    "timestamp",
    "step_name",
    "method",
    "url",
    "request_headers",
    "request_body",
    "status_code",
    "response_body",
    "duration_ms",
    "error",
]


# Leading columns added when a run uses test cases: which case a row belongs to and what it changed.
CASE_COLUMNS = ["case", "changes"]


class ResultLogger:
    """Logs every API call to a CSV or Excel file.

    Parameters
    ----------
    output_path:
        Destination file path (e.g. ``"results.csv"``).
    fmt:
        Output format — ``"csv"`` or ``"xlsx"``.
    """

    def __init__(self, output_path: str, fmt: str = "csv", *, with_case: bool = False) -> None:
        if fmt not in ("csv", "xlsx"):
            raise ValueError(f"Unsupported format '{fmt}'. Must be 'csv' or 'xlsx'.")
        self._output_path = Path(output_path)
        self._fmt = fmt
        self._entries: list[LogEntry] = []
        # Test cases: every row also records its case and what that case changed.
        self._with_case = with_case
        self._contexts: list[tuple[str, str]] = []
        self._ctx = threading.local()
        self._lock = threading.Lock()

    def set_context(self, case: str, changes: str = "") -> None:
        """Label the rows logged from the calling thread (used when cases run in parallel)."""
        self._ctx.case = case
        self._ctx.changes = changes

    def log(self, entry: LogEntry) -> None:
        """Append a log entry for a single API call."""
        context = (getattr(self._ctx, "case", ""), getattr(self._ctx, "changes", ""))
        with self._lock:
            self._entries.append(entry)
            self._contexts.append(context)

    def finalize(self) -> None:
        """Flush all accumulated entries to the output file."""
        if self._fmt == "csv":
            self._write_csv()
        else:
            self._write_xlsx()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _columns(self) -> list[str]:
        return (CASE_COLUMNS + COLUMNS) if self._with_case else COLUMNS

    def _rows(self):
        for entry, context in zip(self._entries, self._contexts):
            row = self._entry_to_row(entry)
            yield (list(context) + row) if self._with_case else row

    def _entry_to_row(self, entry: LogEntry) -> list[str]:
        """Convert a LogEntry to a list of string values matching COLUMNS order."""
        d = dataclasses.asdict(entry)
        return [str(d[col]) if d[col] is not None else "" for col in COLUMNS]

    def _write_csv(self) -> None:
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._output_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(self._columns())
            for row in self._rows():
                writer.writerow(row)

    def _write_xlsx(self) -> None:
        try:
            from openpyxl import Workbook
        except ImportError as exc:
            raise ImportError(
                "openpyxl is required for Excel output. Install it with: pip install openpyxl"
            ) from exc

        wb = Workbook()
        ws = wb.active
        ws.title = "API Results"
        ws.append(self._columns())
        for row in self._rows():
            ws.append(row)

        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(self._output_path))
