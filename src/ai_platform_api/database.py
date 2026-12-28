"""Create the SQLAlchemy engine: the application's single path to PostgreSQL.

The three SQLAlchemy objects this project uses, lowest level first
------------------------------------------------------------------
Engine   (this file)
    Knows *how* to connect (URL, driver, options) and owns a **connection pool**.
    Creating an engine opens no connection; the first query does. Opening a
    PostgreSQL connection costs a TCP + TLS handshake and authentication, so the
    pool keeps finished connections open and lends them out again. The default
    QueuePool keeps up to 5 idle connections and allows 10 extra under load.
Session  (service.py)
    One unit of work. It borrows a connection from the pool, runs one transaction,
    tracks the ORM objects it loaded, turns attribute changes into UPDATEs on
    commit, and returns the connection to the pool when closed.
Mapped class  (models.py)
    ``WorkloadRow`` describes the ``workloads`` table as a Python class.

Driver
------
SQLAlchemy builds SQL but does not speak PostgreSQL's network protocol itself; it
delegates to a DBAPI driver. ``postgresql+psycopg`` selects **psycopg 3**, which
pyproject installs as ``psycopg[binary]``. The binary extra bundles libpq (the C
client library), so no system PostgreSQL client installation is needed.

A raw psycopg version of the same table operations, without SQLAlchemy, is kept
as a lesson in ``examples/database_walkthrough.py``. The application uses only this.
"""

# Engine: the type returned by create_engine (used for the annotation).
# create_engine: builds an Engine + pool from a URL and options; does not connect.
from sqlalchemy import Engine, create_engine

# make_url parses "postgresql://host:5432/db?sslmode=require" into an immutable URL
# object whose parts (driver, user, password, host, query) can be replaced safely.
from sqlalchemy.engine import make_url

# Settings carries the three database values read once at startup.
from ai_platform_api.config import Settings

# Seconds libpq may spend establishing a connection (TCP, TLS, authentication).
# It bounds *connecting* only; it is not a timeout for SQL statements.
CONNECT_TIMEOUT_SECONDS = 5


def create_database_engine(settings: Settings) -> Engine:
    """Build a pooled engine for the configured PostgreSQL database."""
    # .set() returns a copy of the URL with these parts replaced. Credentials go
    # in here, not in DATABASE_URL, for two reasons:
    #   * the URL in .env stays free of secrets and can be shared/logged;
    #   * a password with '@', ':' or '/' needs no manual percent-encoding,
    #     because the URL object stores it as a separate field.
    url = make_url(settings.database_url).set(
        drivername="postgresql+psycopg",
        username=settings.database_user,
        password=settings.database_password,
    )
    return create_engine(
        url,
        # Passed unchanged to psycopg.connect(...) for every new pooled connection.
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
        # Before lending out a pooled connection, check it is still alive and
        # transparently replace it if the server closed it (database restart,
        # failover, idle timeout on a proxy). Costs one tiny round trip.
        pool_pre_ping=True,
        # Keep bound parameter values (workload specs, idempotency keys) out of
        # SQLAlchemy's exception messages and logs.
        hide_parameters=True,
    )
