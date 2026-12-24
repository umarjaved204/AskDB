"""Structured SQL generation."""
import sqlglot
from pydantic import BaseModel, Field, PrivateAttr, field_validator
from sqlglot.errors import SqlglotError

from askdb.llm import ask_llm


class SQLReply(BaseModel):
    """The SQL that answers the question, and how it does so."""

    answerable: bool = Field(description="False when the message is not a question that the listed tables can answer")
    interpretations: list[str] = Field(description=(
        "Empty when the question has one clear meaning. When it is ambiguous, 2 to 4 rewritten questions, "
        "each complete on its own and with only one meaning, in plain words without SQL or column names"
    ))
    sql: str = Field(description=(
        "One PostgreSQL SELECT statement, without markdown. For an ambiguous question, answer the first interpretation"
    ))
    explanation: str = Field(description="What the SQL does, in one or two plain sentences for a non-programmer")
    confidence: float = Field(ge=0, le=1, description="How likely the SQL is to answer the question correctly, 0 to 1")
    tables: list[str] = Field(description="Every table the SQL uses")
    columns: list[str] = Field(description="Every column the SQL uses, as table.column")
    _provider: str = PrivateAttr("")  # set by ask_llm; not part of what the LLM fills in

    @field_validator("sql")
    @classmethod
    def check_syntax(cls, sql: str) -> str:
        """Syntax only. The message goes back to the LLM for its one retry."""
        try:
            statements = sqlglot.parse(sql, dialect="postgres")
        except SqlglotError as error:
            raise ValueError(f"Invalid PostgreSQL syntax: {error}") from error
        if not any(statements):
            raise ValueError("The SQL is empty")
        return sql.strip()


def generate_sql(system: str, question: str, skip: str = "") -> SQLReply:
    """Return SQL with valid syntax. Whether it is safe to run is not checked here."""
    return ask_llm(system, question, SQLReply, skip)
