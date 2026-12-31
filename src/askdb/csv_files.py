"""Read the user's CSV files: limits, safe table and column names, and column types. Stores nothing."""
import csv
import io
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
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
TIMESTAMP = re.compile(DATE.pattern + r"[ T][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?")

# Characters without a visible shape that Python counts as letters or accents. They could hide text in a name.
INVISIBLE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
# The first line, which can have line breaks inside quotes.
FIRST_LINE = re.compile(r'(?:"[^"]*"|[^"\r\n])*')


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


def _exists(kind: type[date], value: str) -> bool:
    try:
        kind.fromisoformat(value)
    except ValueError:  # such as February 30
        return False
    return True


def _is_date(value: str) -> bool:
    return bool(DATE.fullmatch(value)) and _exists(date, value)


def _is_timestamp(value: str) -> bool:
    return bool(TIMESTAMP.fullmatch(value)) and _exists(datetime, value)


# The first type that fits every value wins. Anything else is text, so that nothing in the file changes.
TYPES: dict[str, Callable[[str], object]] = {
    "bigint": WHOLE.fullmatch,
    "numeric": DECIMAL.fullmatch,
    "date": _is_date,
    "timestamp": _is_timestamp,
    "boolean": lambda value: value.lower() in ("true", "false"),
}


def _find_type(values: list[str | None]) -> str:
    filled = [value for value in values if value is not None]
    if not filled:
        return "text"
    return next((name for name, fits in TYPES.items() if all(map(fits, filled))), "text")


def _clean(text: str) -> str:
    """Only letters of any alphabet, digits and single underscores, in lower case."""
    text = INVISIBLE.sub("", unicodedata.normalize("NFKD", text)).lower()
    text = re.sub("(?<=[a-z])[\u0300-\u036f]+", "", text)  # é becomes e; accents of other alphabets stay
    name = ""
    for char in text:
        category = unicodedata.category(char)
        # An accent or vowel sign belongs to the letter before it.
        if char.isalnum() or (category[0] == "M" and name and name[-1] != "_"):
            name += char
        elif category != "Cf" and not name.endswith("_"):  # Cf: invisible, such as a zero-width space
            name += "_"
    return unicodedata.normalize("NFC", name).strip("_")


def _cut(name: str, length: int) -> str:
    """At most this many bytes, without half a letter at the end."""
    return name.encode()[:length].decode(errors="ignore")


def _clean_names(texts: list[str], kind: str) -> list[str]:
    """Clean names, all different, that work in SQL without quotes."""
    names: list[str] = []
    for number, text in enumerate(texts, 1):
        base = _clean(text)
        if not base:
            base = f"{kind}_{number}"
        elif base in RESERVED or base[0].isdigit() or base.startswith("pg_"):
            base = f"{kind}_{base}"
        name = base = _cut(base, MAX_IMPORT_NAME_LENGTH)
        copy = 1
        while name in names:
            copy += 1
            ending = f"_{copy}"
            name = _cut(base, MAX_IMPORT_NAME_LENGTH - len(ending)) + ending
        names.append(name)
    return names


def _find_separator(text: str) -> str:
    """A comma, unless the first line has only semicolons or tabs outside quotes."""
    line = re.sub(r'"[^"]*"', "", FIRST_LINE.match(text.lstrip("\r\n"))[0])
    if "," in line or not re.search(r"[;\t]", line):
        return ","
    return max(";\t", key=line.count)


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
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_find_separator(text), strict=True)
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
