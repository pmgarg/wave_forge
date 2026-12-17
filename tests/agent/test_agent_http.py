"""The providers' HTTP client (review 04, m13: "the provider still uses urllib").

Everything runs against servers on 127.0.0.1 started by the test: a scripted HTTP/1.1 server, a TLS
server with a certificate made for the test, and a CONNECT proxy. No test reaches another host.
"""
from __future__ import annotations

import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from wf.agent import http_client, providers
from wf.agent.http_client import HTTPStatusError, Proxy, no_proxy_matches, proxy_for, retry_after_s
from wf.agent.providers import OpenAICompatibleProvider, ProviderError

OK = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}


@pytest.fixture(autouse=True)
def _empty_pool():
    http_client.close_idle_connections()
    yield
    http_client.close_idle_connections()


# ---------------------------------------------------------------------------
# A scripted HTTP/1.1 server
# ---------------------------------------------------------------------------

class ScriptedServer:
    """Answers each request with the next scripted step; records requests and the client port they came from.

    A step: {"status", "headers", "body" (dict or bytes), "delay_s", "trickle_s" (seconds between body bytes),
    "chunked", "close" (close the connection after answering, without saying so), "cut" (promise more body
    than is sent, then close)}.
    """

    def __init__(self, steps: list[dict], tls: ssl.SSLContext | None = None) -> None:
        import http.server
        outer = self
        self.steps = list(steps)
        self.requests: list[dict] = []
        self.handshake_failures = 0

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                outer.requests.append({"path": self.path, "port": self.client_address[1], "raw": raw,
                                       "body": json.loads(raw) if raw else None,
                                       "headers": {k.lower(): v for k, v in self.headers.items()}})
                step = outer.steps.pop(0) if outer.steps else {"body": OK}
                try:
                    self._answer(step)
                except OSError:
                    self.close_connection = True

            def _answer(self, step: dict) -> None:
                time.sleep(step.get("delay_s", 0))
                body = step.get("body", OK)
                data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(step.get("status", 200))
                self.send_header("Content-Type", step.get("content_type", "application/json"))
                for key, value in step.get("headers", {}).items():
                    self.send_header(key, value)
                if step.get("chunked"):
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for i in range(0, len(data), 7):
                        piece = data[i:i + 7]
                        self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                    if step.get("cut"):
                        self.close_connection = True
                        return
                    self.wfile.write(b"0\r\n\r\n")
                elif step.get("cut"):
                    self.send_header("Content-Length", str(len(data) + 100))
                    self.end_headers()
                    self.wfile.write(data)
                    self.wfile.flush()
                    self.close_connection = True
                    return
                else:
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if step.get("trickle_s"):
                        for byte in data:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(step["trickle_s"])
                    else:
                        self.wfile.write(data)
                self.wfile.flush()
                if step.get("close"):
                    self.close_connection = True

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def get_request(self):
                conn, addr = self.socket.accept()
                if tls is not None:
                    try:
                        conn = tls.wrap_socket(conn, server_side=True)
                    except (ssl.SSLError, OSError):
                        outer.handshake_failures += 1
                        conn.close()
                        raise
                return conn, addr

        self._server = Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def url(self, path: str = "/v1/chat/completions", scheme: str = "http", host: str = "127.0.0.1") -> str:
        return f"{scheme}://{host}:{self.port}{path}"

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class Sleeps(list):
    """Records the waits the client asks for instead of sleeping."""

    def __call__(self, seconds: float) -> None:
        self.append(seconds)


def post(url: str, timeout_s: float = 10, retries: int = 3, env: dict | None = None, sleep=None, headers=None):
    return http_client.post_json(url, headers or {"Authorization": "Bearer k"}, {"q": 1}, timeout_s, retries,
                                 env=env if env is not None else {}, sleep=sleep if sleep is not None else Sleeps())


# ---------------------------------------------------------------------------
# Requests, reuse, reads
# ---------------------------------------------------------------------------

