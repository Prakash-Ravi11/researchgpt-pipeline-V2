"""Answer a ResearchGPT Kaggle batch with Ollama. Runs inside the Kaggle notebook.

Standard library only. Reads the batch file the app's Progress tab downloads
(format rgpt-kaggle-batch-v1), sends each saved request to the local Ollama
server exactly as saved, and writes every answer, unchanged, to a results file
(format rgpt-kaggle-results-v1) that the app imports. The app checks quotes;
nothing here interprets the answers.

The results file is rewritten after every paper, so a session that stops
part-way keeps what was finished; running the notebook again with the old
results file still in /kaggle/working (same session) skips the papers already answered.
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import time
import urllib.request

BATCH_FORMAT = "rgpt-kaggle-batch-v1"
RESULTS_FORMAT = "rgpt-kaggle-results-v1"


def find_batch(root: str = "/kaggle/input") -> tuple[str, dict]:
    """The one batch file under root (Kaggle mounts uploaded inputs there)."""
    found = []
    for path in sorted(glob.glob(os.path.join(root, "**", "*.json"), recursive=True)):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("format") == BATCH_FORMAT:
            found.append((path, data))
    if not found:
        raise SystemExit(f"No ResearchGPT batch file under {root}. Add it with Add Input > Upload.")
    if len(found) > 1:
        raise SystemExit("More than one batch file; keep only the newest:\n" + "\n".join(p for p, _ in found))
    return found[0]


def _post(base_url: str, path: str, body: dict, timeout: float) -> dict:
    request = urllib.request.Request(base_url + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _get(base_url: str, path: str, timeout: float = 30) -> dict:
    with urllib.request.urlopen(base_url + path, timeout=timeout) as response:
        return json.load(response)


def gpu_name() -> str | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return out.splitlines()[0] if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def _write(path: str, document: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(document, f, ensure_ascii=False)
    os.replace(tmp, path)


def run(batch: dict, out_path: str, base_url: str = "http://127.0.0.1:11434",
        timeout: float = 3600, log=print) -> dict:
    """Answer every item of the batch; returns the results document."""
    if batch.get("format") != BATCH_FORMAT:
        raise SystemExit("not a ResearchGPT batch file")
    items = batch["items"]
    done = {}
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as f:
            earlier = json.load(f)
        if earlier.get("format") == RESULTS_FORMAT and earlier.get("project_id") == batch["project_id"]:
            done = {r["job_id"]: r for r in earlier["results"] if r.get("response") is not None}
    runner = {"ollama_version": _get(base_url, "/api/version").get("version"), "gpu": gpu_name(),
              "platform": "kaggle" if os.path.isdir("/kaggle") else "other"}
    document = {"format": RESULTS_FORMAT, "project_id": batch["project_id"], "runner": runner,
                "results": list(done.values())}
    for model in sorted({item["request"]["model"] for item in items}):
        log(f"Downloading {model} (only the first time) ...")
        _post(base_url, "/api/pull", {"model": model, "stream": False}, timeout)
    checked_gpu = False
    for number, item in enumerate(items, 1):
        if item["job_id"] in done:
            log(f"[{number}/{len(items)}] {item['job_id'][:8]} already answered")
            continue
        started = time.time()
        entry = {"job_id": item["job_id"], "request_sha256": item["request_sha256"]}
        try:
            entry["response"] = _post(base_url, "/api/chat", item["request"], timeout)
            outcome = entry["response"].get("done_reason", "done")
        except Exception as exc:  # recorded per paper; the app leaves that paper waiting
            entry["error"] = f"{type(exc).__name__}: {exc}"[:500]
            outcome = "error"
        entry["seconds"] = round(time.time() - started, 1)
        document["results"] = [r for r in document["results"] if r["job_id"] != item["job_id"]] + [entry]
        _write(out_path, document)
        log(f"[{number}/{len(items)}] {item['job_id'][:8]} {outcome} in {entry['seconds']} s")
        if not checked_gpu and "response" in entry:
            checked_gpu = True
            loaded = _get(base_url, "/api/ps").get("models", [])
            if loaded and all(not m.get("size_vram") for m in loaded):
                log("WARNING: the model is running on the CPU, not the GPU. "
                    "Check Settings > Accelerator is a GPU, then restart the session.")
    answered = sum(1 for r in document["results"] if r.get("response") is not None)
    log(f"Done: {answered} of {len(items)} answered. Results file: {out_path}")
    return document


def main() -> None:
    path, batch = find_batch()
    print(f"Batch: {path} ({len(batch['items'])} papers, project {batch['project_id']!r})")
    safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in batch["project_id"]) or "project"
    run(batch, f"/kaggle/working/rgpt-kaggle-results-{safe}.json")


if __name__ == "__main__":
    main()
