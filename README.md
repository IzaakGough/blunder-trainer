# blunder-trainer

Personal puzzle trainer built from your own chess blunders (FastAPI + python-chess + Stockfish + React).

## Layout

```
backend/     FastAPI + SQLAlchemy 2.0 + Alembic (uv-managed, Python 3.12)
  app/         application code (main.py, config.py, db.py, models.py, sync.py)
    importers/   source-agnostic GameImporter interface + Lichess implementation
    routers/     API routes (settings, games, sync, analysis progress)
    engine.py    reusable Stockfish/UCI wrapper (python-chess)
    jobs.py      Postgres job queue (analysis_jobs, FOR UPDATE SKIP LOCKED)
    analysis.py  per-ply game analysis -> ply_analyses
    worker.py    analysis worker process (`python -m app.worker`)
    detector.py  pure, versioned puzzle detector (analysis rows in -> puzzle candidates out)
    dedup.py     puzzle dedup key (normalised position + best move)
    puzzles.py   stores detector output in `puzzles` + occurrences; detect.py = re-run command
    lines.py     verified multi-move solution lines (engine, offline) + backfill command
    training.py  trainer: next-puzzle selection, pre-move position, attempt recording
    stats.py     stats page aggregations (blunders per game from analysis, practice stats)
  alembic/     migrations (0001 = users + seeded user, 0002 = games/import settings/sync state,
               0003 = analysis_jobs + ply_analyses, 0004 = puzzles, 0005 = puzzle_attempts,
               0006 = FSRS state + grades, 0007 = puzzle lines + attempts' had_alternative,
               0008 = puzzle reports, 0009 = puzzle dedup + occurrences,
               0010 = attempt mode (session/practice) + retirement threshold)
  scripts/     export_openapi.py (used by the frontend client generator)
  tests/       pytest
frontend/    React + TypeScript (Vite), Vitest
  src/api/     generated OpenAPI types (schema.d.ts) + typed client
  src/train/   pure solve-state logic (solve.ts) and formatting helpers, Vitest-tested
docker-compose.yml   Postgres (`db`), the API (`api`) and the Stockfish worker (`worker`)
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

### Full-stack mode (Postgres + API + analysis worker in Docker)

```powershell
docker compose up --build     # runs migrations, serves the API on :8000, starts the worker
cd frontend; npm run dev      # the frontend still runs natively
```

In dev mode, run just the worker in Docker next to the native API (after
`uv run alembic upgrade head`): `docker compose up --build worker`.

Stop with `docker compose down` (add `-v` to wipe the database volume).

## Importing games

Open the app, set your Lichess username under **Import settings**, then press **Sync**.
Defaults: standard chess only; blitz, rapid and classical (bullet off); rated and casual;
the first sync takes the last 90 days or 200 games, whichever is smaller. Later syncs fetch
only games newer than the last imported one (deduped on source + game id). Games come from
the public Lichess export API, so no token is needed.

**Auto-sync:** opening the app syncs in the background if the last sync is older than
`AUTO_SYNC_STALE_MINUTES` (default 10); the page stays usable and the list refreshes when
it finishes. Syncs hold a per-user/source Postgres advisory lock, so a second concurrent
sync or backfill (another tab, the button during auto-sync) gets HTTP 409 instead of running.

**Import older games** (backfill) fetches up to `BACKFILL_BATCH_SIZE` (default 200) games
older than the oldest stored one (or than the initial window if none are stored), with the
same filters, and queues their analysis. It says whether more history likely remains (the
batch was full); click again for the next batch. It doesn't move the incremental-sync
watermark. There is no scheduled sync (that needs an always-on server).

## Game analysis

Every newly imported game gets a row in `analysis_jobs` (same transaction as the import).
The worker (`python -m app.worker`, the `worker` Compose service, which bundles a pinned
Stockfish 19) claims jobs with `SELECT ... FOR UPDATE SKIP LOCKED`, so you can run several
(`docker compose up --scale worker=2`). It analyses every position of the game once with
multipv and stores one `ply_analyses` row per ply (both sides): FEN before the move, the
move (UCI + SAN), eval before/after, depth, top lines with PVs, and the mover's clock.

Evals are **from White's point of view**; exactly one of `*_cp` / `*_mate` is set
(`mate > 0` White mates, `mate < 0` Black mates, `mate = 0` checkmate on the board).

While working, a worker heartbeats its job. If it dies, the job's lease expires
(`JOB_LEASE_SECONDS`, default 300) and it is re-queued, or marked failed after
`JOB_MAX_ATTEMPTS` (3). Errors are stored on the job; the games page shows
"N / M analysed", per-game status, and a **Retry failed** button.

Engine settings (env vars or `.env`): `ENGINE_DEPTH` (18, max 20), `ENGINE_MULTIPV` (3),
`ENGINE_THREADS` (4), `ENGINE_HASH_MB` (256). To run the worker natively, point
`STOCKFISH_PATH` at a Stockfish binary, or unpack the official release into `.stockfish/`
at the repo root (git-ignored), then `cd backend; uv run python -m app.worker`.

## Puzzle detection

After a game's analysis is stored, the worker runs the puzzle detector on it
(`app/detector.py`: a pure function of the stored analysis, no engine or DB). For each of
**my** moves it converts evals to win% (Lichess's formula; mate = 100/0, from my POV) and
makes a puzzle when:

- my move lost >= 20 win% vs the engine's best move,
- the best move beats the 2nd-best line by >= 15 win% (a unique answer),
- the game wasn't already decided (my win% within 10..90),
- it's past ply 8, and I had >= 10s on the clock (when known).

Type: **missed opportunity** if the opponent's previous move cost them >= 20 win% and my
reply didn't punish it (then "already decided" is judged before *their* mistake, so "they
hung a piece and I didn't take it" counts); otherwise **blunder**. If both apply it's a
missed opportunity. Thresholds live in `DetectorConfig`; change them (or the rules) and bump
`DETECTOR_VERSION`, then re-run over everything (no Stockfish needed):

```powershell
cd backend
uv run python -m app.detect --all          # or --game 12 34
```

Review the output on the hidden page **http://localhost:5173/review**.

### Repeat mistakes (dedup)

The same mistake in different games is **one puzzle** (`app/dedup.py`): the key is the
position (board, side to move, castling rights, the en passant square only if an en passant
capture is legal; move counters ignored, via python-chess) plus the best move. Each game
(and ply) where I made it is a row in `puzzle_occurrences` (my move there and its win%).
The puzzle's own game/ply/played move/position are those of the **most recently played**
occurrence (so the caption and "you played X" show the freshest instance of the mistake).

Re-runs keep puzzle ids stable: an occurrence the detector no longer finds is removed, and a
puzzle is deleted only when its last occurrence goes. A **new** occurrence (a game + ply not
seen before) in a game played **after my first attempt** at the puzzle is a repeat mistake:
the puzzle becomes due now (if not already overdue) with one more lapse, and goes to the top
of the review queue until I review it. The occurrence row records it (`caused_lapse`,
`created_at`), so the schedule is still rebuildable (`app.training.rebuild_srs`: attempts +
lapses through `app.srs.replay`). Re-runs never lapse again, and backfilled older games
just add an occurrence. Untrained puzzles made in more games come first among new puzzles.

## Puzzle lines (multi-move solutions)

Puzzles teach the whole tactic, not just the first move. Right after detection the worker
builds a **verified line** for each new puzzle with the engine (`app/lines.py`), so
solving needs no engine at all:

- Start with the detector's best move, then follow the engine: re-analyse each of **my**
  positions (multipv 4, configured depth) and keep my move only if it's clearly the only
  good one (best line's win% >= 2nd line's + 15, the detector's `unique_gap`; a mating line
  is unique only if the 2nd line doesn't also mate; a move that mates on the spot is always
  fine). The first move that isn't unique ends the line (before the reply leading to it).
  Opponent replies are the engine's best move in the position after mine (re-analysed, not
  the original PV).
- Stop after my move when it mates, at 4 of my moves, or when the advantage is **cashed
  in**: after the opponent's best reply I'm up >= 200cp of material vs the puzzle start,
  that reply is neither a capture nor a check, and I'm still >= 70% to win.
- At each of my moves, other multipv moves that still give me >= 70% win (about +2.3
  pawns) are stored as **also winning** alternatives.

Stored on the puzzle as `line` (`[{uci, san, alternatives}]`, my move first, ending on my
move) with `line_version` (`LINE_VERSION` in `app/lines.py`; bump it when the rules change).
A detector re-run keeps the line while the puzzle's position and best move are unchanged.
When idle, the worker backfills lines for older puzzles one at a time; to do it in one go
(needs Stockfish, see above):

```powershell
cd backend
uv run python -m app.lines --all            # puzzles without a current line
uv run python -m app.lines --all --force    # regenerate everything
uv run python -m app.lines --game 12 34
```

Puzzles without a line yet are solved as a single move (`best_move_uci`).

## Training

Open **Train** (`/train`) in the nav. Each puzzle starts on the position *before* the
opponent's last move, which is then animated in (the pre-move FEN is the previous ply's
`ply_analyses.fen_before`, looked up when serving the puzzle, not stored on it). The board is
oriented to my colour and the caption only says "vs. opponent · time control · when", never
the puzzle type. Drag a move: the best move, or any move that mates, is correct; any other
legal move is a fail; **Show solution** reveals it and also counts as a fail. Promotions
auto-pick the solution's piece if it's the same move, else a queen.

With a verified line, after each correct move the opponent's stored reply is played
automatically (after a short pause) and I continue. At any step: the line's move or any
mating move is correct (a mate ends the puzzle); a stored "also winning" move gets
*"Good move, but there's a better one. Try again."* (not a fail; the piece goes back, and
the attempt is stored with `had_alternative = true`, so a correct solve is graded Hard); anything
else fails. **Show solution** plays the whole line on the board.

After the attempt a panel shows the best move, what I played in the game with the win%
swing, red (played) and green (best) arrows, the puzzle type, and a link to the move on
Lichess. For a repeat mistake it says **"You've missed this N times"** and links each game at
that move (`miss_count` / `occurrences` in the puzzle API). Keys: **← / →** step through the position before the opponent's move, the puzzle and
(once finished) the engine line; **Enter** loads the next puzzle.

Each attempt is stored in `puzzle_attempts` (result `correct` / `failed` / `revealed`, time
taken in ms) via `POST /api/puzzles/{id}/attempts`. Attempts are `ON DELETE CASCADE` from
`puzzles`: when a detector re-run drops a puzzle, its history goes too (kept puzzles keep their
ids, so their history survives). `GET /api/train/next?exclude={id}` serves unattempted
puzzles first (newest game first), then a random one other than the one just shown; the
selection lives in `app.training.select_next_puzzle` so a spaced-repetition session can
replace it.

**Free practice** (the *Free practice* button on the Train page, any time, or on the
session-done screen) keeps serving puzzles from `GET /api/train/practice?exclude={id}`: any
trainable puzzle, chosen at random but weighted towards weak ones (lapses, fails in the last
30 days; `app.training.practice_weight`), never the one just shown. Its attempts are stored
with `mode = 'practice'` (graded, for stats) but never change the schedule, don't count as
introducing a new puzzle or as a review done today, and are ignored when a schedule is
rebuilt (`app.training.rebuild_srs`).

**Retirement:** once a puzzle's current interval (`due - last_review`) exceeds
`retire_after_days` (training settings, default 120) it is **learned**: it leaves the daily
session and free practice, and the Train page shows the learned count. Lowering the setting
retires more puzzles immediately; raising it brings them back.

## Stats

**Stats** (`/stats`) answers "is training reducing my mistakes?" from one endpoint,
`GET /api/stats` (`app/stats.py`; aggregation on the backend). Weeks and days are local to
the training-settings timezone; weeks start on Monday.

- **Practice tiles:** puzzles solved (distinct puzzles with a correct attempt), accuracy
  (attempts solved first try / all attempts), streak (consecutive local days with at least
  one attempt, up to today or yesterday), reviews due today, learned (retired) and total
  puzzles. Session and free-practice attempts both count. Reported puzzles are left out of
  everything except the streak.
- **Blunders per game by week** (the headline chart) comes from game analysis, not puzzles:
  a blunder is one of my moves that lost at least the detector's `min_drop` (20) win% vs the
  engine's best move (`app.detector.is_blunder`, same win% formula and threshold as the
  detector, without its puzzle-only filters such as the opening skip or the clock). Only
  games whose analysis job is `done` count. Weeks without games are gaps; the tooltip and
  data table give each week's games count so small samples are visible.
- **Breakdowns** (blunders per analysed game) by game phase, time control and my colour.
  Phase of a move: **opening** = ply <= 20; otherwise **endgame** if the position has no
  queens or at most 26 points of non-pawn material on the board (both sides; N/B 3, R 5,
  Q 9, e.g. queen + minor piece each); otherwise **middlegame**.
- **Repeat mistakes by week:** occurrences that lapsed an already-trained puzzle
  (`puzzle_occurrences.caused_lapse`), by the week the game was played, from the week of my
  first attempt to now.

Charts are hand-rolled SVG (no chart library): hover or focus + arrow keys for the
tooltip, and a data table under each chart.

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

The real-Stockfish integration test (`tests/test_stockfish.py`) skips if no binary is found
(`STOCKFISH_PATH`, `stockfish` on PATH, or `.stockfish/`); CI installs Stockfish and requires it.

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
