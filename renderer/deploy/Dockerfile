# Gesta renderer service — the heavy Python rendering engine (matplotlib + cartopy
# + geopandas/shapely/pyproj). This does NOT run on Vercel/Supabase serverless;
# it ships as a container on a process-capable host (Railway, Fly.io, Render,
# Cloud Run, a VM…). See docs/decisions/0018-deployment-topology.md.
#
# Concurrency model: renders are CPU-bound, so parallelism comes from worker
# PROCESSES (gunicorn supervises N uvicorn workers). The OO matplotlib migration
# (no pyplot global state) is what makes this safe.
#
# IMPORTANT: build context is the REPO ROOT (the engine reads registry/ and
# format-spec/ as siblings of renderer/ via __file__.parent.parent.parent), so the
# package is installed editable with the data dirs copied alongside.
#
#   docker build -f renderer/deploy/Dockerfile -t gesta-renderer .
#   docker run -p 8020:8020 -e WEB_CONCURRENCY=4 gesta-renderer

FROM python:3.12-slim

# System libs for the geo stack. Modern shapely/pyproj/pyogrio wheels bundle their
# own GEOS/PROJ/GDAL, but cartopy still dlopen's libgeos at runtime — install the
# runtime libs to be safe across base-image variants.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgeos-c1v5 \
        proj-bin \
        proj-data \
        curl \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/mpl

WORKDIR /app

# Dependencies first (layer cache), then the rest of the engine sources.
# README.md is required: hatchling reads `readme = "README.md"` at build time.
COPY renderer/pyproject.toml renderer/README.md /app/renderer/
COPY renderer/gesta_renderer /app/renderer/gesta_renderer
# Authoritative data read at runtime — must sit as siblings of renderer/.
COPY registry /app/registry
COPY format-spec /app/format-spec

# Editable install: keeps gesta_renderer at /app/renderer/gesta_renderer so the
# package's __file__.parent.parent.parent resolves to /app (where registry/ and
# format-spec/ live).
RUN pip install --upgrade pip && pip install -e "/app/renderer[api,simplify]"

# Warm the matplotlib font cache so the first request isn't slow.
RUN python -c "import matplotlib.figure" || true

EXPOSE 8020

# Bind to $PORT when the platform provides one (Railway/Cloud Run inject it),
# else 8020 for local runs. The healthcheck honors the same port.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD curl -fsS http://localhost:${PORT:-8020}/healthz || exit 1

# WEB_CONCURRENCY = worker processes; total parallel renders = workers.
# --timeout 120: a complex map can take seconds; don't let gunicorn kill it.
# --max-requests recycles workers to bound any slow memory growth.
CMD ["sh", "-c", "gunicorn gesta_renderer.http_api:app \
    --worker-class uvicorn.workers.UvicornWorker \
    --workers ${WEB_CONCURRENCY:-4} \
    --bind 0.0.0.0:${PORT:-8020} \
    --timeout 120 \
    --max-requests 200 --max-requests-jitter 40 \
    --access-logfile -"]
