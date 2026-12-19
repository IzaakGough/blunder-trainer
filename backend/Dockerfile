FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS base

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
WORKDIR /app

# Install deps first for layer caching.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev


# Analysis worker: the app plus a pinned official Stockfish build (sf_19, "universal"
# binaries pick the best CPU code path at runtime). Checksums pin the exact release assets.
FROM base AS worker
ARG TARGETARCH
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86-64; sum=9defc0d4e55d49c65a6d042f3e571a39fcea499ade6dbe741b53b8c65e03611f ;; \
      arm64) arch=arm64;  sum=fe26cfd1d9db4c8af3d21e24d9ff34cacb31c1f940085a7583da11796f2bac01 ;; \
      *) echo "no Stockfish build for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    url="https://github.com/official-stockfish/Stockfish/releases/download/sf_19/stockfish-linux-${arch}-universal.tar.gz"; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/tmp/sf.tgz')" "$url"; \
    echo "${sum}  /tmp/sf.tgz" | sha256sum -c -; \
    tar xzf /tmp/sf.tgz -C /tmp "stockfish/stockfish-linux-${arch}-universal"; \
    install -m 0755 "/tmp/stockfish/stockfish-linux-${arch}-universal" /usr/local/bin/stockfish; \
    rm -rf /tmp/sf.tgz /tmp/stockfish; \
    echo quit | stockfish | head -n 1
COPY . .
CMD ["python", "-m", "app.worker"]


# API (last stage, so a plain `docker build` gives the API image).
FROM base AS api
COPY . .
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
