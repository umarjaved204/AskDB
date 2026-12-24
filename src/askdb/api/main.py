"""FastAPI app. Every error is {"status", "message"}, with details only in the server log.
A blocked query also has "guardrails": the result of each check."""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from askdb.api.routes import router
from askdb.llm import LLMError
from askdb.pipeline import BlockedError, InvalidQuestionError, LimitError, QueryError, UnavailableError

log = logging.getLogger(__name__)
HTTP_CODES = {QueryError: 400, BlockedError: 400, InvalidQuestionError: 422, LimitError: 429, UnavailableError: 503}

app = FastAPI(title="AskDB")
app.include_router(router)


def _error(code: int, status: str, message: str, **fields) -> JSONResponse:
    return JSONResponse({"status": status, "message": message, **fields}, code)


@app.exception_handler(QueryError)
def query_error(request: Request, error: QueryError) -> JSONResponse:
    fields = {}
    if isinstance(error, BlockedError):
        fields["guardrails"] = [check._asdict() for check in error.guardrails]
    return _error(HTTP_CODES[type(error)], error.status, str(error), **fields)


@app.exception_handler(LLMError)
def llm_error(request: Request, error: LLMError) -> JSONResponse:
    return _error(503, "unavailable", str(error))


@app.exception_handler(SQLAlchemyError)
def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    log.error("Database request failed", exc_info=error)
    return _error(503, "unavailable", "The database is unavailable right now. Please try again in a minute.")


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    fields = ", ".join(sorted({str(item["loc"][-1]) for item in error.errors()}))
    return _error(422, "error", f"Missing or invalid: {fields}.")


@app.exception_handler(Exception)
def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    return _error(500, "error", "Something went wrong. Please try again.")  # the server logs the traceback itself
