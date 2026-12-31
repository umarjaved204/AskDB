"""Read the user's CSV files: limits, safe table and column names, and column types. Stores nothing."""
import csv
import io
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import PurePath

from askdb.config import (
    MAX_IMPORT_BYTES, MAX_IMPORT_COLUMNS, MAX_IMPORT_FIELD_LENGTH, MAX_IMPORT_FILES, MAX_IMPORT_NAME_LENGTH,
    MAX_IMPORT_ROWS,
)

# Names that would fail without quotes, and the model does not always write quotes.
RESERVED = set("""
    all analyse analyze and any array as asc asymmetric authorization binary both case cast check collate collation
    column concurrently constraint create cross current_catalog current_date current_role current_schema current_time
    current_timestamp current_user default deferrable desc distinct do else end except false fetch for foreign freeze
    from full grant group having ilike in initially inner intersect into is isnull join lateral leading left like limit
    localtime localtimestamp natural not notnull null offset on only or order outer overlaps placing primary references
    returning right select session_user similar some symmetric system_user table tablesample then to trailing true union
    unique user using variadic verbose when where window with
    cmax cmin ctid tableoid xmax xmin
    alter between cube describe drop glob insert interval lock partitioned_by qualify regexp revoke rlike rollback
    rollup uncache values xor
""".split())  # keywords of PostgreSQL, its system columns, and words that only sqlglot cannot read as a name

WHOLE = re.compile(r"-?(0|[1-9][0-9]{0,17})")  # 18 digits always fit in a bigint
DECIMAL = re.compile(r"-?(0|[1-9][0-9]{0,17})(\.[0-9]{1,18})?")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class CSVError(ValueError):
    """The files cannot be imported. The message is for the user, and can contain a file name."""


@dataclass
class Column:
    name: str
    header: str  # as in the file: untrusted text
    type: str  # of PostgreSQL


@dataclass
class Table:
    name: str
    filename: str  # untrusted text
    columns: list[Column]
    rows: list[list[str | None]]  # the text of the file, which PostgreSQL converts; None when empty


def _is_date(value: str) -> bool:
    if not DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


# The first type that fits every value wins. Anything else is text, so that nothing in the file changes.
TYPES: dict[str, Callable[[str], object]] = {
    "bigint": WHOLE.fullmatch,
    "numeric": DECIMAL.fullmatch,
    "date": _is_date,
    "boolean": lambda value: value.lower() in ("true", "false"),
}


def _find_type(values: list[str | None]) -> str:
    filled = [value for value in values if value is not None]
    if not filled:
        return "text"
    return next((name for name, fits in TYPES.items() if all(map(fits, filled))), "text")


def _clean_names(texts: list[str], kind: str) -> list[str]:
    """Names of only a-z, 0-9 and underscores, all different, that work in SQL without quotes."""
    names: list[str] = []
    for number, text in enumerate(texts, 1):
        # Letters lose their accents. Letters of other alphabets are dropped.
        letters = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
        base = re.sub(r"[^a-z0-9]+", "_", letters).strip("_")
        if not base:
            base = f"{kind}_{number}"
        elif base in RESERVED or base[0].isdigit() or base.startswith("pg_"):
            base = f"{kind}_{base}"
        name = base = base[:MAX_IMPORT_NAME_LENGTH]
        copy = 1
        while name in names:
            copy += 1
            ending = f"_{copy}"
            name = base[:MAX_IMPORT_NAME_LENGTH - len(ending)] + ending
        names.append(name)
    return names


def _read_lines(filename: str, content: bytes) -> tuple[list[str], list[list[str | None]]]:
    """The headers and the rows of one file."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:  # also UTF-16 without a mark; PostgreSQL cannot store it
        raise CSVError(f"{filename} is not UTF-8 text. Save it as \"CSV UTF-8\" and try again.")

    headers: list[str] = []
    rows: list[list[str | None]] = []
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for values in reader:
            if not values:  # a blank line
                continue
            if len(values) > MAX_IMPORT_COLUMNS:
                raise CSVError(f"{filename} has more than {MAX_IMPORT_COLUMNS} columns.")
            if any(len(value) > MAX_IMPORT_FIELD_LENGTH for value in values):
                raise CSVError(f"{filename}: line {reader.line_num} has a value with more than "
                               f"{MAX_IMPORT_FIELD_LENGTH:,} characters.")
            if not headers:
                headers = values
                if len(headers) == 1 and re.search(r"[;\t]", headers[0]):
                    raise CSVError(f"{filename} does not use commas between the values.")
                continue
            if len(values) != len(headers):
                raise CSVError(f"{filename}: line {reader.line_num} has {len(values)} value{'s'[:len(values) != 1]}, "
                               f"but the first line has {len(headers)}.")
            if len(rows) == MAX_IMPORT_ROWS:
                raise CSVError(f"{filename} has more than {MAX_IMPORT_ROWS:,} rows.")
            rows.append([value or None for value in values])
    except csv.Error:
        raise CSVError(f"{filename}: line {reader.line_num} cannot be read. Check the quotes around the values.")
    if not headers:
        raise CSVError(f"{filename} is empty.")
    if not rows:
        raise CSVError(f"{filename} has no rows below the column names.")
    return headers, rows


def read_files(files: list[tuple[str, bytes]]) -> list[Table]:
    """Read (file name, content) pairs into one table each. Raises CSVError when any file is refused."""
    if len(files) > MAX_IMPORT_FILES:
        raise CSVError(f"You can import at most {MAX_IMPORT_FILES} files at a time.")
    if sum(len(content) for _, content in files) > MAX_IMPORT_BYTES:
        raise CSVError(f"The files are too large: at most {MAX_IMPORT_BYTES // 1024 ** 2} MB together.")
    tables = []
    names = _clean_names([re.sub(r"\.csv$", "", PurePath(filename).name, flags=re.IGNORECASE)
                          for filename, _ in files], "table")
    for name, (filename, content) in zip(names, files):
        headers, rows = _read_lines(filename, content)
        columns = [Column(column, header, _find_type([row[i] for row in rows]))
                   for i, (column, header) in enumerate(zip(_clean_names(headers, "column"), headers))]
        tables.append(Table(name, filename, columns, rows))
    return tables
