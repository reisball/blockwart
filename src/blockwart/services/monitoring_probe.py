"""The built-in bounded HTTP(S) health probe.

This adapter is the only place in Blockwart that opens an outbound connection
on behalf of catalog data, so every SSRF control lives here:

- the target is already resolved by the domain; this module never scans a URL,
  port, or path, and never follows a redirect;
- DNS is resolved once, **every** returned address is validated against the
  deny-by-default policy, and one validated address is pinned for the socket.
  The hostname is never resolved a second time, so a rebinding answer cannot
  replace the validated target between check and connect;
- the pinned address is used for the connection while the original hostname
  supplies the ``Host`` header and the TLS SNI plus certificate validation, so
  pinning does not weaken transport authentication;
- no credential, cookie, authorization header, or proxy environment variable is
  attached, and no response body is kept;
- connect and total time, response size, and header count are bounded, and the
  caller only ever receives one stable, redacted error code.

Only the standard library is used. A general HTTP client would reintroduce
redirect following, proxy environment handling, and connection reuse across
hosts, all of which this contract forbids.
"""

from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import ip_address
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic
from typing import TYPE_CHECKING

from blockwart.domain.monitoring import MonitoringObservation
from blockwart.domain.monitoring_policy import IPAddress, pin_address

if TYPE_CHECKING:
    from blockwart.services.monitoring_registry import ProviderCheckRequest

_PROVIDER = "builtin_http"
_USER_AGENT = "Blockwart-Healthcheck/1"
_MAX_HEADERS = 64
_MAX_HEADER_BYTES = 32768
_RESOLVER_WORKERS = 4
_RESOLVER_QUEUE_SIZE = 64


class _ResolverBusy(TimeoutError):
    """No local slot; retain timeout compatibility for other resolver clients."""


@dataclass(slots=True)
class _ResolverTask:
    host: str
    port: int
    result: Queue[tuple[bool, object]]
    cancelled: Event


_RESOLVER_QUEUE: Queue[_ResolverTask] = Queue(maxsize=_RESOLVER_QUEUE_SIZE)
_RESOLVER_START_LOCK = Lock()
_RESOLVER_STARTED = False


def probe_http_target(request: ProviderCheckRequest) -> MonitoringObservation:
    """Run one bounded, unauthenticated GET and normalize the outcome."""

    checked_at = datetime.now(UTC)
    target = request.target
    if target is None:
        # Missing or ambiguous configuration is a diagnostic, never a claim
        # that the service is down.
        return MonitoringObservation(
            provider=_PROVIDER,
            state="check_error",
            checked_at=checked_at,
            error_code="invalid_target",
        )

    limits = request.limits
    reason = limits.policy.check_destination(
        scheme=target.scheme, port=target.port, hostname=target.host
    )
    if reason is not None:
        return _denied(checked_at)

    # Exact rules use an absolute DNS lookup, not resolver search suffixes.
    # Keep the canonical target hostname unchanged for HTTP Host and TLS.
    dns_name = target.host
    if limits.policy.allows_hostname(target.host, target.port):
        dns_name += "."

    started = monotonic()
    try:
        addresses = _resolve(
            dns_name,
            target.port,
            timeout=min(
                limits.connect_timeout_ms / 1000,
                limits.total_timeout_ms / 1000,
            ),
        )
    except _ResolverBusy:
        return MonitoringObservation(
            provider=_PROVIDER,
            state="check_error",
            checked_at=checked_at,
            latency_ms=_elapsed_ms(started),
            error_code="probe_failed",
        )
    except TimeoutError:
        return MonitoringObservation(
            provider=_PROVIDER,
            state="down",
            checked_at=checked_at,
            latency_ms=_elapsed_ms(started),
            error_code="timeout",
        )
    except OSError:
        return MonitoringObservation(
            provider=_PROVIDER,
            state="down",
            checked_at=checked_at,
            latency_ms=_elapsed_ms(started),
            error_code="dns_failed",
        )

    reason = limits.policy.check_target(
        scheme=target.scheme,
        port=target.port,
        addresses=addresses,
        hostname=target.host,
    )
    if reason is not None:
        return _denied(checked_at)

    pinned = pin_address(addresses)
    if pinned is None:
        return _denied(checked_at)

    remaining_total = limits.total_timeout_ms / 1000 - (monotonic() - started)
    if remaining_total <= 0:
        return MonitoringObservation(
            provider=_PROVIDER,
            state="down",
            checked_at=checked_at,
            latency_ms=_elapsed_ms(started),
            error_code="timeout",
        )
    try:
        status = _request_status(
            scheme=target.scheme,
            hostname=target.host,
            pinned=pinned,
            port=target.port,
            path=target.path,
            connect_timeout=limits.connect_timeout_ms / 1000,
            total_timeout=remaining_total,
            max_response_bytes=limits.max_response_bytes,
        )
    except _ProbeFailure as failure:
        return MonitoringObservation(
            provider=_PROVIDER,
            state=failure.state,
            checked_at=checked_at,
            latency_ms=_elapsed_ms(started),
            error_code=failure.error_code,
        )

    latency_ms = _elapsed_ms(started)
    state, error_code = _classify(status)
    return MonitoringObservation(
        provider=_PROVIDER,
        state=state,
        checked_at=checked_at,
        http_status=status,
        latency_ms=latency_ms,
        error_code=error_code,
    )


