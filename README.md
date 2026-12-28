# SQLMate

The service behind a no-code, visual SQL query builder. Users build multi-table queries without writing SQL — SQLMate automatically resolves foreign key relationships, generates JOIN clauses via BFS graph traversal, and executes the query against a connected relational database.

Originally developed as a university course project (CS411, UIUC — Team 006: 0.1xDevelopers). This fork is integrated into the Court Vision platform as a private backend-only query service, connected to the Court Vision PostgreSQL database instead of the original music dataset. Browser traffic reaches it only through the Court Vision API proxy.

---

## What it does

- Serves the tables and columns a client can build a query from
- Takes a selection of columns, filter constraints, aggregations (SUM, COUNT, AVG, MIN, MAX), GROUP BY, ORDER BY, and LIMIT
- Generates the full SQL query with automatic multi-table JOINs
- Returns the rows, and saves a result to the user's account
- Saved tables can be queried again or deleted by the user who saved them

---

## Tech stack

### Backend
| Technology | Purpose |
|---|---|
| Python 3.12+ | Runtime |
| FastAPI | REST API framework |
| SQLAlchemy 2.0 | Database ORM, connection pooling, schema introspection |
| Pydantic v2 | Request/response validation |
| PyJWT | Clerk JWT verification |
| Uvicorn | ASGI server |
| MySQL / PostgreSQL | Supported databases |

### Infrastructure
| Technology | Purpose |
|---|---|
| Docker + docker-compose | Containerized local dev and deployment |
| Railway.app | Backend hosting |

---

## Directory structure

```
sqlmate/
├── src/sqlmate/              # Python package (installed via pyproject.toml)
│   ├── backend/              # FastAPI application
│   │   ├── main.py           # App entry point, lifespan
│   │   ├── startup.py        # Schema introspection + db_schema.json generation
│   │   ├── routers/
│   │   │   ├── query.py      # POST /query (run visual query)
│   │   │   └── user_data.py  # GET/POST /users/* (saved tables)
│   │   ├── classes/
│   │   │   ├── database.py   # SQLAlchemyDB: connection pooling, metadata fetch
│   │   │   ├── metadata.py   # Metadata/graph class with BFS shortest-path JOIN resolver
│   │   │   └── queries/
│   │   │       └── base.py   # BaseQuery: SELECT/WHERE/GROUP BY builders
│   │   └── utils/
│   │       ├── constants.py  # Env var loading (DB_*, CLERK_*, SQLMATE_*)
│   │       ├── generators.py # compile_query() — checks a visual query and assembles its SQL
│   │       ├── guard.py      # The checks on every field of a visual query
│   │       ├── user_tables.py # Saved tables: naming, ownership, create and drop
│   │       ├── clerk_auth.py # Clerk JWT verification dependency
│   │       └── serialization.py # Query result → Table response object
│   └── cli/                  # `sqlmate` CLI tool
│       ├── cli.py            # Commands: init, run, cleanup
│       └── setup/
│           ├── env_setup.py  # Interactive credential prompting, secrets.env creation
│           ├── db_setup.py   # DB init DDL, schema JSON generation, table selection
│           └── sql/          # DDL templates for MySQL and PostgreSQL
├── scripts/
│   └── export_contract.py    # Writes what the API takes and answers, for the type registry
├── docker/
│   └── backend.Dockerfile    # Python 3.13-slim, installs package, runs uvicorn
├── docker-compose.yaml       # backend (8081) with a shared schema volume
├── pyproject.toml            # Python package config, CLI entry point
├── data/
│   ├── raw/                  # Original CSV datasets (Spotify/music — original project)
│   ├── processed/            # ETL output CSVs
│   └── worker.py             # Data preprocessing script (Spotify dataset → normalized CSVs)
└── TECHNICAL_SURVEY.md       # Architecture overview and design pattern docs
```

---

## How it works

### Graph-based JOIN resolution

At startup, `startup.py` introspects the connected database using SQLAlchemy's `information_schema` queries. It builds a `Metadata` object (`classes/metadata.py`) that represents all tables as nodes and foreign key relationships as directed edges. When a user queries multiple tables, `generate_query()` calls `metadata.shortest_path_from_set()` — a multi-source BFS — to find the minimal JOIN path between tables, automatically inserting intermediate tables if needed.

