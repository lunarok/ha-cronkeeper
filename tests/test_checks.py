"""The checks of probes, against mocked HTTP, local TCP and TLS servers, mocked ICMP and DNS."""

import asyncio
import datetime as dt
import socket
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiodns
import aiohttp
import aiohttp.web
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.cronkeeper import checks
from custom_components.cronkeeper.probe import CheckError, ProbeType, parse_probe

URL = "https://example.com/health"


def http(**values):
    return parse_probe({"id": "site", "type": "http", "target": URL, **values})


@pytest.fixture
async def session(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    client = aioclient_mock.create_session(hass.loop)
    yield client
    await client.close()


async def test_http_ok_and_content(session, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(URL, text='{"status": "ok", "checks": [{"up": true}]}')
    result = await checks.check_http(
        http(
            keyword="ok", keyword_absent="Maintenance", json_path="checks.0.up", json_value="true"
        ),
        session,
    )
    assert result.ok, result
    assert result.detail == "HTTP 200"
    assert result.response_time is not None


@pytest.mark.parametrize(
    ("values", "status", "error", "detail"),
    [
        ({}, 503, CheckError.HTTP_STATUS, "HTTP 503"),
        ({"expected_status": "301"}, 200, CheckError.HTTP_STATUS, "HTTP 200"),
        ({"keyword": "welcome"}, 200, CheckError.KEYWORD_MISSING, "welcome"),
        ({"keyword_absent": "status"}, 200, CheckError.KEYWORD_FOUND, "status"),
        ({"json_path": "missing"}, 200, CheckError.JSON_MISMATCH, "missing: -"),
        ({"json_path": "status", "json_value": "up"}, 200, CheckError.JSON_MISMATCH, "status = ok"),
    ],
)
async def test_http_failures(session, aioclient_mock, values, status, error, detail):  # noqa: PLR0917
    aioclient_mock.get(URL, status=status, text='{"status": "ok"}')
    result = await checks.check_http(http(**values), session)
    assert (result.error, result.detail) == (error, detail)


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (TimeoutError(), CheckError.TIMEOUT),
        (aiohttp.ClientConnectionError("refused"), CheckError.CONNECTION),
        (aiohttp.ClientSSLError(SimpleNamespace(ssl=True, host="x", port=1), OSError()), None),
    ],
)
async def test_http_errors(session, aioclient_mock, exception, error):
    aioclient_mock.get(URL, exc=exception)
    result = await checks.check_http(http(), session)
    assert result.error == (error or CheckError.TLS_ERROR)


async def test_http_too_slow_and_head(session, aioclient_mock):
    aioclient_mock.head(URL, status=200)
    with patch.object(checks, "_ms", return_value=900.0):
        result = await checks.check_http(http(method="HEAD", max_response_time=500), session)
    assert (result.error, result.detail) == (CheckError.TOO_SLOW, "900 ms")


# --- HTTP bodies served in several chunks, on a local server -----------------------------------


async def _chunked(request: aiohttp.web.Request) -> aiohttp.web.StreamResponse:
    """Send ``count`` chunks of 1 KB, with a pause between them; ``word`` in the 5th one."""
    count = int(request.query.get("count", "10"))
    response = aiohttp.web.StreamResponse()
    if request.query.get("gzip"):
        response.enable_compression(aiohttp.web.ContentCoding.gzip)
    await response.prepare(request)
    for index in range(count):
        chunk = (b"needle" if index == 4 else b"") + b"x" * 1024
        await response.write(chunk[:1024])
        await asyncio.sleep(0.01 if count <= 10 else 0)
    await response.write_eof()
    return response


@pytest.fixture
async def chunk_server(socket_enabled):
    app = aiohttp.web.Application()
    app.router.add_get("/", _chunked)
    runner = aiohttp.web.AppRunner(app)
    await runner.setup()
    site = aiohttp.web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    async with aiohttp.ClientSession() as client:
        yield f"http://127.0.0.1:{port}/", client
    await runner.cleanup()


@pytest.mark.parametrize("query", ["", "gzip=1"])
async def test_http_keyword_in_a_later_chunk(chunk_server, query):
    url, client = chunk_server
    probe = parse_probe(
        {"id": "site", "type": "http", "target": f"{url}?{query}", "keyword": "needle"}
    )
    result = await checks.check_http(probe, client)
    assert result.ok, result


@pytest.mark.parametrize("query", ["count=1100", "count=1100&gzip=1"])
async def test_http_body_truncated_at_the_limit(chunk_server, query):
    url, client = chunk_server
    async with client.get(f"{url}?{query}") as response:
        body = await checks.read_body(response)
    assert len(body) == checks.MAX_BODY_BYTES
    probe = parse_probe({"id": "site", "type": "http", "target": f"{url}?{query}", "keyword": "x"})
    assert (await checks.check_http(probe, client)).ok


def test_json_lookup():
    data = {"a": [{"b": 1}, {"b": 2}]}
    assert checks.json_lookup(data, "a.-1.b") == (True, 2)
    assert checks.json_lookup(data, "a.5.b") == (False, None)
    assert checks.json_lookup(data, "a.x") == (False, None)


async def test_dispatch_never_raises():
    probe = parse_probe({"id": "ssh", "type": "tcp", "target": "192.0.2.10", "port": 22})
    with patch.object(checks, "check_tcp", side_effect=RuntimeError("bug")):
        result = await checks.async_check(probe, lambda _: None, lambda: None)
    assert (result.error, result.detail) == (CheckError.UNKNOWN, "RuntimeError")