class _ProbeFailure(Exception):
    def __init__(self, state: str, error_code: str) -> None:
        super().__init__(error_code)
        self.state = state
        self.error_code = error_code


def _resolve(host: str, port: int, *, timeout: float) -> list[IPAddress]:
    """Resolve one hostname to every address it currently answers with."""

    if timeout <= 0:
        raise TimeoutError("resolver deadline exceeded")
    try:
        return [ip_address(host)]
    except ValueError:
        pass
    _ensure_resolver_workers()
    result: Queue[tuple[bool, object]] = Queue(maxsize=1)
    task = _ResolverTask(host=host, port=port, result=result, cancelled=Event())
    try:
        _RESOLVER_QUEUE.put_nowait(task)
    except Full as exc:
        raise _ResolverBusy("resolver capacity unavailable") from exc
    try:
        succeeded, payload = result.get(timeout=timeout)
    except Empty as exc:
        task.cancelled.set()
        raise TimeoutError("resolver deadline exceeded") from exc
    if not succeeded or not isinstance(payload, list):
        raise OSError("name resolution failed")
    infos = payload
    resolved: list[IPAddress] = []
    for info in infos:
        candidate = info[4][0]
        try:
            address = ip_address(candidate)
        except ValueError:
            continue
        if address not in resolved:
            resolved.append(address)
    return resolved


def _ensure_resolver_workers() -> None:
    global _RESOLVER_STARTED

    if _RESOLVER_STARTED:
        return
    with _RESOLVER_START_LOCK:
        if _RESOLVER_STARTED:
            return
        for index in range(_RESOLVER_WORKERS):
            Thread(
                target=_resolver_worker,
                name=f"blockwart-monitoring-resolver-{index + 1}",
                daemon=True,
            ).start()
        _RESOLVER_STARTED = True


def _resolver_worker() -> None:
    while True:
        task = _RESOLVER_QUEUE.get()
        try:
            if task.cancelled.is_set():
                continue
            try:
                infos = socket.getaddrinfo(
                    task.host,
                    task.port,
                    proto=socket.IPPROTO_TCP,
                )
            except OSError:
                outcome: tuple[bool, object] = (False, None)
            else:
                outcome = (True, infos)
            if not task.cancelled.is_set():
                try:
                    task.result.put_nowait(outcome)
                except Full:
                    pass
        finally:
            _RESOLVER_QUEUE.task_done()


