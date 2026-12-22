# Twiggy Genie Backend

FastAPI backend with PostgreSQL persistence, SQLAlchemy 2.x models, and signed bearer tokens.

## Requirements

- Python 3.14
- PostgreSQL 18

## Installation

From the repository root in PowerShell:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
if (-not (Test-Path backend\.env)) {
    Copy-Item backend\.env.example backend\.env
}
```

If a virtual environment already exists, activate it instead of creating another one.

## Environment configuration

Edit `backend/.env` and set:

- `DATABASE_URL`: SQLAlchemy URL using the `postgresql+psycopg` driver.
- `JWT_SECRET_KEY`: a private random key of at least 32 characters.
- `JWT_ALGORITHM`: one of `HS256`, `HS384`, or `HS512`.
- `ACCESS_TOKEN_EXPIRE_MINUTES`: positive token lifetime.
- `CORS_ORIGINS`: JSON array of allowed frontend origins.

Generate a key with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

URL-encode reserved characters in PostgreSQL usernames or passwords (for example, `@` as `%40`) before placing them in `DATABASE_URL`. Keep `.env` private; it is excluded by `.gitignore`.

## Database setup

Create a PostgreSQL database, for example:

```powershell
psql -U postgres -c "CREATE DATABASE twiggy_genie;"
```

After configuring `DATABASE_URL`, create the tables from the `backend` directory:

```powershell
python -m app.init_db
```

The schema uses UUID primary keys, foreign keys, check constraints, uniqueness rules, and indexes. `init_db` creates missing tables without dropping existing data.

## Run the backend

From the `backend` directory with the virtual environment active:

```powershell
python -m uvicorn app.main:app --reload
```

- Health check: <http://127.0.0.1:8000/health>
- Swagger UI: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

`/health` is a liveness check; database-backed endpoints report sanitized errors if PostgreSQL is unavailable.

`POST /api/eval/token` creates a fresh persisted user profile and returns an `access_token` bearer token. Authenticated routes verify the JWT signature and load the user using its `sub` claim; client-supplied user IDs are not used for ownership.

## Tests

From the `backend` directory:

```powershell
python -m pytest
python -m compileall -q app tests
```

The API persistence and authentication tests use the configured PostgreSQL database. They do not substitute an in-memory or SQLite database. Configure a dedicated test database before running them against data that must be kept.