### Query generation pipeline

```
Client selections
  → POST /query [QueryRequest JSON]
  → [BaseQuery()] per table [backend]
  → generate_query() → SQL string
  → read-only keyword check
  → SQLAlchemy execute
  → serialized Table response
```

Generated SQL uses CTEs for tables with constraints (improves query planner performance), then builds SELECT → FROM → JOIN → WHERE → GROUP BY → ORDER BY → LIMIT in order.

### Schema introspection and filtering

On backend startup, the schema is written to `db_schema.json` and served at `GET /schema`, which API clients use to populate a table browser. You can restrict which tables are exposed using environment variables:

- `SQLMATE_ALLOWED_SCHEMAS` — comma-separated list of schemas to include (e.g., `nba,stats_s2`)
- `SQLMATE_BLOCKED_TABLES` — comma-separated list of tables to exclude
- Tables prefixed `u_` (user-created saved tables) are always excluded from the schema browser

---

## Setup and installation

### Prerequisites

- Python 3.12+
- Docker and Docker Compose (for containerized run)
- A MySQL or PostgreSQL database

### Option 1: CLI + Docker (recommended)

The `sqlmate` CLI guides you through setup and then launches the app via Docker Compose.

```bash
# Install the Python package
pip install .

# Run interactive setup (prompts for DB credentials, writes ~/.sqlmate/secrets.env)
sqlmate init

# Start the app (builds and runs Docker containers)
sqlmate run

# Cleanup: removes the sqlmate schema/database SQLMate created
sqlmate cleanup
```

After `sqlmate run`, the API is available at http://localhost:8081.

### Option 2: Docker Compose directly

Copy and populate your environment variables, then run:

```bash
docker compose up --build
```

The `docker-compose.yaml` reads from environment variables (see Configuration below).

### Option 3: Manual local development

**Backend:**
```bash
cd src
pip install -e ..
# Set environment variables (see Configuration)
uvicorn sqlmate.backend.main:app --reload --port 8081
```

---

## Configuration

All configuration is via environment variables. In local development, the backend looks for `~/.sqlmate/secrets.env` (created by `sqlmate init`) or a `secrets.env` file in the working directory. In production/Docker, set these directly.