def test_json_post_with_headers_and_connection_reuse() -> None:
    with ScriptedServer([{"body": {"n": 1}}, {"body": {"n": 2}}, {"body": {"n": 3}, "chunked": True}]) as server:
        assert post(server.url()) == {"n": 1}
        assert http_client.POOL.idle_count() == 1, "a kept-alive connection is pooled"
        assert post(server.url()) == {"n": 2}
        assert post(server.url()) == {"n": 3}, "chunked transfer encoding is read"
    first = server.requests[0]
    assert first["body"] == {"q": 1} and first["headers"]["authorization"] == "Bearer k"
    assert first["headers"]["content-type"] == "application/json" and first["headers"]["accept"] == "application/json"
    assert first["headers"]["user-agent"] == http_client.USER_AGENT
    assert len({r["port"] for r in server.requests}) == 1, "all three requests used one TCP connection"


def test_a_connection_the_server_closed_is_not_reused() -> None:
    with ScriptedServer([{"body": {"n": 1}, "close": True}, {"body": {"n": 2}}]) as server:
        sleeps = Sleeps()
        assert post(server.url(), sleep=sleeps) == {"n": 1}
        time.sleep(0.2)
        assert post(server.url(), sleep=sleeps) == {"n": 2}
    assert len({r["port"] for r in server.requests}) == 2 and sleeps == []


def test_a_stale_pooled_connection_is_retried_at_once_on_a_new_one(monkeypatch) -> None:
    # Make the idle check miss the close, so the request really goes out on the dead connection.
    monkeypatch.setattr(http_client, "_dropped", lambda sock: False)
    with ScriptedServer([{"body": {"n": 1}, "close": True}, {"body": {"n": 2}}]) as server:
        sleeps = Sleeps()
        assert post(server.url(), sleep=sleeps) == {"n": 1}
        time.sleep(0.2)
        assert post(server.url(), retries=0, sleep=sleeps) == {"n": 2}, "not counted as a retry"
    assert sleeps == [] and len(server.requests) == 2


@pytest.mark.parametrize("chunked", [False, True])
def test_an_answer_cut_short_is_reported_and_not_sent_again(chunked: bool) -> None:
    with ScriptedServer([{"body": {"n": 1}, "cut": True, "chunked": chunked}]) as server:
        sleeps = Sleeps()
        with pytest.raises(ProviderError, match="broke while the answer was being read.*not sent again"):
            post(server.url(), sleep=sleeps)
    assert len(server.requests) == 1 and sleeps == [], "the provider processed it: a retry could bill it twice"


def test_response_size_is_bounded_and_event_streams_are_refused(monkeypatch) -> None:
    monkeypatch.setattr(http_client, "MAX_RESPONSE_BYTES", 1000)
    with ScriptedServer([{"body": {"pad": "x" * 2000}}, {"body": b"data: {}\n\n", "content_type": "text/event-stream"},
                         {"body": b"[1, 2]"}, {"body": b"{not json"}]) as server:
        with pytest.raises(ProviderError, match="larger than"):
            post(server.url())
        with pytest.raises(ProviderError, match="event stream"):
            post(server.url())
        with pytest.raises(ProviderError, match="other than a JSON object"):
            post(server.url())
        with pytest.raises(ProviderError, match="invalid JSON"):
            post(server.url())
    assert len(server.requests) == 4, "none of these is retried"


# ---------------------------------------------------------------------------
# Retries, backoff, Retry-After
# ---------------------------------------------------------------------------

