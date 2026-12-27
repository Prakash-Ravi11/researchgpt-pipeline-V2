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
- **Search and compare** (`#find`): a topic, a year range, the number of papers
  (1-20) and a retrieval strategy. One click calls
  `POST /api/projects/{id}/compare`, which picks relevance-ranked base papers
  (open full text preferred) and queues a `comparison_v1` extraction for each.
  The picked papers are listed with their relevance score and whether full text
  is likely available.
- **Progress** (`#progress`): a progress bar, counts by status and a per-paper
  status table. It polls every 3 s while any job is queued or running.
- **Comparison table** (`#review`): one row per paper and the 9 agreed columns:
  journal details (DOI, year, citation), problem statement, objective, research
  gap, methodology, features (focused), results and discussion, limitations
  and future scope. Cells show verified verbatim quotations. Empty cells say
  why: "no verified evidence", "not extracted for this run" (a field missing
  from that run's field set) or "not extracted" (the paper was never read).
  Click a cell to open the evidence panel, grouped by underlying field, with
  verification state, quote, page, section, chunk ID and offsets.
- **Download** the review as Word (landscape comparison table plus evidence)
  or Markdown.
