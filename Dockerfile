# The API image: `docker compose up` builds it and starts it next to the database.
FROM python:3.12-slim

# uv comes from its official image, at the version the build requirement in pyproject.toml names.
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Layer 1: the dependencies. It changes only when pyproject.toml or uv.lock change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Layer 2: the project, installed from /app/src (the default of `uv sync`). The rules in data/anac are
# found from the location of the source files, so the install must not move them to site-packages.
COPY src ./src
COPY data ./data
COPY README.md LICENSE ./
RUN uv sync --locked --no-dev

RUN useradd --system --no-create-home --uid 10001 layover
USER layover

EXPOSE 8000

# The bootstrap is idempotent, so it runs on every start; `exec` lets uvicorn receive the stop signal.
# A host that chooses the port (Vercel) says which one in PORT; everywhere else it is 8000.
# No access log and no proxy headers: the visitor's IP must not reach the logs, and the only header
# believed about it is the one in LAYOVER_CLIENT_IP_HEADER.
CMD ["sh", "-c", "python -m layover.bootstrap && exec uvicorn --factory layover.api.app:app_from_env --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --no-proxy-headers"]
