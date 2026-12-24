"""Read-only PostgreSQL connection."""
import os

from dotenv import load_dotenv
from sqlalchemy import URL, Connection, CursorResult, NullPool, create_engine

from askdb.config import DB_CONNECT_TIMEOUT_SECONDS, DB_HOST, DB_NAME, DB_PORT, DB_USER

load_dotenv()

_engine = create_engine(
    URL.create(
        "postgresql+psycopg",
        username=DB_USER,
        password=os.getenv("READONLY_DB_PASSWORD"),
        host=DB_HOST,
        port=DB_PORT,
        database=DB_NAME,
    ),
    poolclass=NullPool,  # a new session each time, so generated SQL cannot affect the next question
    execution_options={"postgresql_readonly": True},  # BEGIN READ ONLY, whatever the role's default is
    connect_args={
        "connect_timeout": DB_CONNECT_TIMEOUT_SECONDS,
        "prepare_threshold": 0,  # prepare every query: PostgreSQL then rejects several statements in one
    },
)


def connect() -> Connection:
    """Connect as the read-only role. The caller closes it, which rolls the transaction back."""
    return _engine.connect()


def run_sql(conn: Connection, sql: str) -> CursorResult:
    """Run SQL exactly as written, so that % and : in it are not read as parameters."""
    return conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
