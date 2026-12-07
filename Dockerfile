# stochastics-plugin: the cloud-compute plugin image (Linux, CPython 3.12, the .NET 10 runtime for RMC.Numerics).
#
# Two build contexts (pynumerics installs from PyPI):
#   .            this repository
#   stochastics  the Stochastics source of one recorded commit, staged by scripts/stage_stochastics.py
#
#   python scripts/stage_stochastics.py --repository <Stochastics checkout> --commit e03c57b2c04710adebc0403f99d7beabe9ff682e
#   docker build --build-context stochastics=build/stochastics-src -t stochastics-plugin .
#   docker run --rm stochastics-plugin --self-check                      # the smoke test
#   docker build ... --target test -t stochastics-plugin-test . && docker run --rm stochastics-plugin-test
#
# Base images are pinned by tag; upgrade them together with constraints/linux-py312.txt (STD-PLG-033).

ARG PYTHON_IMAGE=python:3.12-slim

# --- builder: one virtual environment with every dependency ---------------------------------------------------
FROM ${PYTHON_IMAGE} AS builder
# git fetches cc-py-sdk at its pinned commit; it stays in this stage only.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
COPY constraints/linux-py312.txt /tmp/constraints.txt
COPY --from=stochastics . /tmp/stochastics-src
# The pip cache is a BuildKit cache mount: it speeds rebuilds and never enters an image layer.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -c /tmp/constraints.txt "pynumerics==2.3.0" \
 && pip install -c /tmp/constraints.txt "/tmp/stochastics-src[archive,catalogs,domain,geo,netcdf]"
COPY pyproject.toml README.md LICENSE /tmp/plugin/
COPY src /tmp/plugin/src
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -c /tmp/constraints.txt /tmp/plugin \
 && mkdir -p /opt/stochastics-plugin \
 && cp /tmp/stochastics-src/STOCHASTICS_COMMIT /opt/stochastics-plugin/STOCHASTICS_COMMIT

# --- base: the runtime contents -------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS base
# The .NET runtime the Stochastics image uses (10.0.11, the runtime only); the install script verifies the
# download's hash. libicu (the version the base image's Debian release carries) is its globalization library;
# curl is removed after the install. libexpat1 is the one system library the rasterio wheel's bundled GDAL needs
# (the normal-grid reader of isopercentile normalization, and the domain extra's burning and vectorizing of SLAM
# domains).
ARG DOTNET_RUNTIME_VERSION=10.0.11
ENV DOTNET_ROOT=/usr/share/dotnet \
    DOTNET_NOLOGO=1 \
    DOTNET_CLI_TELEMETRY_OPTOUT=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates libexpat1 \
      "$(apt-cache search --names-only '^libicu[0-9]+$' | cut -d ' ' -f 1 | head -n 1)" \
 && curl -fsSL https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh \
 && bash /tmp/dotnet-install.sh --runtime dotnet --version "$DOTNET_RUNTIME_VERSION" --install-dir "$DOTNET_ROOT" \
 && ln -s "$DOTNET_ROOT/dotnet" /usr/local/bin/dotnet \
 && rm /tmp/dotnet-install.sh \
 && apt-get purge -y curl && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/stochastics-plugin /opt/stochastics-plugin
COPY payloads /opt/stochastics-plugin/payloads

# The plugin needs no root: it writes only below /tmp (work directories, the numba cache) (STD-PLG-032).
RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin stochastics
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
WORKDIR /home/stochastics

# --- test: the plugin test suite in the image ----------------------------------------------------------------
FROM base AS test
COPY --from=builder /tmp/constraints.txt /tmp/constraints.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -c /tmp/constraints.txt pytest==9.1.1 ruff==0.17.1 numpydoc==1.11.0
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY --chown=stochastics:stochastics pyproject.toml /home/stochastics/plugin/pyproject.toml
COPY --chown=stochastics:stochastics tests /home/stochastics/plugin/tests
COPY --chown=stochastics:stochastics payloads /home/stochastics/plugin/payloads
COPY --chown=stochastics:stochastics manifests /home/stochastics/plugin/manifests
COPY --chown=stochastics:stochastics docs /home/stochastics/plugin/docs
COPY --chown=stochastics:stochastics scripts /home/stochastics/plugin/scripts
COPY --chown=stochastics:stochastics src /home/stochastics/plugin/src
COPY --chown=stochastics:stochastics local-loop /home/stochastics/plugin/local-loop
COPY --chown=stochastics:stochastics tools /home/stochastics/plugin/tools
COPY --chown=stochastics:stochastics tutorials /home/stochastics/plugin/tutorials
COPY --chown=stochastics:stochastics constraints /home/stochastics/plugin/constraints
COPY --chown=stochastics:stochastics .github /home/stochastics/plugin/.github
COPY --chown=stochastics:stochastics README.md LICENSE Dockerfile .gitignore CHANGELOG.md CITATION.cff /home/stochastics/plugin/
COPY --chown=stochastics:stochastics CONTRIBUTING.md CODE_OF_CONDUCT.md /home/stochastics/plugin/
USER stochastics
WORKDIR /home/stochastics/plugin
RUN git init -q && git add -A
ENV PY_COLORS=0
CMD ["python", "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"]

# --- runtime: the registered image (the default target) ------------------------------------------------------
FROM base AS runtime
ARG VERSION=unknown
ARG REVISION=unknown
ARG CREATED=unknown
LABEL org.opencontainers.image.title="stochastics-plugin" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.description="The cloud-compute plugin around the Stochastics package" \
      org.opencontainers.image.source="https://github.com/USACE-Cloud-Compute/stochastics-plugin" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.licenses="0BSD"
USER stochastics
ENTRYPOINT ["stochastics-plugin"]
CMD ["run"]