def test_retry_on_5xx_and_429_with_backoff_then_success() -> None:
    steps = [{"status": 503, "body": {"error": {"message": "overloaded"}}}, {"status": 429, "body": {}},
             {"status": 529, "body": {}}, {"body": {"n": "done"}}]
    with ScriptedServer(steps) as server:
        sleeps = Sleeps()
        assert post(server.url(), sleep=sleeps) == {"n": "done"}
    assert len(server.requests) == 4 and len(sleeps) == 3
    # Exponential with jitter: half to all of 1, 2 and 4 seconds.
    for wait, ceiling in zip(sleeps, (1, 2, 4)):
        assert ceiling / 2 <= wait <= ceiling
    assert all(r["raw"] == server.requests[0]["raw"] for r in server.requests), "the same bytes are sent again"


def test_retry_after_seconds_milliseconds_and_date_are_honoured() -> None:
    date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=3), usegmt=True)
    steps = [{"status": 429, "headers": {"Retry-After": "2"}}, {"status": 503, "headers": {"retry-after-ms": "250"}},
             {"status": 429, "headers": {"Retry-After": date}}, {"body": {"n": 1}}]
    with ScriptedServer(steps) as server:
        sleeps = Sleeps()
        assert post(server.url(), timeout_s=30, sleep=sleeps) == {"n": 1}
    assert sleeps[0] == 2 and sleeps[1] == 0.25 and 1.0 <= sleeps[2] <= 3.0


def test_retry_after_parser() -> None:
    assert retry_after_s({"retry-after": "7"}) == 7 and retry_after_s({"retry-after": "1.5"}) == 1.5
    assert retry_after_s({"retry-after-ms": "1200", "retry-after": "9"}) == 1.2
    assert retry_after_s({}) is None and retry_after_s({"retry-after": "soon"}) is None
    assert retry_after_s({"retry-after": "-3"}) is None
    past = format_datetime(datetime.now(timezone.utc) - timedelta(seconds=30), usegmt=True)
    assert retry_after_s({"retry-after": past}) == 0.0


def test_a_retry_after_past_the_budget_or_too_long_is_not_waited_for() -> None:
    with ScriptedServer([{"status": 429, "headers": {"Retry-After": "20"}, "body": {"error": {"message": "slow down"}}},
                         {"status": 503, "headers": {"Retry-After": "3600"}}]) as server:
        sleeps = Sleeps()
        with pytest.raises(HTTPStatusError, match=r"HTTP 429: slow down; not retried: waiting 20.0 s would pass "
                                                  r"the time budget of 5 s") as info:
            post(server.url(), timeout_s=5, sleep=sleeps)
        assert info.value.status == 429
        with pytest.raises(HTTPStatusError, match="asked to retry after 3600 s"):
            post(server.url(), timeout_s=5000, sleep=sleeps)
    assert sleeps == [] and len(server.requests) == 2


def test_retries_are_bounded_and_client_errors_are_not_retried() -> None:
    with ScriptedServer([{"status": 502}] * 3 + [{"status": 400, "body": {"error": {"message": "bad field"}}}]) as server:
        sleeps = Sleeps()
        with pytest.raises(HTTPStatusError, match=r"HTTP 502: Bad Gateway \(after 2 retries\)"):
            post(server.url(), retries=2, sleep=sleeps)
        with pytest.raises(HTTPStatusError, match="HTTP 400: bad field$"):
            post(server.url(), sleep=sleeps)
    assert len(server.requests) == 4 and len(sleeps) == 2


def test_x_should_retry_overrides_the_status_rule() -> None:
    with ScriptedServer([{"status": 503, "headers": {"x-should-retry": "false"}},
                         {"status": 400, "headers": {"x-should-retry": "true"}}, {"body": {"n": 1}}]) as server:
        sleeps = Sleeps()
        with pytest.raises(HTTPStatusError, match="HTTP 503"):
            post(server.url(), sleep=sleeps)
        assert post(server.url(), sleep=sleeps) == {"n": 1}
    assert len(server.requests) == 3 and len(sleeps) == 1


def test_connection_refused_is_retried_then_reported() -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()                       # nothing listens there now
    sleeps = Sleeps()
    with pytest.raises(ProviderError, match="cannot reach the provider"):
        post(f"http://127.0.0.1:{port}/v1", retries=2, sleep=sleeps)
    assert len(sleeps) == 2


