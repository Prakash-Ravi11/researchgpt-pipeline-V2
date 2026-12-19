# ResearchGPT frontend

React + TypeScript + Vite. It talks to the FastAPI backend only over HTTP.

## Run in development

```sh
# terminal 1, repo root: the API on port 8000
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000

# terminal 2, this folder: the app on http://localhost:5173
npm ci
npm run dev
```

The Vite dev server proxies `/api` and `/health` to `VITE_BACKEND_URL`
(default `http://127.0.0.1:8000`), so the browser sees one origin. For a build
served from a different origin than the API, set `VITE_API_BASE_URL` and add
that origin to the backend's `RGPT_CORS_ORIGINS`. See `.env.example`.

## API types

`openapi.json` is the backend contract, exported from FastAPI.
`src/api/schema.d.ts` is generated from it. Both files are committed. After a
backend API change:

```sh
python -m api.openapi_export frontend/openapi.json   # repo root
npm run gen:api                                       # this folder
```

`tests/test_openapi_contract.py` fails while `openapi.json` is stale, and the
TypeScript build fails if the app no longer matches the types.
`openapi-typescript` runs through pinned `npx`, because it needs TypeScript 5
and the app uses TypeScript 7.

## Checks

```sh
npm run build   # tsc -b type check, then vite build
npm run lint    # oxlint
```

## Features

- **Projects:** pick an existing project (`GET /api/projects`) or name a new
  one. The current project is remembered in `localStorage`.
- **Find papers** (`#find`): a topic, a year range, a paper limit (1-20, the
  backend maximum) and a retrieval strategy. Search runs discovery
  (`POST /api/papers/discover`); tick papers to queue one job each.
- **Progress** (`#progress`): a progress bar, counts by status and a per-paper
  status table. It polls the review endpoint every 3 s while any job is queued
  or running.
- **Review table** (`#review`): papers × the 10 extracted fields. Cells show
  verified verbatim quotations; "no verified evidence" means extraction ran and
  nothing passed the evidence gate, and "not extracted" means the paper was
  never read. Click a cell to open the evidence panel, with verification state,
  abstain reason, quote, page, section, chunk ID and character offsets.
- **Download** the review as Word or Markdown
  (`GET /api/projects/{id}/review/download`).
