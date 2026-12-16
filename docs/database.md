# Direct database walkthrough

This standalone lesson covers direct PostgreSQL access. Another
team is assumed to have configured the database, table, credentials and network.
This guide covers the direct psycopg example. The running API uses the configured real Kubernetes client and SQLAlchemy; see [the W03 service guide](W03.md). Schema provisioning and
migrations are owned externally. W01/W02 code is unchanged.

## Files to read

1. `examples/database_walkthrough.py`: the connection, five plain SQL functions,
   and `main`, which invokes them in order. Self-contained; not imported by the app.
2. `examples/test_database_walkthrough.py`: checks configuration, parameter binding
   and result conversion with mocks, without contacting a database.
3. `schema.sql`: the table the example (and the API) expects.

## Configuration and existing table

Connection settings are local environment variables. `.env.example` contains
placeholders; `.env` is ignored by git. The example's `main` loads `.env` from the
current directory; exported variables take precedence.

```bash
cp .env.example .env
# Edit .env using the values supplied by the database team.
```

Keep username/password in `DATABASE_USER` and `DATABASE_PASSWORD`, separate from
`DATABASE_URL`. Quote shell values containing special characters. The URL uses
PostgreSQL syntax, for example `postgresql://HOST:5432/ai_platform?sslmode=require`;
use the TLS/network settings supplied by the database team.

The assumed table contract is:

| Existing column | Expected data |
| --- | --- |
| `workloads.id` | UUID identifier stored as text (36 characters) |
| `workloads.spec` | JSON/JSONB containing the inference or training specification |
| `workloads.state` | Text such as ACCEPTED or RUNNING |

The API also maps tenant, idempotency_key, cancel_requested, error and created_at.
The schema contract and defaults for those columns are in the [W03 guide](W03.md).
This example omits them and relies on their defaults. Neither connection function
creates or inspects the schema; table compatibility must be confirmed before
running against the provided database.

## Chronological walkthrough

Run this only when connection details are configured and the existing table is
available:

```bash
.venv/bin/python examples/database_walkthrough.py
```

The example creates a fresh UUID, inserts its own row, reads/updates it, lists up
to 20 rows, and deletes its own row before committing. No demo row remains after
successful completion. This example has not been run against a live database.

### 1. Python imports the modules

Imports make the existing domain models, database driver and functions available.
Function definitions are loaded into memory, but their bodies do not run yet.
Importing `database_walkthrough.py` does not read credentials or open a connection. Keeping
network work inside an explicit function makes the import predictable.

### 2. The script calls main

`if __name__ == "__main__": main()` runs when the example is executed directly.
Importing the example from another module does not run it. `main` contains the
sequence of database operations in one place.

### 3. main creates a Workload object

`InferenceSpec(...)` describes the workload and validates its fields with Pydantic.
`Workload(...)` wraps it with a new UUID and the default ACCEPTED state. These are
ordinary Python objects at this point; nothing has been written to PostgreSQL.
The UUID lets every subsequent statement refer to exactly this record.

### 4. connect_database opens a connection

`os.environ[...]` reads the three exported local values. `Connection[DictRow].connect(...)`
contacts PostgreSQL and authenticates immediately when the function is called.
Credentials are passed separately so special characters in the password do not
need to be manually encoded into a connection URL.

`row_factory=dict_row` makes query results dictionaries keyed by column names,
which are easy to pass to our existing Pydantic models. `connect_timeout=5` bounds
the connection attempt; it is not a timeout for subsequent SQL statements.

The explicit `Connection[DictRow]` factory tells Pylance that this connection
returns dictionary rows. The `psycopg.connect` alias defaults to tuple rows in the
installed typing declarations, which caused the reported return-type mismatch.
The return annotation documents the same row type. No type error is suppressed.

The API reads the same three database variables once through `config.Settings`
and passes them to `create_database_engine(settings)`, which lets SQLAlchemy manage
its own connections with ordinary tuple rows. An engine
is a connection-pool manager; creating it does not connect. `models.py` holds the
existing-table mapping, keeping it outside the connection setup.

### 5. with defines the transaction boundary

`with connect_database() as connection:` keeps one connection available for the
whole example. All operation functions receive it rather than opening their own
connections. This makes their execution order and shared transaction explicit.

The first statement starts a transaction. The connection context commits it on
successful exit, rolls it back if an exception leaves the block, and closes the
connection. Individual operation functions do not commit independently.

### 6. create_workload inserts the record

`model_dump(mode="json")` turns the spec into JSON-compatible Python data.
`Jsonb(...)` tells psycopg to send it as PostgreSQL JSON data. `.state.value` gives
the stored enum text. `connection.execute(...)` sends the INSERT statement.

`%s` placeholders receive values through a separate parameter tuple. This lets
the driver handle UUIDs, JSON, quotes and text as data. It avoids constructing SQL
by joining user values into its text. The insert is visible within this transaction
but has not yet been committed for other sessions.

### 7. get_workload reads the inserted row

The SELECT filters by this UUID. `fetchone()` returns one dictionary or None if
there is no matching record. `Workload.model_validate(row)` reconstructs the typed
Python object from the returned columns. Returning None for a missing row keeps
this small function easy to use.

### 8. update_workload_state changes one field

The UPDATE sets the stored state and filters by UUID. `rowcount == 1` reports
whether one record matched; False means none matched. Updating this database field
does not execute a workload. The next get_workload call reads the new value inside
the same transaction.

### 9. list_workloads reads a small batch

The SELECT orders by ID and applies the supplied limit (20 by default).
`fetchall()` retrieves those rows, and each row is converted into a Workload object.
The limit keeps a simple list operation from loading the entire table by default.
Ordering by UUID is deterministic, not chronological by creation time.

### 10. delete_workload removes this demonstration row

DELETE filters by the generated UUID. `rowcount == 1` reports whether a row was
removed. The following get returns None. This deletes a database record only.
The example never issues a broad DELETE or deletes any Kubernetes resource.

### 11. The block exits

The connection context commits the whole successful transaction and closes the
connection. Because the example inserted and deleted the same record inside that
transaction, no demo record remains. If a statement failed, the exception would
propagate and the context would roll back the transaction instead.

## Verification

```bash
.venv/bin/python -m pytest -q -k 'not timeout and not cancellation'
.venv/bin/python -m mypy
```

Tests use mocked psycopg calls. They check separate credentials, parameterized SQL,
JSON conversion, typed reads, missing rows, limits and affected-row results. They
do not establish server connectivity, real SQL execution or transaction durability.
The original four W02 prediction-gated tests remain excluded. See
[W03 evidence](learning/W03.md) for recorded results.

Sources consulted: [psycopg basic usage](https://www.psycopg.org/psycopg3/docs/basic/usage.html)
and [query parameters](https://www.psycopg.org/psycopg3/docs/basic/params.html).
