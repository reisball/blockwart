"""Documented endpoint pairs of a *target* service, never proxy configuration.

Only the catalog's separately authorized incoming exposes edges can suggest a
proxy. Neither those edges nor an endpoint's exposure imply a forwarding rule.
"""

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from blockwart.domain.interfaces import endpoint_url_fingerprint, normalize_interface_data
from blockwart.domain.security import looks_like_secret

MAX_PUBLICATIONS = 100
MAX_PUBLICATION_PATH = 512
PUBLICATION_TLS = frozenset({"terminate", "passthrough", "off"})
PUBLICATION_AUTH = frozenset({"none", "proxy", "backend"})
PUBLICATION_ENDPOINTS = ("public_endpoint_id", "backend_endpoint_id")
PUBLICATION_PATHS = ("match_path", "rewrite_path")
PUBLICATION_KEYS = frozenset((*PUBLICATION_ENDPOINTS, *PUBLICATION_PATHS, "tls", "auth"))
_PATH = re.compile(r"/(?:[A-Za-z0-9._~-]+/)*[A-Za-z0-9._~-]*")


def valid_publication_path(value: str) -> bool:
    """Plain absolute paths, not URLs, query strings, templates or credentials."""
    return (
        len(value) <= MAX_PUBLICATION_PATH
        and _PATH.fullmatch(value) is not None
        and not {".", ".."}.intersection(value.split("/"))
        and not looks_like_secret(value)
    )


def publication_endpoints(data: Mapping[str, Any]) -> dict[str, int]:
    """Map unambiguous canonical IDs to *declared* slots, including proposals.

    Never promote access URLs. Use the interface normalizer's order and ID
    allocation, skipping shadowed declarations without shifting later slots.
    An ID is only a proposal until stored on that exact endpoint.
    """
    raw = data.get("endpoints")
    if not isinstance(raw, list) or not raw:
        return {}
    try:
        normalized = normalize_interface_data({"endpoints": raw}, kind="service").data
    except (ValueError, TypeError):
        return {}
    urls = [endpoint_url_fingerprint(endpoint) for endpoint in raw]
    url_counts = Counter(urls)
    stored = Counter(endpoint.get("id") for endpoint in raw)
    # The normalizer retains the first declaration of each non-empty URL.
    seen = set()
    slots = []
    for i, url in enumerate(urls):
        if url and url in seen:
            continue
        seen.add(url)
        slots.append(i)
    result = {}
    for i, endpoint in zip(slots, normalized["endpoints"], strict=True):
        key = endpoint["id"]
        if urls[i] and url_counts[urls[i]] > 1:
            continue
        # Even shadowed rows must not claim a proposed ID or duplicate a stored one.
        if stored[key] > 1 or (stored[key] and raw[i].get("id") != key):
            continue
        # A legacy bare address may contain userinfo or a query. Do not copy
        # it into a generated ID; URL hostnames have already been parsed.
        if not stored[key] and any(c in endpoint.get("host", "") for c in "@?#"):
            continue
        if not looks_like_secret(key):
            result[key] = i
    return result


def publication_violation(data: Mapping[str, Any]) -> tuple[str, str] | None:
    """Check links and route uniqueness after the registry's field validation."""
    if not data.get("publications"):
        return None
    slots = publication_endpoints(data)
    seen = set()
    for i, rule in enumerate(data["publications"]):
        path = f"data.publications[{i}]"
        for field in PUBLICATION_ENDPOINTS:
            key = rule[field]
            if key not in slots or data["endpoints"][slots[key]].get("id") != key:
                return f"{path}.{field}", "must name a unique stored endpoint ID of this service"
        if rule["public_endpoint_id"] == rule["backend_endpoint_id"]:
            return f"{path}.backend_endpoint_id", "must differ from the public endpoint"
        for field in PUBLICATION_PATHS:
            if field in rule and not valid_publication_path(rule[field]):
                return f"{path}.{field}", "must be a plain absolute path"
        route = (rule["public_endpoint_id"], rule.get("match_path"))
        if route in seen:
            return f"{path}.public_endpoint_id", "repeats a public endpoint and match path"
        seen.add(route)
    return None


def read_publications(data: Mapping[str, Any]) -> tuple[dict[str, str], ...]:
    """Read detached rules from stored target service data; invalid sets yield none."""
    # The registry imports the postcondition above. Reuse its exact field
    # declarations at read time instead of restating a second shape contract.
    from blockwart.domain.object_schema import SERVICE_PUBLICATION_FIELDS, validate_fields

    if not isinstance(data, Mapping) or not data.get("publications"):
        return ()
    try:
        validate_fields(data, SERVICE_PUBLICATION_FIELDS)
        if publication_violation(data):
            return ()
    except (TypeError, ValueError):
        return ()
    return tuple(dict(rule) for rule in data["publications"])
