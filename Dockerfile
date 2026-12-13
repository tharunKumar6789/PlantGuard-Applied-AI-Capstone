# PlantGuard API image (M8 phase F). STATUS: VERIFIED 2026-12-13 — built from a clean clone and run on Docker Desktop
# 29.10.1 (linux/amd64); results of the 11 checks in docs/m8_deployment_guide.md section 11.
#
# The image holds code and dependencies only. It contains NO generated data, NO runtime databases, NO .env and NO
# API key: the data are mounted read-only at run time, the state is a separate volume, the key is an environment
# variable given at start (see docker-compose.yml).
#
# The application finds configs/, prompts/, data/ and runtime/ relative to its source tree (PROJECT_ROOT is derived
# from the location of src/capstone/), so the code runs from /app/src via PYTHONPATH rather than as an installed
# wheel.

# The dependency lock was resolved on CPython 3.13.14 (Windows). The tag must exist and should be pinned by digest
# once verified.
ARG PYTHON_VERSION=3.13.14
FROM python:${PYTHON_VERSION}-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    PLANTGUARD_STATE_DIR=/var/lib/plantguard/state \
    PLANTGUARD_API_LOOKUPS=local

WORKDIR /app

# Dependencies first (cached layer). Exactly the existing pins; pywin32 is skipped on Linux by its marker.
# --only-binary: no compilation inside the image; a package without a Linux wheel for CPython 3.13 fails the build
# loudly instead of being compiled (the slim image has no compiler).
COPY requirements-lock.txt ./
RUN python -m pip install --only-binary=:all: -r requirements-lock.txt

# Application code and the files it reads relative to the project root.
COPY pyproject.toml ./
COPY configs/ ./configs/
COPY prompts/ ./prompts/
COPY src/ ./src/

# Non-root user; it owns only the state folder. Mount points for the read-only data are created empty.
RUN groupadd --system --gid 10001 plantguard \
 && useradd --system --uid 10001 --gid plantguard --home-dir /nonexistent --shell /usr/sbin/nologin plantguard \
 && mkdir -p /var/lib/plantguard/state \
             /app/data/plantguard/mock_api /app/data/processed/plantguard \
             /app/runtime/mock_api /app/runtime/memory /app/evaluation/reports/m8_final \
 && chown plantguard:plantguard /var/lib/plantguard/state

USER plantguard
VOLUME ["/var/lib/plantguard/state"]
EXPOSE 8000

# /health answers 200 only when every required check passes (state folder, mock tables, corpus, configuration,
# action database, sequence counter); urlopen raises on 503, so the probe fails.
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=8).status == 200 else 1)"]

# One worker: workflow operations are serialised inside one process and circuit-breaker state is per process.
CMD ["python", "-m", "uvicorn", "capstone.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