# --- TCP and TLS, on local servers --------------------------------------------------------------


@pytest.fixture
async def tcp_port(socket_enabled):
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()


async def test_tcp(tcp_port):
    probe = parse_probe({"id": "svc", "type": "tcp", "target": "127.0.0.1", "port": tcp_port})
    assert (await checks.check_tcp(probe)).ok
    closed = parse_probe({"id": "svc", "type": "tcp", "target": "127.0.0.1", "port": 1})
    assert (await checks.check_tcp(closed)).error is CheckError.CONNECTION


def _certificate(tmp_path, days: int):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_file, key_file


@pytest.fixture
async def tls_server(tmp_path, socket_enabled):
    cert_file, key_file = _certificate(tmp_path, days=10)
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_context.load_cert_chain(cert_file, key_file)
    # Refused handshakes are expected: do not report them as errors of the test.
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, _context: None)
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=server_context)
    client_context = ssl.create_default_context(cafile=str(cert_file))
    yield server.sockets[0].getsockname()[1], client_context
    server.close()
    await server.wait_closed()
    loop.set_exception_handler(previous)


@pytest.fixture
def localhost_ipv4():
    """Resolve localhost to 127.0.0.1 only: tests may not connect to ::1."""
    real = socket.getaddrinfo

    def ipv4_only(host, *args, **kwargs):
        if host == "localhost":
            host = "127.0.0.1"
        return real(host, *args, **kwargs)

    with patch("socket.getaddrinfo", ipv4_only):
        yield


async def test_tls(tls_server, localhost_ipv4):
    port, context = tls_server

    def probe(target: str, days: int):
        values = {"id": "cert", "type": "tls", "target": target, "port": port, "days": days}
        return parse_probe(values)

    good = await checks.check_tls(probe("localhost", 5), context)
    assert good.ok, good
    assert 9 <= good.days_left <= 10
    expiring = await checks.check_tls(probe("localhost", 30), context)
    assert expiring.error is CheckError.CERT_EXPIRING
    wrong_name = await checks.check_tls(probe("127.0.0.1", 5), context)
    assert wrong_name.error is CheckError.CERT_NAME
    untrusted = await checks.check_tls(probe("localhost", 5), ssl.create_default_context())
    assert untrusted.error is CheckError.TLS_ERROR


# --- ICMP and DNS, mocked -----------------------------------------------------------------------


async def test_icmp():
    probe = parse_probe({"id": "nas", "type": "icmp", "target": "192.0.2.10", "count": 2})
    alive = SimpleNamespace(
        is_alive=True, packet_loss=0.5, avg_rtt=1.234, packets_sent=2, packets_received=1
    )
    with patch("icmplib.async_ping", AsyncMock(return_value=alive)) as ping:
        result = await checks.check_icmp(probe)
    assert result.ok
    assert (result.response_time, result.packet_loss) == (1.2, 50.0)
    assert ping.call_args.kwargs["privileged"] is False

    dead = SimpleNamespace(
        is_alive=False, packet_loss=1.0, avg_rtt=0, packets_sent=2, packets_received=0
    )
    with patch("icmplib.async_ping", AsyncMock(return_value=dead)):
        assert (await checks.check_icmp(probe)).error is CheckError.NO_REPLY

    from icmplib import NameLookupError, SocketPermissionError  # noqa: PLC0415

    with patch("icmplib.async_ping", AsyncMock(side_effect=SocketPermissionError(False))):
        assert (await checks.check_icmp(probe)).error is CheckError.NOT_PERMITTED
    with patch("icmplib.async_ping", AsyncMock(side_effect=NameLookupError("x"))):
        assert (await checks.check_icmp(probe)).error is CheckError.NAME_NOT_RESOLVED


def _resolver(answer=None, error=None):
    resolver = SimpleNamespace(close=AsyncMock())
    resolver.query_dns = AsyncMock(return_value=answer, side_effect=error)
    return resolver


async def test_dns():
    probe = parse_probe(
        {"id": "dns", "type": "dns", "target": "example.com", "expected": "192.0.2.10."}
    )
    records = SimpleNamespace(
        answer=[
            SimpleNamespace(data=SimpleNamespace(addr="192.0.2.10")),
            SimpleNamespace(data=SimpleNamespace(data=b"v=spf1")),
        ]
    )
    with patch("aiodns.DNSResolver", return_value=_resolver(records)):
        result = await checks.check_dns(probe)
    assert result.ok, result
    assert result.detail == "192.0.2.10, v=spf1"

    other = SimpleNamespace(answer=[SimpleNamespace(data=SimpleNamespace(addr="192.0.2.99"))])
    with patch("aiodns.DNSResolver", return_value=_resolver(other)):
        assert (await checks.check_dns(probe)).error is CheckError.UNEXPECTED_ANSWER
    error = aiodns.error.DNSError(aiodns.error.ARES_ENOTFOUND, "not found")
    with patch("aiodns.DNSResolver", return_value=_resolver(error=error)):
        assert (await checks.check_dns(probe)).error is CheckError.NAME_NOT_RESOLVED
    with patch("aiodns.DNSResolver", return_value=_resolver(SimpleNamespace(answer=[]))):
        assert (await checks.check_dns(probe)).error is CheckError.NAME_NOT_RESOLVED


def test_every_type_is_dispatched():
    source = __import__("inspect").getsource(checks.async_check)
    for kind in ProbeType:
        assert f"ProbeType.{kind.name}" in source
