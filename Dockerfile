# OntoPoc in one image: the built page and the service on one port (8767, loopback inside the container; a proxy in the
# same network namespace, such as the Caddy service in deploy/demo, is what the outside world reaches).
FROM node:22-slim AS page
WORKDIR /page
COPY landing-page/package.json landing-page/package-lock.json ./
RUN npm ci --no-audit --no-fund --loglevel=error
COPY landing-page/ ./
RUN npm run build --silent

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 ontopoc
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir '.[sources]'
# Python steps in pipelines (A6) only when built with --build-arg PYTHON_STEP=1: the pinned wasmtime by its hashes and the pinned CPython WASI build, checked by
# sha256, into /opt/ontopoc-python. Without it the image runs without them and the step says it is unavailable. The public demo never runs it either way.
ARG PYTHON_STEP=
COPY requirements/python-step.txt ./requirements/python-step.txt
RUN if [ -n "$PYTHON_STEP" ]; then pip install --no-cache-dir --require-hashes -r requirements/python-step.txt \
      && ONTOPOC_PYTHON_RUNTIME=/opt/ontopoc-python python -m ontology_poc_generator.pipeline_python install; fi
ENV ONTOPOC_PYTHON_RUNTIME=/opt/ontopoc-python
COPY docs/pilot/ ./docs/pilot/
COPY --from=page /page/dist/client ./page
COPY deploy/demo/entrypoint.sh /usr/local/bin/ontopoc-entrypoint
RUN chmod 755 /usr/local/bin/ontopoc-entrypoint && mkdir -p /data && chown ontopoc /data
USER ontopoc
VOLUME /data
ENV ONTOPOC_DATA_DIR=/data ONTOPOC_PORT=8767
ENTRYPOINT ["ontopoc-entrypoint"]