| Variable | Required | Default | Description |
|---|---|---|---|
| `DB_HOST` | Yes | — | Database host |
| `DB_USER` | Yes | — | Database user |
| `DB_PASS` | Yes | — | Database password |
| `DB_NAME` | Yes | — | Database name |
| `DB_PORT` | No | `3306` (MySQL) / `5432` (PG) | Database port |
| `DB_QUERY_USER` / `DB_QUERY_PASS` | No | `DB_USER` / `DB_PASS` | Read-only role that runs the visual queries |
| `DB_APP_USER` / `DB_APP_PASS` | No | `DB_USER` / `DB_PASS` | Role that writes saved tables in the `sqlmate` schema |
| `DB_TYPE` | No | `mysql` | `mysql` or `postgresql` |
| `DB_SCHEMA` | No | `public` | PostgreSQL schema to introspect; use `*` for all schemas |
| `PORT` | No | `8080` | Backend server port |
| `CLERK_JWKS_URL` | Yes (fork) | — | Clerk JWKS endpoint for JWT verification |
| `SQLMATE_ALLOWED_SCHEMAS` | No | (all) | Comma-separated schemas to expose in the query builder |
| `SQLMATE_BLOCKED_TABLES` | No | (none) | Comma-separated tables to hide from users |
| `METRICS_URL` / `METRICS_TOKEN` | No | — | The metrics proxy ([moxie](https://github.com/court-vision/moxie)), told how long each request took. Without both, nothing is sent |
| `SQLMATE_SCHEMA_DIR` | No | `/app/schema` | Directory where `db_schema.json` is written |

---

## API endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/` | — | Health welcome message |
| `GET` | `/health` | — | Health check |
| `GET` | `/schema` | — | Returns `db_schema.json` (table/column list for clients) |
| `POST` | `/query` | — (Clerk JWT to query a saved table) | Executes a visual query; returns the result table |
| `GET` | `/users/get_tables` | Clerk JWT | Lists user's saved tables, each with the `table` and `columns` to query it by |
| `POST` | `/users/save_table` | Clerk JWT | Runs a visual query (`query_params` and `options`, as in `/query`) and saves the result under `table_name` |
| `GET` | `/users/get_table_data` | Clerk JWT | Returns the rows of one saved table |
| `POST` | `/users/delete_table` | Clerk JWT | Deletes one or more saved tables |

The callers' types are generated from this API by [typestry](https://github.com/court-vision/typestry), the type registry. CI exports it (`scripts/export_contract.py`) and fails while the registry hasn't it: a change to a message goes there first, by a pull request of its own.

A query names tables of the exposed schemas (`SQLMATE_ALLOWED_SCHEMAS`) and the caller's own saved tables; SQLMate's own bookkeeping and the database's system schemas are never available. Clients send visual queries, not SQL: every statement is written by `utils/generators.py` from fields checked in `utils/guard.py`.

The `POST /query` endpoint enforces read-only access — it rejects any generated SQL containing `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `REPLACE`, `MERGE`, `GRANT`, or `REVOKE`.

---

## Key features

- **No SQL required**: full query construction from a selection of tables and columns
- **Automatic JOIN resolution**: BFS on foreign key graph finds minimal join path between any tables
- **CTE-based filtering**: tables with WHERE constraints are materialized as CTEs before the main SELECT
- **Aggregations**: SUM, COUNT, AVG, MIN, MAX with GROUP BY support
- **Type-aware constraints**: string columns use LIKE/quoted comparisons; numeric columns use raw values
- **Column aliases**: rename any output column inline
- **ORDER BY priority**: multi-column ordering with ASC/DESC direction
- **LIMIT control**: configurable result size (1,000 by default, 10,000 at most)
- **Saved tables**: persist query results as `u_{clerk user id}_{name}` tables; their owner can query them again
- **Multi-database support**: MySQL and PostgreSQL with unified SQLAlchemy layer
- **Schema filtering**: restrict exposed tables per deployment via env vars

---

## Data preprocessing (original project)

`data/worker.py` is a one-time ETL script that processes the original Spotify dataset used in the university project. It normalizes a flat CSV into three relational tables (tracks, albums, artists) with proper foreign key links, and writes them to `data/processed/`. This is not needed for the Court Vision fork.

---

## Fork notes

This is a fork of the original SQLMate project (CS411 Team 006, UIUC). Key differences from the original:

- **Authentication**: The original used a custom JWT + bcrypt auth system (`/auth/register`, `/auth/login`). This fork replaces it entirely with [Clerk](https://clerk.com) — the `verify_clerk_token` FastAPI dependency validates Clerk JWTs.
- **Database**: Connected to the Court Vision PostgreSQL database (NBA stats, player data) instead of the original Music database. `SQLMATE_ALLOWED_SCHEMAS=nba,stats_s2` restricts the query builder to relevant schemas.
- **Browser boundary**: SQLMate exposes no browser CORS surface; the Court Vision API is the only browser-facing hop.
- **Deployment**: Private Railway service with no public domain. Anonymous schema/query traffic is proxied through `/v1/sqlmate`; authenticated saved-table operations use `/v1/internal/sqlmate`.
- **Frontend removal**: the Next.js client under `frontend/` was deleted (see
  `docs/PRODUCTION_READINESS.md` item 8). Its `next.config.js` rewrote `/query`,
  `/schema`, `/users/*` and `/auth/*` straight through to `BACKEND_URL`, so
  deploying it anywhere would have re-opened a path to the backend that bypassed
  the credential boundary closed in item 3. Recover it from git history if a UI
  is ever wanted again — but re-audit those rewrites first.
- **Schema introspection**: Added `SQLMATE_ALLOWED_SCHEMAS` and `SQLMATE_BLOCKED_TABLES` env vars for fine-grained control over which tables are exposed.
- **PostgreSQL multi-schema support**: `DB_SCHEMA=*` mode introspects all user schemas; schema-qualified table names (e.g., `nba.players`) are handled throughout the query builder.
