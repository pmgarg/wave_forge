"""HTTPS client of the assistant's providers (standard library only).

Only ``providers._post_json`` imports this module, and only when a request is about to be sent, so
importing the agent layer loads no HTTP code and opens no connection.

Why the standard library: WaveForge has no HTTP library among its dependencies (``httpx`` and
``requests`` are not installed by ``pip install wave_forge`` or its ``agent`` extra), and the
assistant sends one JSON POST per step. What a robust client needs for that is written out here:

- **TLS** is always verified: ``ssl.create_default_context()`` (the system store, plus
  ``SSL_CERT_FILE`` / ``SSL_CERT_DIR`` as OpenSSL reads them), host names checked, TLS 1.2 at least.
  A file or directory named by ``SSL_CERT_FILE`` or ``REQUESTS_CA_BUNDLE`` is loaded in addition,
  so a proxy that re-signs traffic can be trusted by pointing either variable at its CA bundle.
  There is no setting that turns verification off.
- **Proxy**: ``https_proxy`` / ``HTTPS_PROXY`` (else ``all_proxy`` / ``ALL_PROXY``), skipped for hosts
  listed in ``no_proxy`` / ``NO_PROXY`` (names, ``.suffix``, ``*``, IP addresses and CIDR ranges). The
  request goes through a CONNECT tunnel, so the proxy sees the host name but not the key or the body
  (unless it re-signs TLS); ``user:password@`` in the proxy URL becomes ``Proxy-Authorization``. As with
  ``urllib``, the CONNECT itself is sent in clear to the proxy whatever the scheme of the proxy URL. A
  loopback base URL never goes through a proxy.
- **Redirects** are errors, so a key or a body is never re-sent to another address.
- **Connection reuse**: a kept-alive connection is pooled per (host, port, proxy, CA settings) for
  ``IDLE_S`` seconds and used by one request at a time. A pooled connection that the server closed in
  the meantime is detected before use, and a request that fails on a reused connection before any
  answer arrived is sent again at once on a new one.
- **Timeouts**: ``timeout_s`` bounds the whole exchange, retries and waits included. Connecting is
  bounded by ``CONNECT_TIMEOUT_S`` as well, and every read of the answer by the time that is left, so a
  server that trickles bytes cannot hold the call past its deadline.
- **Retries**: HTTP 408, 409, 429, 500, 502, 503, 504 and 529, and connection failures, are retried up
  to ``retries`` times with exponential backoff and jitter. ``Retry-After`` (seconds or an HTTP date)
  and ``retry-after-ms`` replace the computed wait; ``x-should-retry: true|false`` overrides the status
  rule. A wait that would end past the deadline, or a ``Retry-After`` over ``MAX_RETRY_AFTER_S``, is not
  started: the error says what the provider asked for. A timeout while waiting for the answer, and a
  connection that breaks once the answer has started, are not retried (the request may have been
  processed and billed).
- **Reads** are bounded: at most ``MAX_RESPONSE_BYTES`` of answer, read piece by piece (chunked
  transfer encoding is handled), and an event stream is refused (the providers never ask for one).
"""
from __future__ import annotations

import base64
import email.utils
import http.client
import ipaddress
import json
import os
import random
import select
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from .providers import ProviderError, check_base_url

RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
DEFAULT_RETRIES = 3
MAX_RETRIES = 8
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
CONNECT_TIMEOUT_S = 15.0
BACKOFF_BASE_S = 1.0
BACKOFF_MAX_S = 16.0
MAX_RETRY_AFTER_S = 60.0
IDLE_S = 50.0                 # below the keep-alive timeout of common servers and load balancers
MAX_IDLE_PER_KEY = 2
READ_PIECE = 64 * 1024
USER_AGENT = "waveforge-agent"
CA_VARIABLES = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")


