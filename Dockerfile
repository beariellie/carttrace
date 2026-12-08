# One locked, non-root image for both the API and the Streamlit UI (spec §9).
# Base images are pinned by digest; bump them deliberately.
FROM ghcr.io/astral-sh/uv:0.10.8@sha256:88234bc9e09c2b2f6d176a3daf411419eb0370d450a08129257410de9cfafd2a AS uv

FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first, so source edits reuse the cached layer.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-default-groups --group ui --no-install-project
COPY src ./src
RUN uv sync --locked --no-default-groups --group ui --no-editable

FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN useradd --system --uid 10001 --home-dir /tmp --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# The corpus, plus the repository files its project definitions cite, which load_corpus checks.
COPY kb ./kb
COPY TECH_SPEC.md ./
COPY docs ./docs
COPY migrations ./migrations
COPY scripts ./scripts
COPY ui ./ui
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    APP_MODE=fixture \
    KB_DIR=/app/kb
USER app
EXPOSE 8000 8501
CMD ["uvicorn", "--factory", "investigator.api:create_app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
