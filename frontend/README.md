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

## What the starter does

- Shows whether the API is reachable (`GET /api/health`).
- Starts a job (`POST /api/jobs`) for an arXiv ID or DOI, with an optional
  PDF upload and a retrieval-mode choice.
- Polls `GET /api/jobs/{job_id}` every 2 s until the job is COMPLETE, PARTIAL
  or FAILED, then lists each extracted field with its status and evidence
  quote.
