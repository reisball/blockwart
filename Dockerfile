FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

# Trixie removed emSign G3. Also distrust the withdrawn C1/C3, not G1.
# Rebuild both the bundle and OpenSSL's hashed directory (docs/container-trust.md).
RUN sed -i -e '/^mozilla\/emSign_Root_CA_-_C1\.crt$/s/^/!/' \
           -e '/^mozilla\/emSign_ECC_Root_CA_-_C3\.crt$/s/^/!/' /etc/ca-certificates.conf \
    && update-ca-certificates --fresh

# ensurepip's pip adds its own old certifi to system trust. Bootstrap a fixed
# installer by wheel hash before allowing dependency resolution against an index.
RUN python -m pip install --no-cache-dir --disable-pip-version-check --no-index --no-deps \
    "pip @ https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl#sha256=5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"

ARG BLOCKWART_BUILD_REVISION=unknown

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3
ENV BLOCKWART_BUILD_REVISION=${BLOCKWART_BUILD_REVISION}

WORKDIR /app

COPY pyproject.toml README.md ./
COPY requirements/runtime.txt ./requirements/runtime.txt
COPY alembic.ini ./alembic.ini
COPY docs ./docs
COPY seeds ./seeds
COPY src ./src

RUN python -m pip install --no-cache-dir --constraint requirements/runtime.txt .

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=8s --start-period=10s --retries=3 \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/health/ready', timeout=7).read()"

CMD ["blockwart-start"]
