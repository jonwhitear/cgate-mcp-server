# syntax=docker/dockerfile:1
# Alpine keeps the image small and carries far fewer OS packages (so far fewer CVEs) than the
# Debian slim image. Keep PYTHON_VERSION in step with .python-version (3.14 is the fallback).
ARG PYTHON_VERSION=3.15

FROM python:${PYTHON_VERSION}-alpine AS build
ENV UV_COMPILE_BYTECODE=0 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.14.0
WORKDIR /app
# Dependencies first, so source changes do not invalidate this layer.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:${PYTHON_VERSION}-alpine
ARG VERSION=dev
LABEL org.opencontainers.image.title="cbus-mcp" \
      org.opencontainers.image.description="MCP server for C-Bus home automation via a C-Gate server" \
      org.opencontainers.image.source="https://github.com/jonwhitear/cgate-mcp-server" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"
# Pick up patched Alpine packages, and drop pip/setuptools/wheel: nothing installs at runtime.
RUN apk upgrade --no-cache \
 && pip uninstall -y pip setuptools wheel >/dev/null 2>&1 || true
# Works as any UID with a read-only root filesystem: nothing is owned by or written by a
# specific user. Starts as 10001; if a runtime forces root, the server drops privileges itself
# (CBUS_MCP_UID / CBUS_MCP_GID) before doing anything else.
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
COPY --from=build /app/.venv /opt/venv
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["python", "-m", "cbus_mcp"]