def test_backoff_has_jitter_and_a_ceiling() -> None:
    for attempt, ceiling in ((1, 1), (2, 2), (3, 4), (4, 8), (5, 16), (9, 16)):
        values = {http_client.backoff_s(attempt) for _ in range(20)}
        assert all(ceiling / 2 <= v <= ceiling for v in values) and len(values) > 1


def test_retry_count_comes_from_the_environment(monkeypatch) -> None:
    assert providers.http_retries_from_env({}) == 3
    assert providers.http_retries_from_env({"WF_AGENT_HTTP_RETRIES": "0"}) == 0
    for bad in ("-1", "9", "two", "1.5"):
        with pytest.raises(ProviderError, match="WF_AGENT_HTTP_RETRIES"):
            providers.http_retries_from_env({"WF_AGENT_HTTP_RETRIES": bad})
        with pytest.raises(ProviderError, match="WF_AGENT_HTTP_RETRIES"):
            providers.provider_from_env({"WF_AGENT_PROVIDER": "openai_compatible", "WF_AGENT_MODEL": "m",
                                         "WF_AGENT_BASE_URL": "http://localhost:1/v1", "WF_AGENT_HTTP_RETRIES": bad})
    # A provider built from the environment sends a failed request only as often as configured.
    with ScriptedServer([{"status": 503}] * 5) as server:
        p = providers.provider_from_env({"WF_AGENT_PROVIDER": "openai_compatible", "WF_AGENT_MODEL": "m",
                                         "WF_AGENT_BASE_URL": server.url("/v1"), "WF_AGENT_HTTP_RETRIES": "0"})
        with pytest.raises(ProviderError, match="HTTP 503"):
            p.complete("s", [], [p.user_message("hi")], 10)
    assert len(server.requests) == 1


# ---------------------------------------------------------------------------
# Timeouts
# ---------------------------------------------------------------------------

def test_a_slow_answer_ends_at_the_deadline_and_is_not_sent_again() -> None:
    with ScriptedServer([{"delay_s": 8}]) as server:
        started = time.monotonic()
        with pytest.raises(ProviderError, match="within the time budget of 2 s"):
            post(server.url(), timeout_s=2)
        assert time.monotonic() - started < 5
    assert len(server.requests) == 1, "a request that may have been processed is not repeated"


def test_a_trickling_answer_cannot_hold_the_call_past_its_deadline() -> None:
    with ScriptedServer([{"body": {"pad": "y" * 200}, "trickle_s": 0.05}]) as server:
        started = time.monotonic()
        with pytest.raises(ProviderError, match="time budget"):
            post(server.url(), timeout_s=1.5)
        assert time.monotonic() - started < 5, "the whole answer would take more than 10 s"


def test_the_provider_passes_its_time_budget_to_the_client() -> None:
    with ScriptedServer([{"delay_s": 7}]) as server:
        p = OpenAICompatibleProvider("m", server.url("/v1"), http_retries=0)
        started = time.monotonic()
        with pytest.raises(ProviderError, match="time budget"):
            p.complete("s", [], [p.user_message("hi")], 10, timeout_s=1.2)
        assert time.monotonic() - started < 5


# ---------------------------------------------------------------------------
# Proxy settings
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host,no_proxy,expected", [
    ("openrouter.ai", "", False), ("openrouter.ai", "*", True), ("openrouter.ai", "openrouter.ai", True),
    ("api.openrouter.ai", "openrouter.ai", True), ("api.openrouter.ai", ".openrouter.ai", True),
    ("api.openrouter.ai", "*.openrouter.ai", True), ("notopenrouter.ai", "openrouter.ai", False),
    ("openrouter.ai", "example.com, openrouter.ai:443", True), ("OpenRouter.AI.", "openrouter.ai", True),
    ("10.1.2.3", "10.0.0.0/8", True), ("11.1.2.3", "10.0.0.0/8", False), ("10.1.2.3", "10.1.2.3", True),
    ("::1", "::1", True), ("fd00::5", "fd00::/8", True), ("example.com", "10.0.0.0/8,,  ", False),
])
def test_no_proxy_matching(host: str, no_proxy: str, expected: bool) -> None:
    assert no_proxy_matches(host, no_proxy) is expected


