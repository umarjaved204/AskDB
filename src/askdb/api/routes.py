"""The /v1 endpoints. Plain def, so that FastAPI runs the blocking pipeline in a thread."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from askdb.db import connect
from askdb.guardrails.audit import read_history
from askdb.pipeline import Clarification, answer, to_records
from askdb.schema import get_foreign_keys, get_schema

router = APIRouter(prefix="/v1")

# The client makes a random UUID and keeps it: whoever has it can read that session's history.
# In a header, because addresses end up in access logs.
SessionId = Annotated[UUID, Header(alias="X-Session-Id")]


class Question(BaseModel):
    # Its length is checked in the pipeline, for both front ends.
    question: str = Field(examples=["Which 5 artists sold the most tracks?"])


@router.post("/query")
def query(body: Question, session_id: SessionId) -> dict:
    result = answer(body.question, str(session_id))
    if isinstance(result, Clarification):
        return {"status": "clarification", "interpretations": result.interpretations}
    check, second = result.back_translation, result.second
    return {
        "status": "answered",
        "sql": result.reply.sql,
        "explanation": result.reply.explanation,
        "tables": result.reply.tables,
        "columns_used": result.reply.columns,
        "result": to_records(result.data),
        "seconds": result.seconds,
        "confidence": {"score": result.confidence.score, "low": result.confidence.low,
                       "signals": result.confidence.signals},
        "back_translation": check and check._asdict(),
        "warnings": result.warnings,
        "guardrails": [check._asdict() for check in result.guardrails],
        "second_version": second and {
            "sql": second.sql, "difference": second.difference,
            "result": None if second.data is None else to_records(second.data),
        },
    }


@router.get("/schema")
def schema() -> dict:
    """Without the personal columns."""
    with connect() as conn:
        return {"tables": get_schema(conn),
                "joins": [{"from": f"{table}.{column}", "to": f"{other}.{referred}"}
                          for table, column, other, referred in get_foreign_keys(conn)]}


@router.get("/history")
def history(session_id: SessionId) -> list[dict]:
    """Newest first, with the first rows of each result."""
    return [{key: value for key, value in entry.items() if key != "session_id"}
            for entry in read_history(str(session_id))]
