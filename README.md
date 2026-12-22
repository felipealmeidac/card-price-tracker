# Card Price Tracker

Compare trading-card prices (Magic: The Gathering, Pokémon TCG, Riftbound) across several
sources, keep a wishlist that is re-priced every night, and see price history per source —
all converted to Brazilian reais (BRL).

Search works in **Portuguese or English**: the app matches the same card across sources and
**refuses to match when unsure** instead of showing the wrong price.

## Screenshots

**Price comparison** — every source listed with an explicit status, prices converted to BRL at
the exchange rate shown:

![Price comparison for Lightning Bolt (Magic 2010)](docs/screenshots/comparison.png)

**Search** — Portuguese and English names side by side, one row per printing and finish:

![Search results for Lightning Bolt](docs/screenshots/search.png)

**Wishlist** — tracked cards across games with their most recently collected price, re-collected
nightly:

![Wishlist with a Pokémon and a Magic card](docs/screenshots/wishlist.png)

<sub>Interface in Brazilian Portuguese. Prices are live data from 2026-12-22.</sub>

## Features

- **Card search** in PT/EN across catalog sources (Scryfall, pokemontcg.io, RiftScribe).
- **Price comparison** showing every source with an explicit status (ok, unavailable, blocked).
- **Currency conversion** to BRL with a cached exchange rate and a validity marker.
- **Wishlist** with immediate collection on add, a persistent queue and a daily run at 03:00.
- **Price history** with a series per source and period statistics.
- **Polite scraping**: one shared HTTP client with a persisted per-provider rate limiter,
  robots.txt compliance (fail closed for scraped sites) and temporary blocking after HTTP 403.

## Architecture

```
frontend/  React 19 + Vite + TypeScript ──HTTP──▶  backend/  FastAPI
           TanStack Query, Zod, Recharts                     ├─ sources/   one contract, auto-registered
                                                             ├─ matching/  cross-source card matching
                                                             ├─ http/      rate limiter + robots.txt
                                                             ├─ collector/ queue, scheduler, worker
                                                             ├─ services/  search, comparison, FX, history
                                                             └─ db/        SQLAlchemy 2 async + SQLite
```

- Every source implements one contract (`app/sources/base.py`) and is registered automatically.
- All outbound traffic goes through a single HTTP client, so rate limits and robots.txt rules
  cannot be bypassed by a new source.
- The collector runs inside the API process (APScheduler), keeping the app portable.
- The API contract is published in `backend/openapi.json` and checked by a test.

## Stack

| Layer | Tools |
|---|---|
| Back end | Python 3.13, FastAPI, SQLAlchemy 2 (async, aiosqlite), Alembic, APScheduler, httpx, selectolax, structlog, pydantic-settings |
| Front end | React 19, Vite, TypeScript, TanStack Query, Zod, Recharts |
| Quality | pytest, respx, mypy, ruff · Vitest, Testing Library · Playwright (E2E) |

Dependencies are pinned to exact versions, and no package released less than 7 days before
adoption is used (a supply-chain cooldown rule).

## Running locally

**Back end** (Python 3.13):

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate   ·   Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:criar_app --factory --port 8000
```

**Front end** (Node.js 22+):

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173
```

Configuration is read from environment variables with the `CPT_` prefix
(e.g. `CPT_DATABASE_URL`, `CPT_API_PORT`); see `backend/app/config.py`.
The front end calls `http://localhost:8000` by default (`VITE_API_BASE_URL` overrides it).

## Tests

```bash
# back end
cd backend && pytest && ruff check . && mypy

# front end
cd frontend && npm run typecheck && npm test
npm run test:e2e   # Playwright, needs browsers installed
```

Current status: 264 back-end tests and 70 front-end tests passing.

## License

[MIT](LICENSE)