def test_proxy_from_the_environment() -> None:
    assert proxy_for("openrouter.ai", {}) is None
    assert proxy_for("openrouter.ai", {"HTTPS_PROXY": "http://127.0.0.1:3128"}) == Proxy("127.0.0.1", 3128)
    assert proxy_for("openrouter.ai", {"https_proxy": "proxy.local:8080", "HTTPS_PROXY": "http://other:1"}) == \
        Proxy("proxy.local", 8080), "the lower-case variable wins, and a bare host:port is accepted"
    assert proxy_for("openrouter.ai", {"ALL_PROXY": "http://p:9"}) == Proxy("p", 9)
    assert proxy_for("openrouter.ai", {"HTTPS_PROXY": "http://p:9", "NO_PROXY": ".openrouter.ai"}) is None
    auth = proxy_for("openrouter.ai", {"HTTPS_PROXY": "http://us%40er:p%3Ass@p:9"})
    import base64
    assert auth.authorization == "Basic " + base64.b64encode(b"us@er:p:ss").decode()
    with pytest.raises(ProviderError, match="only an http:// proxy"):
        proxy_for("openrouter.ai", {"HTTPS_PROXY": "socks5://p:1080"})
    with pytest.raises(ProviderError, match="not a valid URL"):
        proxy_for("openrouter.ai", {"HTTPS_PROXY": "http://p:port"})


def test_a_loopback_request_never_uses_the_proxy() -> None:
    with ScriptedServer([{"body": {"n": 1}}]) as server:
        assert post(server.url(), env={"HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9"}) == {"n": 1}


# ---------------------------------------------------------------------------
# TLS (certificate made for the test) and the CONNECT tunnel
# ---------------------------------------------------------------------------

TEST_HOST = "wf-provider.test"


@pytest.fixture(scope="module")
def cert(tmp_path_factory) -> dict:
    if not shutil.which("openssl"):
        pytest.skip("openssl is needed to make a test certificate")
    d = tmp_path_factory.mktemp("tls")
    key, crt = d / "key.pem", d / "cert.pem"
    result = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                             "-out", str(crt), "-days", "2", "-subj", f"/CN={TEST_HOST}",
                             "-addext", f"subjectAltName=DNS:{TEST_HOST},IP:127.0.0.1"],
                            capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        pytest.skip(f"openssl could not make a test certificate: {result.stderr[:200]}")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(str(crt), str(key))
    return {"crt": str(crt), "server": server}


