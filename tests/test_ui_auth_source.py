from types import SimpleNamespace

import pytest
from fastapi import Request

from blockwart.config import Settings
from blockwart.ui.auth import _request_source


@pytest.mark.parametrize(
    ("peer", "trusted", "forwarded", "expected"),
    [
        ("192.0.2.10", "192.0.2.0/24", ["198.51.100.8"], "198.51.100.8"),
        ("2001:db8::1", "2001:db8::/64", [" 2001:db8:1::0002 "], "2001:db8:1::2"),
        ("192.0.2.10", "", ["198.51.100.8"], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.11/32", ["198.51.100.8"], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.10/32,invalid", ["198.51.100.8"], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.10/32", [], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.10/32", ["invalid"], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.10/32", ["198.51.100.8, 203.0.113.9"], "192.0.2.10"),
        ("192.0.2.10", "192.0.2.10/32", ["198.51.100.8", "203.0.113.9"], "192.0.2.10"),
        (None, "192.0.2.10/32", ["198.51.100.8"], "unknown"),
        ("invalid", "192.0.2.10/32", ["198.51.100.8"], "unknown"),
    ],
)
def test_browser_login_source(
    peer: str | None,
    trusted: str,
    forwarded: list[str],
    expected: str,
) -> None:
    settings = Settings.model_construct(auth_trusted_proxy_cidrs=trusted)
    request = Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
            "client": (peer, 443) if peer is not None else None,
            "headers": [(b"x-forwarded-for", value.encode("ascii")) for value in forwarded],
        }
    )

    assert _request_source(request) == expected