def _request_status(
    *,
    scheme: str,
    hostname: str,
    pinned: IPAddress,
    port: int,
    path: str,
    connect_timeout: float,
    total_timeout: float,
    max_response_bytes: int,
) -> int:
    deadline = monotonic() + total_timeout
    sock: socket.socket | None = None
    try:
        try:
            sock = socket.create_connection(
                (str(pinned), port),
                timeout=min(connect_timeout, _remaining(deadline)),
            )
        except TimeoutError as exc:
            raise _ProbeFailure("down", "timeout") from exc
        except OSError as exc:
            raise _ProbeFailure("down", "connect_failed") from exc

        if scheme == "https":
            context = ssl.create_default_context()
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            try:
                sock.settimeout(_remaining(deadline))
                # server_hostname keeps SNI and certificate validation bound to
                # the catalog hostname even though the socket is pinned to a
                # validated address.
                sock = context.wrap_socket(sock, server_hostname=hostname)
            except ssl.SSLError as exc:
                raise _ProbeFailure("down", "tls_failed") from exc
            except TimeoutError as exc:
                raise _ProbeFailure("down", "timeout") from exc
            except OSError as exc:
                raise _ProbeFailure("down", "connect_failed") from exc

        request = (
            f"GET {path or '/'} HTTP/1.1\r\n"
            f"Host: {_host_header(hostname, port, scheme)}\r\n"
            f"User-Agent: {_USER_AGENT}\r\n"
            "Accept: */*\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        try:
            _send_all(sock, request, deadline)
            status, headers = _read_response_headers(sock, deadline)
        except TimeoutError as exc:
            raise _ProbeFailure("down", "timeout") from exc
        except ssl.SSLError as exc:
            raise _ProbeFailure("down", "tls_failed") from exc
        except OSError as exc:
            raise _ProbeFailure("down", "connect_failed") from exc

        declared = next(
            (value for name, value in headers if name.casefold() == "content-length"),
            None,
        )
        if declared is not None and declared.isdigit() and int(declared) > max_response_bytes:
            raise _ProbeFailure("check_error", "response_too_large")
        # Health is decided entirely by the status. The response body is never
        # read, allocated, inspected, logged, or stored; zero bytes is the
        # strictest possible body limit for data the product does not need.
        return status
    finally:
        if sock is not None:
            sock.close()


def _request_status_and_body(
    *,
    scheme: str,
    hostname: str,
    pinned: IPAddress,
    port: int,
    path: str,
    connect_timeout: float,
    total_timeout: float,
    max_response_bytes: int,
    authorization: str | None = None,
    deadline: float | None = None,
) -> tuple[int, bytes]:
    """Like ``_request_status`` but also reads a bounded response body.

    Used by adapters that need the response payload (for example the Gatus
    pull adapter, which parses the statuses JSON). Every SSRF and size control
    from ``_request_status`` applies identically; the body is read only up to
    ``max_response_bytes`` and never logged or persisted.
    """
    request_deadline = monotonic() + total_timeout if deadline is None else deadline
    sock: socket.socket | None = None
    try:
        try:
            sock = socket.create_connection(
                (str(pinned), port),
                timeout=min(connect_timeout, _remaining(request_deadline)),
            )
        except TimeoutError as exc:
            raise _ProbeFailure("down", "timeout") from exc
        except OSError as exc:
            raise _ProbeFailure("down", "connect_failed") from exc

        if scheme == "https":
            context = ssl.create_default_context()
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            try:
                sock.settimeout(_remaining(request_deadline))
                sock = context.wrap_socket(sock, server_hostname=hostname)
            except ssl.SSLError as exc:
                raise _ProbeFailure("down", "tls_failed") from exc
            except TimeoutError as exc:
                raise _ProbeFailure("down", "timeout") from exc
            except OSError as exc:
                raise _ProbeFailure("down", "connect_failed") from exc

        auth_line = f"Authorization: {authorization}\r\n" if authorization else ""
        request = (
            f"GET {path or '/'} HTTP/1.1\r\n"
            f"Host: {_host_header(hostname, port, scheme)}\r\n"
            f"User-Agent: {_USER_AGENT}\r\n"
            f"{auth_line}"
            "Accept: application/json\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        try:
            _send_all(sock, request, request_deadline)
            status, headers = _read_response_headers(sock, request_deadline)
        except TimeoutError as exc:
            raise _ProbeFailure("down", "timeout") from exc
        except ssl.SSLError as exc:
            raise _ProbeFailure("down", "tls_failed") from exc
        except OSError as exc:
            raise _ProbeFailure("down", "connect_failed") from exc

        try:
            body = _read_bounded_body(
                sock, max_response_bytes, request_deadline, status=status, headers=headers
            )
        except TimeoutError as exc:
            raise _ProbeFailure("down", "timeout") from exc
        except OSError as exc:
            raise _ProbeFailure("down", "connect_failed") from exc
        return status, body
    finally:
        if sock is not None:
            sock.close()


def _declared_body_length(headers: list[tuple[str, str]], max_bytes: int) -> int | None:
    # Repeated Content-Length values only define a length when they agree.
    values = {
        item.strip()
        for name, value in headers
        if name.casefold() == "content-length"
        for item in value.split(",")
    }
    if not values:
        return None
    value = values.pop()
    if values or not value.isascii() or not value.isdecimal():
        raise _ProbeFailure("check_error", "probe_failed")
    # Reject oversized declarations before converting an unbounded decimal.
    digits = value.lstrip("0") or "0"
    if len(digits) > len(str(max_bytes)) or int(digits) > max_bytes:
        raise _ProbeFailure("check_error", "response_too_large")
    return int(digits)


def _read_bounded_body(
    sock: socket.socket,
    max_bytes: int,
    deadline: float,
    *,
    status: int,
    headers: list[tuple[str, str]],
) -> bytes:
    """Read one complete provider body within the raw byte and time limits."""

    length = _declared_body_length(headers, max_bytes)
    if any(
        name.casefold() == "content-encoding" and value.casefold() not in {"", "identity"}
        for name, value in headers
    ):
        raise _ProbeFailure("check_error", "probe_failed")
    if status in {204, 304}:
        # A 304 can describe the size of the cached representation, not a body.
        return b""
    chunked = any(
        name.casefold() == "transfer-encoding" and "chunked" in value.casefold()
        for name, value in headers
    )
    if chunked:
        length = None

    chunks: list[bytes] = []
    total = 0
    while length is None or total < length:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(4096 if length is None else min(4096, length - total))
        if not chunk:
            if length is not None:
                # A JSON document can parse even if its final bytes were lost.
                raise _ProbeFailure("check_error", "probe_failed")
            break
        total += len(chunk)
        if total > max_bytes:
            raise _ProbeFailure("check_error", "response_too_large")
        chunks.append(chunk)
    raw = b"".join(chunks)
    return _decode_chunked_body(raw) if chunked else raw


def _decode_chunked_body(raw: bytes) -> bytes:
    """Strip ``Transfer-Encoding: chunked`` framing from an already-bounded body.

    Decoding after the bounded read keeps the socket loop trivial and cannot
    grow the payload: the decoded body is always smaller than ``raw``, which
    the caller already capped. Any framing the sender did not terminate
    correctly fails closed rather than yielding a truncated document.
    """
    decoded = bytearray()
    position = 0
    while True:
        terminator = raw.find(b"\r\n", position)
        if terminator < 0:
            raise _ProbeFailure("check_error", "probe_failed")
        # A chunk extension after ';' is legal and carries no body bytes.
        size_text = raw[position:terminator].split(b";", 1)[0].strip()
        try:
            size = int(size_text, 16)
        except ValueError as exc:
            raise _ProbeFailure("check_error", "probe_failed") from exc
        if size < 0:
            raise _ProbeFailure("check_error", "probe_failed")
        position = terminator + 2
        if size == 0:
            trailer_count = 0
            while True:
                trailer_end = raw.find(b"\r\n", position)
                if trailer_end < 0:
                    raise _ProbeFailure("check_error", "probe_failed")
                trailer = raw[position:trailer_end]
                position = trailer_end + 2
                if not trailer:
                    if position != len(raw):
                        raise _ProbeFailure("check_error", "probe_failed")
                    return bytes(decoded)
                trailer_count += 1
                if trailer_count > _MAX_HEADERS:
                    raise _ProbeFailure("check_error", "response_too_large")
                name, separator, _value = trailer.partition(b":")
                if (
                    not separator
                    or not name
                    or any(character <= 32 or character >= 127 for character in name)
                ):
                    raise _ProbeFailure("check_error", "probe_failed")
        chunk_end = position + size
        if chunk_end + 2 > len(raw):
            raise _ProbeFailure("check_error", "probe_failed")
        decoded.extend(raw[position:chunk_end])
        if raw[chunk_end : chunk_end + 2] != b"\r\n":
            raise _ProbeFailure("check_error", "probe_failed")
        position = chunk_end + 2


def _classify(status: int) -> tuple[str, str | None]:
    if 200 <= status < 300:
        return "healthy", None
    if 300 <= status < 400:
        # Redirects are not followed, so a redirect answers nothing about the
        # service's health.
        return "check_error", "redirect_not_supported"
    if 400 <= status < 500:
        return "check_error", "http_client_error"
    if 500 <= status < 600:
        return "down", "http_server_error"
    return "check_error", "probe_failed"


def _denied(checked_at: datetime) -> MonitoringObservation:
    return MonitoringObservation(
        provider=_PROVIDER,
        state="check_error",
        checked_at=checked_at,
        error_code="policy_denied",
    )


def _send_all(sock: socket.socket, payload: bytes, deadline: float) -> None:
    view = memoryview(payload)
    while view:
        sock.settimeout(_remaining(deadline))
        sent = sock.send(view)
        if sent <= 0:
            raise OSError("socket closed")
        view = view[sent:]


def _read_response_headers(
    sock: socket.socket, deadline: float
) -> tuple[int, list[tuple[str, str]]]:
    """Read through the final response, sharing all limits across 1xx blocks."""

    received = bytearray()
    headers_left = _MAX_HEADERS
    for _ in range(_MAX_HEADER_BYTES):
        sock.settimeout(_remaining(deadline))
        # Read only through the header terminator. A larger recv can consume
        # response-body bytes coalesced into the same TCP/TLS record, even if
        # they are discarded immediately afterwards. One-byte reads keep the
        # stronger contract that this client never reads a body at all; the
        # header byte and total-time ceilings keep the work bounded.
        chunk = sock.recv(1)
        if not chunk:
            raise _ProbeFailure("check_error", "probe_failed")
        received.extend(chunk)
        if not received.endswith(b"\r\n\r\n"):
            continue
        status, headers = _parse_response_headers(bytes(received))
        headers_left -= len(headers)
        if headers_left < 0:
            raise _ProbeFailure("check_error", "response_too_large")
        if status >= 200:
            return status, headers
        if status == 101:
            # We never request a protocol switch. Do not parse upgraded data as HTTP.
            raise _ProbeFailure("check_error", "probe_failed")
        received.clear()
    raise _ProbeFailure("check_error", "response_too_large")


def _parse_response_headers(block: bytes) -> tuple[int, list[tuple[str, str]]]:
    try:
        lines = block[:-4].decode("iso-8859-1").split("\r\n")
        protocol, raw_status, _reason = lines[0].split(" ", 2)
        status = int(raw_status)
    except (UnicodeError, ValueError, IndexError) as exc:
        raise _ProbeFailure("check_error", "probe_failed") from exc
    if protocol not in {"HTTP/1.0", "HTTP/1.1"} or not 100 <= status <= 599:
        raise _ProbeFailure("check_error", "probe_failed")
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        name, separator, value = line.partition(":")
        if not separator or not name or any(character.isspace() for character in name):
            raise _ProbeFailure("check_error", "probe_failed")
        headers.append((name, value.strip()))
    return status, headers


def _host_header(hostname: str, port: int, scheme: str) -> str:
    rendered = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 443 if scheme == "https" else 80
    if port == default_port:
        return rendered
    return f"{rendered}:{port}"


def _elapsed_ms(started: float) -> int:
    return max(0, int((monotonic() - started) * 1000))


def _remaining(deadline: float) -> float:
    """Return the remaining hard deadline or stop before another socket call."""

    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("probe deadline exceeded")
    return remaining
