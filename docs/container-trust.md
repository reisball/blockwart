# Application image: emSign trust policy

Release checks and monitoring probes use `ssl.create_default_context()`.
Changing the Python dependency lock alone does not change this system trust
store, or the copy of certifi vendored by pip.

## Base-image evidence (2026-12-20, issue #330)

The Docker Official Image indexes for `python:3.12-slim` identify these
Linux/amd64 builds. These are registry and package metadata, not TLS
handshake results.

- **Previous:** [3.12.13-slim-trixie index](https://github.com/docker-library/repo-info/blob/a83d52e1fd0a91f84b2af32dde712da77e77e87e/repos/python/remote/3.12-slim.md)
  `sha256:9d3abd9fc11d06998ccdbdd93b4dd49b5ad7d67fcbbc11c016eb0eb2c2194891`,
  amd64 manifest `sha256:866411c135b507754efdf2fda51484be4d3d7d5173ed53cd083106132e710904`.
  Its image ID `sha256:e1054bc5a9f2ddbdd6d0247997c45f2201a4e9b4c6f824b247064a558e877070`
  matches the [archived package inventory](https://github.com/docker-library/repo-info/blob/65e5f1eacb168415fbec39e74653c3850b4b4473/repos/python/local/3.12-slim.md):
  `ca-certificates=20250419`, before Debian removed G3. This corroborates the
  [previous layer inspection](https://github.com/reisball/blockwart/issues/330).
- **Replacement:** [3.12.16-slim-trixie index](https://github.com/docker-library/repo-info/blob/ce41cf67e013744daa9ca405412db7b68cfc0c10/repos/python/remote/3.12-slim.md)
  `sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`,
  amd64 manifest `sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd`.
  [Trixie's CA update](https://metadata.ftp-master.debian.org/changelogs/main/c/ca-certificates/ca-certificates_20250419+deb13u1_changelog)
  blocks G3, but the [package](https://packages.debian.org/trixie/all/ca-certificates/filelist)
  still ships C1, C3 and G1. The Dockerfile explicitly disables the
  [withdrawn C1 and C3](https://bugzilla.mozilla.org/show_bug.cgi?id=2083709)
  and regenerates the bundle and hashed directory. G1 stays enabled under
  this Debian policy; do not re-add it if a future base distrusts it.
  Reassess the check when updating the base.

[CPython 3.12.16](https://github.com/python/cpython/blob/v3.12.16/Lib/ensurepip/__init__.py)
bundles pip 25.0.1, which [adds its own certifi roots](https://github.com/pypa/pip/blob/25.0.1/src/pip/_internal/cli/index_command.py)
to system trust. Following the [Python security guidance](https://discuss.python.org/t/109576),
the build first installs a [hash-pinned pip wheel](https://pypi.org/pypi/pip/26.3.1/json)
without index or dependency resolution. Its [vendored certifi](https://github.com/pypa/pip/blob/26.3.1/src/pip/_vendor/vendor.txt)
is 2026.10.23. This updates the active installer, not the embedded ensurepip
wheel used to seed new virtual environments or the development lock.

## Offline verification

The [container smoke](ci.md#contract-proof) runs the following check on the
built application image. To reproduce the comparison using locally cached
images only, set `IMAGE` to the built tag or to `python@sha256:…` with the
previous index above:

```bash
docker run --pull=never --rm -i --network none --entrypoint python "$IMAGE" - \
  < scripts/ci/container_trust.py
```

Record the reported versions and trust sets. Expect failure on the old base
(G3 still trusted) and only G1 among the four emSign roots on the **built**
image. The check compares DER fingerprints in Python's unmodified default
context, the OpenSSL hashed directory (normally loaded lazily), and pip's
own bundle. It makes no network requests and does not probe a live service.
