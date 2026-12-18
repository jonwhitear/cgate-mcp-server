# syntax=docker/dockerfile:1
# Keep PYTHON_VERSION in step with .python-version (3.14 is the documented fallback).
ARG PYTHON_VERSION=3.15

FROM python:${PYTHON_VERSION}-slim AS build
ENV UV_COMPILE_BYTECODE=0 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.14.0
WORKDIR /app
# Dependencies first, so source changes do not invalidate this layer.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:${PYTHON_VERSION}-slim
ARG VERSION=dev
LABEL org.opencontainers.image.title="cbus-mcp" \
      org.opencontainers.image.description="MCP server for C-Bus home automation via a C-Gate server" \
      org.opencontainers.image.source="https://github.com/jonwhitear/cgate-mcp-server" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"
# Works as any UID with a read-only root filesystem: nothing is owned by or written to by a
# specific user. Bytecode is not written, HOME is a tmpfs-friendly path.
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
COPY --from=build /app/.venv /opt/venv
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
