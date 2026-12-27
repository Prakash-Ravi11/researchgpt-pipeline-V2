# Run Qwen on a free Kaggle GPU

The slow step of a paper is the Qwen call: about 15 minutes per paper on a
laptop CPU. With the Kaggle runner, the app prepares each paper on your
computer, Qwen answers on Kaggle's free GPU, and the answers are verified on
your computer as usual.

| Step | Where | What happens |
| --- | --- | --- |
| 1. Search and compare with **Run Qwen on: Kaggle GPU** | App | Each paper is downloaded, parsed, indexed and its passages chosen. It stops before the model call and waits (`WAITING_KAGGLE`), with the exact Ollama request saved. |
| 2. **Download the Kaggle batch** (Progress tab) | App | One JSON file with the saved requests of every waiting paper in the project. |
| 3. Run the notebook | Kaggle | `deploy/kaggle/ollama_batch.ipynb` installs Ollama (same version as the app was checked with), runs `qwen2.5:7b` and sends each saved request unchanged. |
| 4. **Import Kaggle results** (Progress tab) | App | Each answered paper runs again on your computer with its answer in place of the model call, then quotes are verified against the paper. |

## On Kaggle

1. Kaggle > Create > New Notebook > File > Import Notebook: choose
   `deploy/kaggle/ollama_batch.ipynb` from this repository.
2. Settings: **Accelerator** GPU T4 x2 (or P100), **Internet** on (needs a
   phone-verified account).
3. Add Input > Upload: the `rgpt-kaggle-batch-<project>.json` file. Keep the
   dataset **private**: it contains text from the papers.
4. Run All. Each paper prints a line such as `[3/10] 1a2b3c4d stop in 95.2 s`.
   A warning appears if Qwen runs on the CPU instead of the GPU.
5. Download `rgpt-kaggle-results-<project>.json` from the Output panel
   (`/kaggle/working`), then stop the session to save GPU quota.

Kaggle gives about 30 GPU hours a week, and a session runs at most 12 hours.

## What the app checks on import

- The file belongs to this project and each answer names a paper that is waiting.
- The answer is for the request that was saved (its SHA-256 matches).
- When the paper runs again, it must build the identical request; otherwise it
  fails with `RemoteRequestChanged` instead of using the answer.
- Quotes are verified on your computer with the paper's own text, as in a
  local run. Kaggle never marks anything as verified.

An answer that failed on Kaggle, or is missing, leaves its paper waiting: run
the notebook again with a new batch. **Cancel not started** in the Progress tab
also cancels papers waiting for Kaggle.

Each imported paper records the runner in its trace
(`trace.extraction_runner`: `kaggle`, the request SHA-256, Ollama version, GPU
name and model seconds). Qwen on a GPU may word answers slightly differently
from Qwen on a CPU, so Kaggle runs are not mixed with the CPU research baseline.

## Privacy

Paper text and prompts go to Kaggle (Google). Use a private dataset and do not
share the notebook's output. Your API keys and the app's database stay on your
computer; the batch contains only the saved model requests.

## Changing the notebook

The notebook is generated from `deploy/kaggle/run_batch.py`:

```
python -m deploy.kaggle.build_notebook
```

`tests/test_kaggle_offload.py` fails if the committed notebook is out of date.
