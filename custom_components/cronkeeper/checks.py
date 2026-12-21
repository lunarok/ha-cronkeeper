"""The checks of active probes: HTTP(S), TLS certificate, TCP, ICMP and DNS.

Each check returns a :class:`CheckResult` and never raises: a failure is a
result. The HTTP session and the TLS context are given by the caller (Home
Assistant's shared ones), so that these functions are easy to test.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import ssl
import time
from typing import TYPE_CHECKING, Any

import aiohttp

from .probe import CheckError, CheckResult, Probe, ProbeType

if TYPE_CHECKING:
    from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

# Only the beginning of a page is searched for a keyword or parsed as JSON.
MAX_BODY_BYTES = 1024 * 1024
SECONDS_PER_DAY = 86400
# OpenSSL verify codes.
X509_V_ERR_CERT_HAS_EXPIRED = 10
X509_V_ERR_HOSTNAME_MISMATCH = 62
X509_V_ERR_IP_ADDRESS_MISMATCH = 64


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


async def async_check(
    probe: Probe,
    session: Callable[[bool], aiohttp.ClientSession],
    tls_context: Callable[[], ssl.SSLContext],
) -> CheckResult:
    """Run the check of a probe."""
    try:
        match probe.type:
            case ProbeType.HTTP:
                return await check_http(probe, session(probe.verify_ssl))
            case ProbeType.TLS:
                return await check_tls(probe, tls_context())
            case ProbeType.TCP:
                return await check_tcp(probe)
            case ProbeType.ICMP:
                return await check_icmp(probe)
            case ProbeType.DNS:
                return await check_dns(probe)
    except Exception as err:  # A bug in a check must not stop the others.
        _LOGGER.exception("Check of probe %s failed unexpectedly", probe.id)
        return CheckResult(CheckError.UNKNOWN, type(err).__name__)
    return CheckResult(CheckError.UNKNOWN)  # pragma: no cover - every type is handled


# --- HTTP ---------------------------------------------------------------------------------------


def json_lookup(data: Any, path: str) -> tuple[bool, Any]:
    """Follow a dotted path (``data.items.0.state``) in decoded JSON."""
    current = data
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.lstrip("-").isdigit():
            index = int(part)
            if not -len(current) <= index < len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def _as_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, dict | list):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def _check_content(probe: Probe, body: bytes) -> tuple[CheckError, str] | None:
    """Look for the keywords and the JSON value; return the failure, if any."""
    text = body.decode("utf-8", errors="replace")
    if probe.keyword and probe.keyword not in text:
        return CheckError.KEYWORD_MISSING, probe.keyword
    if probe.keyword_absent and probe.keyword_absent in text:
        return CheckError.KEYWORD_FOUND, probe.keyword_absent
    if probe.json_path:
        try:
            found, value = json_lookup(json.loads(text), probe.json_path)
        except ValueError:
            found, value = False, None
        if not found:
            return CheckError.JSON_MISMATCH, f"{probe.json_path}: -"
        if probe.json_value is not None and _as_text(value) != probe.json_value:
            return CheckError.JSON_MISMATCH, f"{probe.json_path} = {_as_text(value)[:100]}"
    return None


async def read_body(response: aiohttp.ClientResponse, limit: int = MAX_BODY_BYTES) -> bytes:
    """Read the body until its end or until the limit, whichever comes first.

    ``StreamReader.read(n)`` returns what has already arrived, often only the
    first chunk of the answer: read chunk after chunk instead.
    """
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.content.iter_chunked(64 * 1024):
        chunks.append(chunk)
        size += len(chunk)
        if size >= limit:
            break
    return b"".join(chunks)[:limit]


async def check_http(probe: Probe, session: aiohttp.ClientSession) -> CheckResult:
    """Request the URL and check the status, the content and the response time."""
    needs_body = probe.method == "GET" and bool(
        probe.keyword or probe.keyword_absent or probe.json_path
    )
    start = time.monotonic()
    try:
        async with (
            asyncio.timeout(probe.timeout),
            session.request(
                probe.method.value,
                probe.target,
                headers=dict(probe.headers),
                allow_redirects=probe.follow_redirects,
            ) as response,
        ):
            status = response.status
            body = await read_body(response) if needs_body else b""
            elapsed = _ms(start)
    except TimeoutError:
        return CheckResult(CheckError.TIMEOUT, f"> {probe.timeout} s")
    except aiohttp.ClientConnectorDNSError:
        return CheckResult(CheckError.NAME_NOT_RESOLVED, probe.host)
    except aiohttp.ClientConnectorCertificateError as err:
        return CheckResult(CheckError.TLS_ERROR, str(err.certificate_error))
    except aiohttp.ClientSSLError as err:
        return CheckResult(CheckError.TLS_ERROR, str(err))
    except (aiohttp.ClientError, OSError) as err:
        return CheckResult(CheckError.CONNECTION, str(err) or type(err).__name__)

    result = CheckResult(detail=f"HTTP {status}", response_time=elapsed)
    if not any(low <= status <= high for low, high in probe.expected_status):
        result.error = CheckError.HTTP_STATUS
        return result
    if needs_body and (failure := _check_content(probe, body)) is not None:
        result.error, result.detail = failure
        return result
    if probe.max_response_time and elapsed > probe.max_response_time:
        result.error = CheckError.TOO_SLOW
        result.detail = f"{elapsed:.0f} ms"
    return result


# --- TLS and TCP --------------------------------------------------------------------------------


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(OSError, ssl.SSLError, TimeoutError):
        async with asyncio.timeout(2):
            await writer.wait_closed()


def _connection_error(err: OSError) -> CheckResult:
    if isinstance(err, socket.gaierror):
        return CheckResult(CheckError.NAME_NOT_RESOLVED, str(err))
    return CheckResult(CheckError.CONNECTION, err.strerror or str(err) or type(err).__name__)


async def check_tls(probe: Probe, context: ssl.SSLContext) -> CheckResult:
    """Open a TLS connection and check the certificate: valid, for this name, not expiring."""
    start = time.monotonic()
    try:
        async with asyncio.timeout(probe.timeout):
            _reader, writer = await asyncio.open_connection(
                probe.target, probe.port, ssl=context, server_hostname=probe.target
            )
    except TimeoutError:
        return CheckResult(CheckError.TIMEOUT, f"> {probe.timeout} s")
    except ssl.SSLCertVerificationError as err:
        if err.verify_code == X509_V_ERR_CERT_HAS_EXPIRED:
            return CheckResult(CheckError.CERT_EXPIRED, err.verify_message, days_left=0)
        if err.verify_code in (X509_V_ERR_HOSTNAME_MISMATCH, X509_V_ERR_IP_ADDRESS_MISMATCH):
            return CheckResult(CheckError.CERT_NAME, err.verify_message)
        return CheckResult(CheckError.TLS_ERROR, err.verify_message or str(err))
    except ssl.SSLError as err:
        return CheckResult(CheckError.TLS_ERROR, err.reason or str(err))
    except OSError as err:
        return _connection_error(err)
    elapsed = _ms(start)
    certificate = writer.get_extra_info("peercert") or {}
    await _close(writer)
    try:
        expires = ssl.cert_time_to_seconds(certificate["notAfter"])
    except (KeyError, ValueError):
        return CheckResult(CheckError.TLS_ERROR, "no certificate", response_time=elapsed)
    days_left = round((expires - time.time()) / SECONDS_PER_DAY, 1)
    result = CheckResult(
        detail=time.strftime("%Y-%m-%d", time.gmtime(expires)),
        response_time=elapsed,
        days_left=days_left,
    )
    if days_left <= 0:
        result.error = CheckError.CERT_EXPIRED
    elif days_left < probe.days:
        result.error = CheckError.CERT_EXPIRING
    return result


async def check_tcp(probe: Probe) -> CheckResult:
    """Open a TCP connection to the port."""
    start = time.monotonic()
    try:
        async with asyncio.timeout(probe.timeout):
            _reader, writer = await asyncio.open_connection(probe.target, probe.port)
    except TimeoutError:
        return CheckResult(CheckError.TIMEOUT, f"> {probe.timeout} s")
    except OSError as err:
        return _connection_error(err)
    elapsed = _ms(start)
    await _close(writer)
    return CheckResult(response_time=elapsed)


# --- ICMP ---------------------------------------------------------------------------------------


async def check_icmp(probe: Probe) -> CheckResult:
    """Ping the host (without privileges when the system allows it)."""
    from icmplib import (  # noqa: PLC0415 - only loaded when an ICMP probe exists
        ICMPLibError,
        NameLookupError,
        SocketPermissionError,
        async_ping,
    )

    host = None
    for privileged in (False, True):
        try:
            async with asyncio.timeout(probe.timeout + probe.count):
                host = await async_ping(
                    probe.target,
                    count=probe.count,
                    interval=0.2,
                    timeout=min(probe.timeout, 5),
                    privileged=privileged,
                )
            break
        except SocketPermissionError:
            continue
        except NameLookupError:
            return CheckResult(CheckError.NAME_NOT_RESOLVED, probe.target)
        except TimeoutError:
            return CheckResult(CheckError.TIMEOUT, f"> {probe.timeout} s")
        except (ICMPLibError, OSError) as err:
            return CheckResult(CheckError.CONNECTION, str(err) or type(err).__name__)
    if host is None:
        return CheckResult(CheckError.NOT_PERMITTED)
    loss = round(host.packet_loss * 100, 1)
    if not host.is_alive:
        return CheckResult(CheckError.NO_REPLY, f"{host.packets_sent} sent", packet_loss=loss)
    return CheckResult(
        detail=f"{host.packets_received}/{host.packets_sent}",
        response_time=round(host.avg_rtt, 1),
        packet_loss=loss,
    )


# --- DNS ----------------------------------------------------------------------------------------


def _record_text(record: Any) -> str:
    data = getattr(record, "data", record)
    for attribute in ("addr", "cname", "exchange", "nsdname", "host"):
        value = getattr(data, attribute, None)
        if value is not None:
            return str(value).rstrip(".")
    value = getattr(data, "data", None) or getattr(data, "text", None)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value if value is not None else data)


async def check_dns(probe: Probe) -> CheckResult:
    """Resolve the name, and check that the expected value is among the answers."""
    import aiodns  # noqa: PLC0415 - provided by Home Assistant

    resolver = aiodns.DNSResolver(nameservers=[probe.nameserver] if probe.nameserver else None)
    start = time.monotonic()
    try:
        async with asyncio.timeout(probe.timeout):
            answer = await resolver.query_dns(probe.target, probe.record_type.value)
    except TimeoutError:
        return CheckResult(CheckError.TIMEOUT, f"> {probe.timeout} s")
    except aiodns.error.DNSError as err:
        code = err.args[0] if err.args else None
        message = str(err.args[1]) if len(err.args) > 1 else str(err)
        if code == aiodns.error.ARES_ETIMEOUT:
            return CheckResult(CheckError.TIMEOUT, message)
        if code in (aiodns.error.ARES_ENOTFOUND, aiodns.error.ARES_ENODATA):
            return CheckResult(CheckError.NAME_NOT_RESOLVED, message)
        return CheckResult(CheckError.CONNECTION, message)
    finally:
        with contextlib.suppress(Exception):
            await resolver.close()
    elapsed = _ms(start)
    answers = [_record_text(record) for record in getattr(answer, "answer", answer)]
    detail = ", ".join(answers)[:300] or "-"
    if not answers:
        return CheckResult(CheckError.NAME_NOT_RESOLVED, detail, response_time=elapsed)
    if probe.expected is not None:
        wanted = probe.expected.rstrip(".").lower()
        if wanted not in (item.lower() for item in answers):
            return CheckResult(CheckError.UNEXPECTED_ANSWER, detail, response_time=elapsed)
    return CheckResult(detail=detail, response_time=elapsed)