class HTTPStatusError(ProviderError):
    """The provider answered with an HTTP error status (after any retries)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# Proxy and TLS settings from the environment
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Proxy:
    host: str
    port: int
    authorization: str | None = None      # value of Proxy-Authorization, from user:password in the URL

    def describe(self) -> str:
        return f"{self.host}:{self.port}"


def no_proxy_matches(host: str, no_proxy: str) -> bool:
    """Whether ``host`` is excluded from proxying by a NO_PROXY list (curl's rules, plus CIDR ranges)."""
    host = host.strip("[]").rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    for raw in no_proxy.split(","):
        entry = raw.strip().lower()
        if not entry:
            continue
        if entry == "*":
            return True
        if "/" in entry:
            try:
                if address is not None and address in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                pass
            continue
        if entry.startswith("[") and "]" in entry:            # [v6]:port
            entry = entry[1:entry.index("]")]
        elif entry.count(":") == 1:                           # name:port or v4:port
            entry = entry.split(":", 1)[0]
        try:
            entry_address = ipaddress.ip_address(entry)
        except ValueError:
            entry_address = None
        if entry_address is not None:
            if address == entry_address:
                return True
            continue
        entry = entry.lstrip("*").lstrip(".").rstrip(".")
        if entry and (host == entry or host.endswith("." + entry)):
            return True
    return False


def proxy_for(host: str, env) -> Proxy | None:
    """The proxy an https request to ``host`` goes through, from the environment, or None."""
    raw = ""
    for name in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        raw = (env.get(name) or "").strip()
        if raw:
            break
    if not raw:
        return None
    if no_proxy_matches(host, env.get("no_proxy") or env.get("NO_PROXY") or ""):
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ProviderError(f"HTTPS_PROXY is not a valid URL: {exc}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProviderError(f"HTTPS_PROXY uses the scheme '{parts.scheme}': only an http:// proxy "
                            "(CONNECT tunnel) is supported")
    authorization = None
    if parts.username is not None:
        token = f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode("utf-8")
        authorization = "Basic " + base64.b64encode(token).decode("ascii")
    return Proxy(parts.hostname, port or (443 if parts.scheme == "https" else 80), authorization)


_TLS_LOCK = threading.Lock()
_TLS_CACHE: dict[tuple, ssl.SSLContext] = {}


def ca_settings(env) -> tuple:
    return tuple((name, env.get(name)) for name in CA_VARIABLES if env.get(name))


def tls_context(env) -> ssl.SSLContext:
    """A verifying TLS context: the system store plus the CA file or directory each CA variable names."""
    key = ca_settings(env)
    with _TLS_LOCK:
        cached = _TLS_CACHE.get(key)
    if cached is not None:
        return cached
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    for name, path in key:
        try:
            if os.path.isfile(path):
                context.load_verify_locations(cafile=path)
            elif os.path.isdir(path):
                context.load_verify_locations(capath=path)
            else:
                raise ProviderError(f"{name} names '{path}', which is neither a file nor a directory")
        except ssl.SSLError as exc:
            raise ProviderError(f"{name} names '{path}', which holds no usable CA certificate: {exc}") from None
    # Verification stays on: CERT_REQUIRED and check_hostname are the defaults of create_default_context.
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    with _TLS_LOCK:
        _TLS_CACHE[key] = context
    return context


# ---------------------------------------------------------------------------
# Connection pool
# ---------------------------------------------------------------------------

class _Pool:
    """Idle kept-alive connections; a connection is taken out while a request uses it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: dict[tuple, list[tuple[http.client.HTTPConnection, float]]] = {}

    def take(self, key: tuple) -> http.client.HTTPConnection | None:
        now = time.monotonic()
        while True:
            with self._lock:
                entries = self._idle.get(key)
                if not entries:
                    return None
                conn, since = entries.pop()
            if now - since < IDLE_S and conn.sock is not None and not _dropped(conn.sock):
                return conn
            conn.close()

    def put(self, key: tuple, conn: http.client.HTTPConnection) -> None:
        with self._lock:
            entries = self._idle.setdefault(key, [])
            entries.append((conn, time.monotonic()))
            extra = entries[:-MAX_IDLE_PER_KEY]
            del entries[:-MAX_IDLE_PER_KEY]
        for old, _ in extra:
            old.close()

    def clear(self) -> None:
        with self._lock:
            entries = [conn for items in self._idle.values() for conn, _ in items]
            self._idle.clear()
        for conn in entries:
            conn.close()

    def idle_count(self) -> int:
        with self._lock:
            return sum(len(items) for items in self._idle.values())


def _dropped(sock) -> bool:
    """An idle connection that has something to read was closed by the server (or is out of step)."""
    try:
        if isinstance(sock, ssl.SSLSocket) and sock.pending():
            return True
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable)
    except (OSError, ValueError):
        return True


POOL = _Pool()


def close_idle_connections() -> None:
    """Close every pooled connection (tests, and a long-lived process that wants to let go of them)."""
    POOL.clear()


# ---------------------------------------------------------------------------
# One request
# ---------------------------------------------------------------------------

class _StaleConnection(Exception):
    """A reused connection failed before any answer arrived: send again on a new one."""


class _Deadline(Exception):
    """The time budget ran out."""


class _AnswerCut(Exception):
    """The connection broke while the answer was being read: the request was processed, so it is not sent again."""


@dataclass
class _Target:
    scheme: str
    host: str
    port: int
    path: str
    proxy: Proxy | None
    context: ssl.SSLContext | None
    key: tuple

    def new_connection(self, timeout: float) -> http.client.HTTPConnection:
        if self.scheme == "http":
            return http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        if self.proxy is None:
            return http.client.HTTPSConnection(self.host, self.port, timeout=timeout, context=self.context)
        conn = http.client.HTTPSConnection(self.proxy.host, self.proxy.port, timeout=timeout, context=self.context)
        headers = {"Proxy-Authorization": self.proxy.authorization} if self.proxy.authorization else None
        # The TLS session is with the tunnel host: its certificate and name are what is verified.
        conn.set_tunnel(self.host, self.port, headers=headers)
        return conn


def _target(url: str, env) -> _Target:
    _, loopback = check_base_url(url)
    parts = urlsplit(url)
    scheme, host = parts.scheme, parts.hostname or ""
    port = parts.port or (443 if scheme == "https" else 80)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    proxy = None if loopback or scheme != "https" else proxy_for(host, env)
    context = tls_context(env) if scheme == "https" else None
    key = (scheme, host, port, proxy, ca_settings(env) if scheme == "https" else ())
    return _Target(scheme, host, port, path, proxy, context, key)


def _exchange(target: _Target, data: bytes, headers: dict, deadline: float) -> tuple[int, dict, bytes]:
    """Send once; (status, lower-case headers, body). Raises OSError, HTTPException, _StaleConnection, _Deadline."""
    conn = POOL.take(target.key)
    reused = conn is not None
    answered = False
    try:
        left = deadline - time.monotonic()
        if left <= 0:
            raise _Deadline()
        if conn is None:
            conn = target.new_connection(min(CONNECT_TIMEOUT_S, left))
            conn.connect()
        sock = conn.sock
        sock.settimeout(max(0.05, deadline - time.monotonic()))
        conn.request("POST", target.path, body=data, headers=headers)
        response = conn.getresponse()
        answered = True
        status = response.status
        lowered = {k.lower(): v for k, v in response.getheaders()}
        if "text/event-stream" in lowered.get("content-type", "").lower():
            raise ProviderError("the provider answered with an event stream; a single JSON answer was expected")
        limit = MAX_RESPONSE_BYTES if 200 <= status < 300 else MAX_ERROR_BYTES
        pieces: list[bytes] = []
        total = 0
        while not response.isclosed():         # closed once the whole body (Content-Length or chunks) is read
            left = deadline - time.monotonic()
            if left <= 0:
                raise _Deadline()
            sock.settimeout(left)
            piece = response.read1(READ_PIECE)
            if not piece:
                if response.length:            # Content-Length promised more than arrived
                    raise ConnectionAbortedError(f"the answer ended {response.length} bytes early")
                break
            total += len(piece)
            if total > limit:
                if 200 <= status < 300:
                    raise ProviderError(f"the provider response is larger than {MAX_RESPONSE_BYTES // (1024 * 1024)} MiB")
                break               # an error body is only read for its message
            pieces.append(piece)
        complete = response.isclosed()
    except (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as exc:
        if conn is not None:
            conn.close()
        if reused and not answered:
            raise _StaleConnection() from exc
        if answered:
            raise _AnswerCut(str(exc) or type(exc).__name__) from exc
        raise
    except (OSError, http.client.HTTPException) as exc:
        if conn is not None:
            conn.close()
        if answered and not isinstance(exc, TimeoutError):
            raise _AnswerCut(str(exc) or type(exc).__name__) from exc
        raise
    except BaseException:
        if conn is not None:
            conn.close()
        raise
    if complete and not response.will_close and conn.sock is not None:
        POOL.put(target.key, conn)
    else:
        conn.close()
    return status, lowered, b"".join(pieces)


# ---------------------------------------------------------------------------
# Retry policy
# ---------------------------------------------------------------------------

def retry_after_s(headers: dict, now: float | None = None) -> float | None:
    """The wait the provider asked for, in seconds: ``retry-after-ms``, else ``Retry-After``; None if absent."""
    raw_ms = headers.get("retry-after-ms")
    if raw_ms:
        try:
            value = float(raw_ms) / 1000.0
            if value >= 0:
                return value
        except ValueError:
            pass
    raw = (headers.get("retry-after") or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
        return value if value >= 0 else None
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - (time.time() if now is None else now))


def backoff_s(attempt: int) -> float:
    """Exponential backoff with jitter: about 1, 2, 4, 8, 16 s for attempts 1, 2, 3, ... (half to all of it)."""
    ceiling = min(BACKOFF_MAX_S, BACKOFF_BASE_S * (2 ** max(0, attempt - 1)))
    return ceiling * (0.5 + random.random() / 2)


def _should_retry(status: int, headers: dict) -> bool:
    hint = (headers.get("x-should-retry") or "").strip().lower()
    if hint == "true":
        return True
    if hint == "false":
        return False
    return status in RETRY_STATUS


def _error_detail(raw: bytes) -> str:
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return raw.decode("utf-8", errors="replace").strip()[:300]
    err = payload.get("error", payload) if isinstance(payload, dict) else payload
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    return str(err)[:300]


def post_json(url: str, headers: dict, body: dict, timeout_s: float, retries: int = DEFAULT_RETRIES, *,
              env=None, sleep=time.sleep) -> dict:
    """POST ``body`` as JSON to ``url`` and return the JSON object of the answer. Raises ProviderError."""
    env = os.environ if env is None else env
    target = _target(url, env)
    retries = max(0, min(MAX_RETRIES, int(retries)))
    data = json.dumps(body).encode("utf-8")
    send_headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT,
                    **headers}
    budget = max(1.0, float(timeout_s))
    deadline = time.monotonic() + budget
    attempt = 0
    stale_retry = True

    def wait_or_give_up(delay: float, why: str) -> None:
        nonlocal attempt
        if delay > MAX_RETRY_AFTER_S:
            raise ProviderError(f"{why}; the provider asked to retry after {delay:.0f} s, longer than the "
                                f"{MAX_RETRY_AFTER_S:.0f} s this client waits")
        if time.monotonic() + delay > deadline - 1.0:
            raise ProviderError(f"{why}; not retried: waiting {delay:.1f} s would pass the time budget of "
                                f"{budget:.0f} s")
        attempt += 1
        sleep(delay)

    while True:
        try:
            status, answer_headers, raw = _exchange(target, data, send_headers, deadline)
        except _StaleConnection:
            if stale_retry:
                stale_retry = False
                continue
            raise ProviderError("cannot reach the provider: the connection was closed before an answer arrived") from None
        except _Deadline:
            raise ProviderError(f"no complete answer from the provider within the time budget of {budget:.0f} s") from None
        except _AnswerCut as exc:
            raise ProviderError(f"the connection broke while the answer was being read ({exc}); not sent again, "
                                "because the provider has already processed the request") from None
        except ssl.SSLCertVerificationError as exc:
            raise ProviderError(
                f"TLS certificate verification failed for {target.host}: {exc.verify_message or exc}. The system "
                "CA store is used, plus the bundle named by SSL_CERT_FILE or REQUESTS_CA_BUNDLE when set; "
                "verification cannot be switched off") from None
        except TimeoutError:
            # Every read is bounded by the whole time left, so time remains only after a connect timeout,
            # when nothing was sent yet: only then is it safe to try again.
            if time.monotonic() < deadline - 1.0 and attempt < retries:
                wait_or_give_up(backoff_s(attempt + 1), "the provider could not be reached in time")
                continue
            raise ProviderError(f"no complete answer from the provider within the time budget of {budget:.0f} s") from None
        except (OSError, http.client.HTTPException) as exc:
            text = str(exc)
            if "Tunnel connection failed" in text:
                where = target.proxy.describe() if target.proxy else "the proxy"
                raise ProviderError(f"the proxy {where} refused the tunnel to {target.host}: "
                                    f"{text.split(':', 1)[-1].strip()}") from None
            if attempt < retries:
                wait_or_give_up(backoff_s(attempt + 1), f"cannot reach the provider: {text or type(exc).__name__}")
                continue
            raise ProviderError(f"cannot reach the provider: {text or type(exc).__name__}") from None
        stale_retry = True
        if 200 <= status < 300:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except ValueError as exc:
                raise ProviderError(f"the provider returned invalid JSON: {exc}") from None
            if not isinstance(parsed, dict):
                raise ProviderError("the provider returned something other than a JSON object")
            return parsed
        if 300 <= status < 400:
            raise ProviderError(f"provider answered with a redirect (HTTP {status}); redirects are not followed. "
                                "Set WF_AGENT_BASE_URL to the final address")
        detail = _error_detail(raw) or http.client.responses.get(status, "")
        message = f"provider returned HTTP {status}: {detail}"
        if _should_retry(status, answer_headers) and attempt < retries:
            asked = retry_after_s(answer_headers)
            try:
                wait_or_give_up(asked if asked is not None else backoff_s(attempt + 1), message)
            except ProviderError as exc:
                raise HTTPStatusError(str(exc), status) from None
            continue
        if attempt:
            message += f" (after {attempt} retr{'y' if attempt == 1 else 'ies'})"
        raise HTTPStatusError(message, status)


__all__ = ["post_json", "proxy_for", "no_proxy_matches", "tls_context", "retry_after_s", "backoff_s",
           "close_idle_connections", "HTTPStatusError", "RETRY_STATUS", "DEFAULT_RETRIES", "MAX_RETRIES",
           "MAX_RESPONSE_BYTES", "Proxy"]
