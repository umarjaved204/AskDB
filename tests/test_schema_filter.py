"""Schema filter tests. They use the real embedding model and the database."""
import pytest

from askdb import schema_filter
from askdb.db import connect
from askdb.schema import get_foreign_keys, get_sample_values, get_schema


@pytest.fixture(scope="module")
def full():
    with connect() as conn:
        return get_schema(conn), get_foreign_keys(conn), get_sample_values(conn)


@pytest.mark.parametrize("question, needed", [
    ("Who are the 5 best-selling artists?", {"artist", "album", "track", "invoice_line"}),
    ("Which 5 artists sold the fewest tracks?", {"artist", "album", "track", "invoice_line"}),
    ("Which albums does AC/DC have?", {"artist", "album"}),
    ("Total sales in Germany", {"invoice"}),
    ("Which customers bought songs by Iron Maiden?",
     {"customer", "invoice", "invoice_line", "track", "album", "artist"}),
    ("Which support rep has the highest sales?", {"employee", "customer", "invoice"}),
    ("Which playlists include songs by U2?", {"playlist", "playlist_track", "track", "album", "artist"}),
    ("Which media type sells best?", {"media_type", "track", "invoice_line"}),
])
def test_needed_tables_are_kept(full, question, needed):
    assert needed <= set(schema_filter.filter_schema(question, *full)[0])


@pytest.mark.parametrize("question", [
    "Which customers have never bought a track in the Metal genre?",  # lost customer
    "How much revenue did the customers of each support rep bring in?",  # lost employee
])
def test_references_are_followed_to_the_end(full, question):
    schema = schema_filter.filter_schema(question, *full)[0]
    assert {"invoice", "customer", "employee"} <= set(schema)
    assert all(referred in schema for table, _, referred, _ in full[1] if table in schema)


def test_other_tables_are_dropped_with_their_joins_and_values(full):
    schema, keys, samples = schema_filter.filter_schema("Who is the manager of each employee?", *full)
    assert "employee" in schema and len(schema) < len(full[0])
    assert keys == [key for key in full[1] if {key[0], key[2]} <= set(schema)]
    assert set(samples) == {column for column in full[2] if column.split(".")[0] in schema}


def test_join_path_finds_the_tables_in_between(full):
    path = schema_filter._join_path("artist", "customer", full[1])
    assert path == ["artist", "album", "track", "invoice_line", "invoice", "customer"]
    assert schema_filter._join_path("artist", "unconnected", full[1]) == []