class ConnectProxy:
    """A CONNECT proxy on 127.0.0.1 that sends every tunnel to one local port and records what it saw."""

    def __init__(self, target_port: int, refuse: bool = False) -> None:
        self.target_port = target_port
        self.refuse = refuse
        self.seen: list[dict] = []
        self.tunnel_bytes = bytearray()
        self._sock = socket.create_server(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client: socket.socket) -> None:
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(4096)
            if not chunk:
                client.close()
                return
            head += chunk
        lines = head.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
        self.seen.append({"line": lines[0], "headers": {k.strip().lower(): v.strip() for k, _, v in
                                                       (line.partition(":") for line in lines[1:])}})
        if self.refuse:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            client.close()
            return
        upstream = socket.create_connection(("127.0.0.1", self.target_port))
        client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")

        def pipe(src, dst, record) -> None:
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    if record:
                        self.tunnel_bytes.extend(data)
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                for s in (src, dst):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        threading.Thread(target=pipe, args=(upstream, client, False), daemon=True).start()
        pipe(client, upstream, True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._sock.close()


def test_tls_is_verified_against_the_system_store_and_the_ca_variables(cert: dict) -> None:
    with ScriptedServer([{"body": {"n": 1}}, {"body": {"n": 2}}], tls=cert["server"]) as server:
        url = server.url(scheme="https")
        # The test certificate is in no store the client knows: refused, and not retried.
        sleeps = Sleeps()
        with pytest.raises(ProviderError, match="TLS certificate verification failed for 127.0.0.1.*cannot be "
                                                "switched off"):
            post(url, env={}, sleep=sleeps)
        assert sleeps == [] and server.requests == []
        assert post(url, env={"REQUESTS_CA_BUNDLE": cert["crt"]}) == {"n": 1}
        http_client.close_idle_connections()
        assert post(url, env={"SSL_CERT_FILE": cert["crt"]}) == {"n": 2}
    for name in http_client.CA_VARIABLES:
        with pytest.raises(ProviderError, match=f"{name} names"):
            http_client.tls_context({name: "/nonexistent/ca.pem"})
    context = http_client.tls_context({"REQUESTS_CA_BUNDLE": cert["crt"]})
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_no_code_path_turns_tls_verification_off() -> None:
    source = Path(http_client.__file__).read_text(encoding="utf-8")
    for forbidden in ("CERT_NONE", "check_hostname = False", "_create_unverified_context", "verify=False"):
        assert forbidden not in source


def test_https_through_a_connect_proxy_verifies_the_target_and_hides_the_request(cert: dict) -> None:
    with ScriptedServer([{"body": {"n": 1}}, {"body": {"n": 2}}], tls=cert["server"]) as server, \
            ConnectProxy(server.port) as proxy:
        env = {"HTTPS_PROXY": f"http://agent:s3cret@127.0.0.1:{proxy.port}", "REQUESTS_CA_BUNDLE": cert["crt"]}
        url = server.url(scheme="https", host=TEST_HOST)
        assert post(url, env=env, headers={"Authorization": "Bearer sk-secret"}) == {"n": 1}
        assert post(url, env=env, headers={"Authorization": "Bearer sk-secret"}) == {"n": 2}
    assert [s["line"] for s in proxy.seen] == [f"CONNECT {TEST_HOST}:{server.port} HTTP/1.1"], \
        "one tunnel, reused for the second request"
    assert proxy.seen[0]["headers"]["proxy-authorization"].startswith("Basic ")
    assert "authorization" not in proxy.seen[0]["headers"]
    assert b"sk-secret" not in proxy.tunnel_bytes and b'"q"' not in proxy.tunnel_bytes, "the tunnel carries TLS only"
    assert [r["headers"]["authorization"] for r in server.requests] == ["Bearer sk-secret"] * 2


def test_the_target_name_is_checked_through_the_proxy(cert: dict) -> None:
    with ScriptedServer([], tls=cert["server"]) as server, ConnectProxy(server.port) as proxy:
        env = {"HTTPS_PROXY": f"http://127.0.0.1:{proxy.port}", "REQUESTS_CA_BUNDLE": cert["crt"]}
        with pytest.raises(ProviderError, match="TLS certificate verification failed for other-host.test"):
            post(server.url(scheme="https", host="other-host.test"), env=env)
    assert server.requests == []


def test_a_refused_tunnel_is_reported_and_not_retried(cert: dict) -> None:
    with ConnectProxy(1, refuse=True) as proxy:
        sleeps = Sleeps()
        with pytest.raises(ProviderError, match=f"the proxy 127.0.0.1:{proxy.port} refused the tunnel to "
                                                f"{TEST_HOST}: 403 Forbidden"):
            post(f"https://{TEST_HOST}/v1", env={"HTTPS_PROXY": f"http://127.0.0.1:{proxy.port}"}, sleep=sleeps)
    assert len(proxy.seen) == 1 and sleeps == []
