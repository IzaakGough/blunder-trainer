# blunder-trainer

Personal puzzle trainer built from your own chess blunders (FastAPI + python-chess + Stockfish + React).

## Layout

```
backend/     FastAPI + SQLAlchemy 2.0 + Alembic (uv-managed, Python 3.12)
  app/         application code (main.py, config.py, db.py, models.py, sync.py)
    importers/   source-agnostic GameImporter interface + Lichess implementation
    routers/     API routes (settings, games, sync)
  alembic/     migrations (0001 = users + seeded user, 0002 = games/import settings/sync state)
  scripts/     export_openapi.py (used by the frontend client generator)
  tests/       pytest
frontend/    React + TypeScript (Vite), Vitest
  src/api/     generated OpenAPI types (schema.d.ts) + typed client
docker-compose.yml   Postgres (`db`) + the API (`api`)
.github/workflows/ci.yml
```

Single-user for now: the baseline migration seeds one user (`id = 1`), and every
user-data table carries a `user_id` (see `UserOwnedMixin` in `backend/app/models.py`).

## Setup on Windows

1. **WSL2**: in an admin PowerShell run `wsl --install`, then reboot.
2. **Docker Desktop**: install it and keep *Settings → General → Use the WSL 2 based engine*
   enabled. Start Docker Desktop and check `docker info` works in a new terminal.
3. **uv** (Python manager): `winget install astral-sh.uv`, then open a new terminal and run
   `uv python install 3.12`.
4. **Node 24+** (`winget install OpenJS.NodeJS`).
5. Install dependencies:

   ```powershell
   Copy-Item .env.example .env    # optional: defaults already match docker-compose
   cd backend;  uv sync;     cd ..
   cd frontend; npm install; cd ..
   ```

If port 5432 or 8000 is already used, change `POSTGRES_PORT` / `API_PORT` in `.env`
(and `DATABASE_URL` to match).

## Running

### Dev mode (Postgres in Docker, API and React native with hot reload)

```powershell
docker compose up -d db

cd backend
uv run alembic upgrade head
uv run uvicorn app.main:app --reload          # http://localhost:8000/docs

cd frontend                                   # second terminal
npm run dev                                   # http://localhost:5173
```

The page should say **"API healthy, DB connected"**. Vite proxies `/api` to
`http://localhost:8000` (override with `VITE_API_PROXY_TARGET`).

### Full-stack mode (Postgres + API in Docker)

```powershell
docker compose up --build     # runs migrations, then serves the API on :8000
cd frontend; npm run dev      # the frontend still runs natively
```

Stop with `docker compose down` (add `-v` to wipe the database volume).

## Importing games

Open the app, set your Lichess username under **Import settings**, then press **Sync**.
Defaults: standard chess only; blitz, rapid and classical (bullet off); rated and casual;
the first sync takes the last 90 days or 200 games, whichever is smaller. Later syncs fetch
only games newer than the last imported one (deduped on source + game id). Games come from
the public Lichess export API, so no token is needed.

## Tests and checks

```powershell
cd backend
uv run pytest            # DB tests need `docker compose up -d db`; they skip if Postgres is down
uv run ruff check . ; uv run ruff format --check .

cd frontend
npm test                 # Vitest
npm run lint
npm run build
```

Tests never hit the network: Lichess is faked from `backend/tests/fixtures/lichess_games.ndjson`
(synthetic, in the API's documented format; regenerate with `generate_lichess_fixture.py`).
Backend tests use a separate `<db>_test` database (created automatically) or
`TEST_DATABASE_URL`. CI sets `REQUIRE_DB=1` so DB tests fail instead of skipping.

## API client generation

The frontend's API types are generated from FastAPI's OpenAPI spec (no server needed):

```powershell
cd frontend
npm run gen:api          # writes openapi.json and src/api/schema.d.ts
```

Run it after changing backend routes/schemas and commit the output; CI fails if it is stale.
Call the API through `api` from `src/api/client.ts` (an `openapi-fetch` client typed by the spec).

## Migrations

```powershell
cd backend
uv run alembic revision --autogenerate -m "describe change"
uv run alembic upgrade head
```
