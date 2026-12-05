"""Layout helpers for pasted syllabi: Markdown markup and delimited tables.

Real syllabi arrive as Markdown, HTML copied into plain text, or spreadsheet
exports. This module reads the structure only; it never decides what a
deadline is (see :mod:`intake.documents`).

* :func:`plain` removes Markdown emphasis, heading marks, quotes and bullets.
* :func:`row` splits a pipe- or tab-delimited line into cells.
* :func:`header` recognises a table header that names a work column and a date
  column (``Assessment | Due date``, ``Unit,Date,Due,Topic``), and
  :func:`cells` reads the rows under it.
"""

import csv
import re
from typing import NamedTuple

EMPHASIS = re.compile(r"\*\*|__|~~")
# A heading mark, quote marker or bullet, each followed by whitespace.
LEAD = re.compile(r"^(?:\s*(?:#{1,6}|>|[-*•])(?=\s))+\s*")
SEPARATOR = re.compile(r"^[\s|:+\-]+$")
# A header cell that names the work: "Assessment", "Assignment", "Due".
WORK_HEADER = re.compile(
    r"(?:assessments?|assignments?|deliverables?|tasks?|homework"
    # Spanish: "Evaluación", "Tarea", "Actividad", "Entregable", "Trabajo".
    r"|evaluaci[oó]n(?:es)?|tareas?|actividad(?:es)?|entregables?|trabajos?"
    r"|asignaci[oó]n(?:es)?)",
    re.IGNORECASE,
)
DUE_HEADER = re.compile(r"due|entrega|vence", re.IGNORECASE)
# A header cell that holds the date: "Date", "Due date", "Deadline"; in Spanish
# "Fecha", "Fecha de entrega", "Fecha límite", "Vencimiento".
DATE_HEADER = re.compile(
    r"(?:dates?|due\s+dates?|deadlines?"
    r"|fechas?(?:\s+(?:de\s+entrega|l[ií]mite|de\s+vencimiento))?|vencimiento)",
    re.IGNORECASE,
)
MIN_PIPES = 2
MIN_CSV_COLUMNS = 3


class Table(NamedTuple):
    r"""Columns of a delimited table found from its header row.

    Attributes:
        delimiter: ``"|"``, ``"\\t"`` or ``","``.
        width: Number of cells in the header, which rows must match for commas.
        work: Index of the column naming each assignment.
        date: Index of the column holding its date.
    """

    delimiter: str
    width: int
    work: int
    date: int


def plain(line: str) -> str:
    """Return ``line`` without Markdown emphasis, heading marks or bullets."""
    return LEAD.sub("", EMPHASIS.sub("", line)).strip()


def row(line: str) -> list[str] | None:
    """Split a pipe- or tab-delimited row into trimmed cells.

    Returns:
        The cells, or ``None`` when ``line`` is not a row (fewer than two
        pipes and no tab) or is a Markdown separator such as ``|---|---|``.
    """
    if SEPARATOR.fullmatch(line) and "|" in line:
        return None
    if line.count("|") >= MIN_PIPES:
        return pipe_cells(line)
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")]
    return None


def pipe_cells(line: str) -> list[str]:
    """Split a pipe row, dropping at most one boundary pipe from each end.

    Empty cells stay: ``||Essay 1|Nov 3|`` has an empty first cell.
    """
    body = line.strip()
    body = body.removeprefix("|").removesuffix("|")
    return [cell.strip() for cell in body.split("|")]


def is_separator(line: str) -> bool:
    """Return whether ``line`` is a Markdown table separator row."""
    return bool(SEPARATOR.fullmatch(line)) and "|" in line


def cells(line: str, table: Table) -> list[str] | None:
    """Read a row of ``table``.

    Returns:
        The cells, or ``None`` when ``line`` does not belong to the table (a
        comma row must have exactly the header's number of cells, so prose with
        commas ends the table).
    """
    if table.delimiter == ",":
        parsed = next(csv.reader([line]), [])
        return [c.strip() for c in parsed] if len(parsed) == table.width else None
    if table.delimiter == "|" and not is_separator(line) and "|" in line:
        return pipe_cells(line)
    return row(line)


def header(line: str) -> Table | None:
    """Recognise a header row that names a work column and a date column.

    The work column is headed ``Assessment``, ``Assignment``, ``Deliverable``,
    ``Task`` or ``Homework``, or ``Due`` when no such column exists. The date
    column is headed ``Date``, ``Due date`` or ``Deadline``, or ``Due`` when
    another column names the work.

    Returns:
        The columns, or ``None`` when ``line`` is not such a header.
    """
    delimiter = "|" if "|" in line else "\t" if "\t" in line else ","
    if delimiter == ",":
        parsed = next(csv.reader([line]), [])
        names = [c.strip() for c in parsed]
        if len(names) < MIN_CSV_COLUMNS:
            return None
    elif delimiter == "|":
        names = pipe_cells(line)
    else:
        names = row(line) or []
    work = column(names, WORK_HEADER)
    date = column(names, DATE_HEADER)
    due = column(names, DUE_HEADER)
    if work is None and due is not None and due != date:
        work = due
    elif date is None and due is not None and due != work:
        date = due
    if work is None or date is None or work == date:
        return None
    return Table(delimiter, len(names), work, date)


def column(names: list[str], pattern: re.Pattern[str]) -> int | None:
    """Return the index of the first header cell that is exactly ``pattern``."""
    for index, name in enumerate(names):
        if pattern.fullmatch(plain(name).strip(" :")):
            return index
    return None
