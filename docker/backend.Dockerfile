# syntax=docker/dockerfile:1
# ResearchGPT V2 API (FastAPI + SQLite job queue + Chroma + BGE-M3 on CPU).
# Built from the repository root: docker build -f docker/backend.Dockerfile .
# Qwen runs in Ollama outside this image (on the host, or the optional
# `ollama` compose service). BGE-M3 weights are mounted, not baked in.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# CPU PyTorch first: the default index would pull the multi-GB CUDA build.
RUN python -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.8.0+cpu"

# Runtime dependencies only (base + retrieval + hybrid extras), pinned by the
# same constraints and Transformers versions CI tests with. Installed before
# the source is copied so code changes do not reinstall packages.
COPY pyproject.toml requirements-tested.txt ./
RUN python - <<'EOF' > /tmp/runtime-requirements.txt
import tomllib
project = tomllib.load(open("pyproject.toml", "rb"))["project"]
extras = project["optional-dependencies"]
for requirement in project["dependencies"] + extras["retrieval"] + extras["hybrid"]:
    print(requirement)
EOF
RUN python -m pip install --index-url https://pypi.org/simple --constraint requirements-tested.txt \
        "transformers==4.55.2" "tokenizers==0.21.4" -r /tmp/runtime-requirements.txt \
    && python -m pip check

# Application code. configs/staging_config.yaml holds audited policy defaults
# (e.g. fallthrough_policy) that the evidence gate reads at run time.
COPY api ./api
COPY pipeline ./pipeline
COPY shared ./shared
COPY src ./src
COPY configs ./configs

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/data /home/app/.cache/huggingface \
    && chown -R app:app /app/data /home/app/.cache
USER app

ENV RGPT_JOB_DB=/app/data/jobs.sqlite3 \
    RGPT_EMBEDDING_DEVICE=cpu \
    RGPT_OLLAMA_URL=http://host.docker.internal:11434 \
    HF_HOME=/home/app/.cache/huggingface \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    ANONYMIZED_TELEMETRY=False \
    RGPT_CORS_ORIGINS=""

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import json,urllib.request,sys; sys.exit(json.load(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)).get('status') != 'ok')"

CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
