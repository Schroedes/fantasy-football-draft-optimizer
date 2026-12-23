FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache
COPY src ./src
RUN uv sync --frozen --no-dev --no-cache

COPY docker-entrypoint.sh /
# The app stores its database at data/ffdo.db relative to where it starts, and
# Home Assistant keeps /data across restarts and updates.
WORKDIR /
EXPOSE 8000
CMD ["/bin/sh", "/docker-entrypoint.sh"]
