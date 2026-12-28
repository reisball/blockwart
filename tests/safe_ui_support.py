"""In-memory Safe for isolated human UI tests (including the opt-in browser flow)."""

from fastapi import HTTPException

from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.credential_safe import Bao


def seed_safe(session, object_id):
    upsert_object(session, CatalogObjectIn(
        id=object_id, kind="credential_reference", label="Safe entry",
        data={"schema_version": 1, "provider": "safe", "reference": {},
              "secret_value_stored": False},
    ))


def fake_safe(monkeypatch, versions):
    calls = []

    def request(self, method, path, body=None):
        calls.append((method, path))
        if "/metadata/" in path:
            return {"data": {"current_version": len(versions),
                             "versions": {str(i + 1): {} for i in range(len(versions))}}}
        if method == "POST":
            self.before_mutation()
            if body["options"]["cas"] != len(versions):
                raise HTTPException(409, "Safe version conflict or invalid operation")
            versions.append(body["data"])
            return {"data": {"version": len(versions)}}
        version = int(path.split("=")[1]) if "=" in path else len(versions)
        if not 1 <= version <= len(versions):
            raise HTTPException(404, "Safe version not found")
        return {"data": {"data": versions[version - 1], "metadata": {"version": version}}}

    monkeypatch.setattr(Bao, "__init__", lambda self, settings: None)
    monkeypatch.setattr(Bao, "request", request)
    return calls
