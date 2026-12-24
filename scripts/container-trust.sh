#!/bin/sh
set -eu

# Trixie removed emSign G3. Also distrust the withdrawn C1/C3, not G1.
# Rebuild both the bundle and OpenSSL's hashed directory (docs/container-trust.md).
sed -i -e '/^mozilla\/emSign_Root_CA_-_C1\.crt$/s/^/!/' \
           -e '/^mozilla\/emSign_ECC_Root_CA_-_C3\.crt$/s/^/!/' /etc/ca-certificates.conf
update-ca-certificates --fresh

# ensurepip's pip adds its own old certifi to system trust. Bootstrap a fixed
# installer by wheel hash before allowing dependency resolution against an index.
python -m pip install --no-cache-dir --disable-pip-version-check --no-index --no-deps \
    "pip @ https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl#sha256=5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
