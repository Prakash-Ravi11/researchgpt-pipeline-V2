# Research record

This folder holds the project's experiments: Kaggle runners and notebooks,
experiment and smoke-test scripts, experiment configurations, and the reports,
saved evidence and review material they produced. The running service, its
configuration and the test suite stay outside, in `api/`, `pipeline/`,
`shared/`, `src/`, `configs/` and `tests/`. Current working documents, such as
the architecture, contracts, testing guide, environment setup, blockers,
decisions and progress log, stay in [`docs/`](../docs/).

| Folder | Contents |
| --- | --- |
| [`kaggle/`](kaggle/) | Private Kaggle runners, bootstrap, environment checks, runtime profiles, requirements and notebooks |
| [`scripts/`](scripts/) | Experiment, evaluation, smoke-test, packaging, recovery and diagnostic scripts |
| [`configs/`](configs/) | Experiment configurations: the frozen accuracy-evaluation protocol and the six-paper Level 2 corpus |
| [`reports/`](reports/) | Dated sprint, recovery, accuracy, evaluation, audit and Kaggle reports |
| [`evidence/`](evidence/) | Saved JSON from executed test runs, fixture evaluations, model smoke runs and package checks |
| [`annotations/`](annotations/) | Unreviewed annotation proposals, the review queue and the selected-tuple review |
| [`examples/`](examples/) | Controlled example API responses produced from fixtures, not from live model runs |

`research` is a Python package. Run scripts from the repository root:

```powershell
python -m research.scripts.six_paper --help
python -m research.scripts.evaluate --output outputs/fixture_evaluation.json
```

## Moved paths

These paths moved on 2026-12-10. Reports, evidence, annotations, examples and
notebooks were not edited, except that relative Markdown links were updated so
they still resolve. Code changed only where imports and paths had to follow
the move. Older text still refers to the original paths. This applies to
`docs/PROGRESS.md`, the reports, the saved evidence JSON and the committed
notebooks. Read those references with this table.

| Original path | Current path |
| --- | --- |
| `docs/<NAME>.md` (the 16 reports listed in `reports/`) | `research/reports/<NAME>.md` |
| `docs/evidence/`, `docs/annotations/`, `docs/examples/` | `research/evidence/`, `research/annotations/`, `research/examples/` |
| `kaggle/`, module `kaggle.<name>` | `research/kaggle/`, module `research.kaggle.<name>` |
| `scripts/`, module `scripts.<name>` | `research/scripts/`, module `research.scripts.<name>` |
| `configs/accuracy_eval_v1.json`, `configs/six_paper_level2.json` | `research/configs/` |

Two files stay where they were because other code reads them by path:
`configs/staging_config.yaml`, read by `src/evidence`, and
`docs/SOURCE_MANIFEST.json`, included in exported code packages.

Kaggle code packages exported before this move (v2-v4) still use the old
top-level `kaggle/` layout. See the note in [`kaggle/README.md`](kaggle/README.md).
