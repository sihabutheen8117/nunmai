FROM python:3.13.15-slim-bookworm@sha256:0f16c5d35fe6464ee471792ab3bb9116f911b65b3fbf10120c98d2bdc6332f48

LABEL org.opencontainers.image.title="Nunmai durable batch-scoring worker" \
      org.opencontainers.image.version="1.0.0-py313" \
      org.opencontainers.image.source="https://github.com/nunmai/nunmai" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    BENTOML_DO_NOT_TRACK=true \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2 \
    OPENBLAS_NUM_THREADS=2 \
    PYTHONPATH=/opt/nunmai/apps/api:/opt/nunmai/apps/worker/dagster_batch:/opt/nunmai/packages/python \
    TMPDIR=/tmp/nunmai

RUN groupadd --system --gid 10001 nunmai \
    && useradd --system --uid 10001 --gid nunmai --home-dir /nonexistent nunmai \
    && mkdir -p /opt/nunmai /tmp/nunmai \
    && chown -R nunmai:nunmai /opt/nunmai /tmp/nunmai

COPY apps/worker/dagster_batch/requirements.lock /opt/nunmai/requirements.lock

RUN python -m pip install --no-cache-dir --only-binary=:all: \
        --require-hashes -r /opt/nunmai/requirements.lock \
    && python -m pip check \
    && python -c "import importlib.metadata as m; import autogluon.tabular, bentoml, dagster, psycopg, pyarrow; assert m.version('autogluon.tabular') == '1.6.1'; assert m.version('bentoml') == '1.4.39'; assert m.version('dagster') == '1.13.15'; assert m.version('psycopg') == '3.3.4'" \
    && python -m pip uninstall --yes setuptools wheel \
    && python -m pip uninstall --yes pip \
    && python -c "import importlib.util as u; assert u.find_spec('pip') is None; assert u.find_spec('setuptools') is None; assert u.find_spec('wheel') is None"

RUN ln -s /usr/local/lib/python3.13/site-packages/scikit_learn.libs/libgomp-e985bcbb.so.1.0.0 /usr/local/lib/libgomp.so.1 \
    && LD_LIBRARY_PATH=/usr/local/lib python -c "import lightgbm; assert lightgbm.__version__ == '4.7.0'"

ENV LD_LIBRARY_PATH=/usr/local/lib

COPY --chown=nunmai:nunmai packages/python/nunmai_contracts /opt/nunmai/packages/python/nunmai_contracts
COPY --chown=nunmai:nunmai packages/python/nunmai_adapters /opt/nunmai/packages/python/nunmai_adapters
COPY --chown=nunmai:nunmai apps/api/nunmai_api /opt/nunmai/apps/api/nunmai_api
COPY --chown=nunmai:nunmai apps/worker/dagster_batch/nunmai_batch_worker /opt/nunmai/apps/worker/dagster_batch/nunmai_batch_worker
COPY --chown=nunmai:nunmai apps/worker/dagster_batch/acceptance_fixture.py /opt/nunmai/apps/worker/dagster_batch/acceptance_fixture.py
COPY --chown=nunmai:nunmai apps/worker/dagster_batch/durable_acceptance_fixture.py /opt/nunmai/apps/worker/dagster_batch/durable_acceptance_fixture.py

USER 10001:10001
WORKDIR /opt/nunmai
EXPOSE 4000

HEALTHCHECK --interval=10s --timeout=3s --retries=12 \
    CMD ["dagster", "api", "grpc-health-check", "--port", "4000"]

CMD ["dagster", "code-server", "start", "--host", "0.0.0.0", "--port", "4000", "--module-name", "nunmai_batch_worker.definitions"]
