"""Write deploy/kaggle/ollama_batch.ipynb from run_batch.py.

    python -m deploy.kaggle.build_notebook

tests/test_kaggle_offload.py fails if the committed notebook is out of date.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "ollama_batch.ipynb"
# The Ollama version the app's local runs were checked with; Kaggle installs the same.
OLLAMA_VERSION = "0.40.22"

INTRO = """# ResearchGPT: run Qwen on a Kaggle GPU

Answers the model requests of the papers that ResearchGPT prepared on your computer.

**Before you run:**
1. *Settings > Accelerator*: **GPU T4 x2** (or P100). *Settings > Internet*: **on** (needs a phone-verified Kaggle account).
2. *Add Input > Upload*: the `rgpt-kaggle-batch-<project>.json` file from the app's **Progress** tab.
   Keep the dataset **private**; it contains text from the papers.

Then *Run All*. Downloading the model takes a few minutes the first time in a session.

**Afterwards:** download `rgpt-kaggle-results-<project>.json` from the *Output* panel
(`/kaggle/working`), open the app's **Progress** tab and choose **Import Kaggle results**.
Stop the session when you are done to save GPU quota.

If the session stops part-way, the results file keeps every paper finished so far: download
and import it, and the remaining papers stay waiting for the next batch.
"""

SETUP = f"""# Install Ollama (pinned to the version the app was checked with) and start it.
OLLAMA_VERSION = "{OLLAMA_VERSION}"

import os, subprocess, time, urllib.request

subprocess.run("apt-get -qq update >/dev/null 2>&1; apt-get -qq install -y zstd pciutils lshw >/dev/null 2>&1", shell=True)
subprocess.run(f"curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION={{OLLAMA_VERSION}} sh", shell=True, check=True)

log = open("/tmp/ollama.log", "w")
server = subprocess.Popen(["ollama", "serve"], stdout=log, stderr=subprocess.STDOUT,
                          env={{**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}})
for _ in range(120):
    try:
        print("Ollama", urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=2).read().decode())
        break
    except Exception:
        time.sleep(1)
else:
    print(open("/tmp/ollama.log").read()[-3000:])
    raise SystemExit("Ollama did not start")
subprocess.run(["nvidia-smi"])
"""

OUTRO = """Download the results file from the *Output* panel and import it in the app's
**Progress** tab. The app checks each answer's quotes against the paper on your
computer; nothing here marks a cell as verified."""


def _cell(kind: str, text: str) -> dict:
    lines = text.splitlines(keepends=True)
    cell = {"cell_type": kind, "metadata": {}, "source": lines}
    if kind == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


def notebook() -> dict:
    runner = (HERE / "run_batch.py").read_text(encoding="utf-8")
    return {"cells": [_cell("markdown", INTRO), _cell("code", SETUP),
                      _cell("code", "# Answer the batch (deploy/kaggle/run_batch.py).\n" + runner),
                      _cell("markdown", OUTRO)],
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"},
                         "kaggle": {"accelerator": "gpu", "isInternetEnabled": True}},
            "nbformat": 4, "nbformat_minor": 5}


def render() -> str:
    return json.dumps(notebook(), indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    NOTEBOOK.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {NOTEBOOK}", file=sys.stderr)
