"""Embedding-based table filter: keeps the part of the schema that a question needs."""
import re
from functools import lru_cache

import numpy as np

from askdb.config import EMBEDDING_MODEL, EMBEDDING_REVISION, FILTER_TOP_TABLES
from askdb.prompts import GLOSSARY

Schema = dict[str, dict[str, str]]
ForeignKeys = list[tuple[str, str, str, str]]
Samples = dict[str, list[str]]


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer  # slow import, so only when a question is asked

    return SentenceTransformer(EMBEDDING_MODEL, revision=EMBEDDING_REVISION, device="cpu")


@lru_cache
def embed(texts: tuple[str, ...]) -> np.ndarray:
    return _model().encode(list(texts), normalize_embeddings=True)


def _describe(table: str, columns: dict[str, str], samples: Samples, glossary: dict[str, str]) -> tuple[str, ...]:
    """Short phrases about the table: a question about one column matches better than against one long text."""
    name = table.replace("_", " ")
    return (
        name,
        *(f"{name} {column.replace('_', ' ')}" for column in columns),
        *(term for term, meaning in glossary.items() if re.search(rf"\b{table}\b", meaning)),
        *(f"{key.split('.')[1]}: {', '.join(values)}" for key, values in samples.items() if key.split(".")[0] == table),
    )


def _join_path(start: str, end: str, foreign_keys: ForeignKeys) -> list[str]:
    """Return the tables on the shortest join path, or nothing when the tables are not connected."""
    paths, seen = [[start]], {start}
    for path in paths:  # grows while it is read: breadth-first search
        if path[-1] == end:
            return path
        for table, _, referred, _ in foreign_keys:
            for here, there in ((table, referred), (referred, table)):
                if here == path[-1] and there not in seen:
                    seen.add(there)
                    paths.append([*path, there])
    return []


def filter_schema(
    question: str, schema: Schema, foreign_keys: ForeignKeys, samples: Samples,
    glossary: dict[str, str] = GLOSSARY,
) -> tuple[Schema, ForeignKeys, Samples]:
    """Keep the tables closest to the question, the tables that join them and all they reference, directly or not."""
    asked = embed((question,))[0]
    scores = {table: (embed(_describe(table, columns, samples, glossary)) @ asked).max()
              for table, columns in schema.items()}
    top = sorted(schema, key=scores.get, reverse=True)[:FILTER_TOP_TABLES]
    keep = set(top).union(*(_join_path(top[0], table, foreign_keys) for table in top))
    while new := {referred for table, _, referred, _ in foreign_keys if table in keep} - keep:
        keep |= new
    return (
        {table: columns for table, columns in schema.items() if table in keep},
        [key for key in foreign_keys if key[0] in keep and key[2] in keep],
        {column: values for column, values in samples.items() if column.split(".")[0] in keep},
    )
