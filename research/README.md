# Research record

This folder holds the project's experiment reports, saved evidence and review
material. It is a historical record. The running service, its configuration
and the test suite live outside it, in `api/`, `pipeline/`, `shared/`, `src/`,
`configs/` and `tests/`. Current working documents, such as the architecture,
contracts, testing guide, environment setup, blockers, decisions and progress
log, stay in [`docs/`](../docs/).

| Folder | Contents |
| --- | --- |
| [`reports/`](reports/) | Dated sprint, recovery, accuracy, evaluation, audit and Kaggle reports |
| [`evidence/`](evidence/) | Saved JSON from executed test runs, fixture evaluations, model smoke runs and package checks |
| [`annotations/`](annotations/) | Unreviewed annotation proposals, the review queue and the selected-tuple review |
| [`examples/`](examples/) | Controlled example API responses produced from fixtures, not from live model runs |

## Moved paths

These files moved here from `docs/` on 2026-12-10. File contents were not
changed, except that relative Markdown links were updated so they still
resolve. Older text still refers to the original paths. This applies to
`docs/PROGRESS.md`, the reports themselves, the saved evidence JSON and the
committed Kaggle notebooks. Read those references with this table.

| Original path | Current path |
| --- | --- |
| `docs/<NAME>.md` (the 16 reports listed in `reports/`) | `research/reports/<NAME>.md` |
| `docs/evidence/` | `research/evidence/` |
| `docs/annotations/` | `research/annotations/` |
| `docs/examples/` | `research/examples/` |

`docs/SOURCE_MANIFEST.json` stays in `docs/`, because the inference package
exporters include it by that path.
