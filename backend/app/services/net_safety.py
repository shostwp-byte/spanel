"""Shared network/SSRF destination safety validators for SPanel.

Blocks loopback, private RFC1918, link-local (including cloud metadata
169.254.169.254), multicast, reserved, unspecified, and IPv4-mapped IPv6
restricted addresses. Also provides a safe bounded HTTP downloader with
per-hop redirect validation.
"""
from __future__ import annotations

import ipaddress
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
    }
)


def is_restricted_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if *ip_obj* is non-public or otherwise restricted for SSRF safety."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_host(hostname: str, *, port: Optional[int] = None) -> str:
    """Validate *hostname* resolves only to public unicast IP addresses.

    Raises ``ValueError`` if empty, a blocked local hostname, unresolvable, or
    resolves to any restricted address (loopback, RFC1918 private, link-local,
    metadata, multicast, reserved, or unspecified).
    """
    raw = (hostname or "").strip().lower()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if not raw or raw in _BLOCKED_HOSTNAMES or raw.endswith(".localhost"):
        raise ValueError("Loopback, private, or empty host is not allowed")

    ip_list: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    try:
        ip_list = [ipaddress.ip_address(raw)]
    except ValueError:
        try:
            addr_info = socket.getaddrinfo(raw, port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve hostname: {raw}") from exc
        for item in addr_info:
            ip_str = item[4][0].split("%", 1)[0]
            ip_list.append(ipaddress.ip_address(ip_str))

    if not ip_list:
        raise ValueError(f"Could not resolve hostname: {raw}")

    for ip_obj in ip_list:
        if is_restricted_ip(ip_obj):
            raise ValueError("Private, loopback, or link-local IP addresses are not allowed")
    return raw


def validate_public_url(raw_url: str, *, allowed_schemes: tuple[str, ...] = ("http", "https")) -> str:
    """Validate scheme and public destination host for *raw_url*."""
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("URL is required")
    parsed = urllib.parse.urlparse(url)
    if (parsed.scheme or "").lower() not in allowed_schemes or not parsed.hostname:
        raise ValueError(f"URL must use one of: {', '.join(allowed_schemes)}")
    validate_public_host(parsed.hostname, port=parsed.port)
    return url


def extract_host_from_endpoint(endpoint: str) -> str:
    """Extract bare hostname from an S3/remote endpoint like 'https://s3.example.com:9000/path'."""
    text = (endpoint or "").strip()
    if not text:
        raise ValueError("Endpoint is required")
    candidate = text if "://" in text else f"https://{text}"
    parsed = urllib.parse.urlparse(candidate)
    if not parsed.hostname:
        raise ValueError("Invalid endpoint hostname")
    return parsed.hostname


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_public_url_to_file(
    url: str,
    dest: Path,
    *,
    max_bytes: int = 20 * 1024 * 1024 * 1024,
    max_redirects: int = 5,
    timeout: int = 60,
    verify_ssl: bool = True,
) -> int:
    """Stream *url* into *dest* with per-hop SSRF validation and a hard byte cap."""
    current = validate_public_url(url)
    ctx = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()  # nosec B323
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _NoRedirect())

    for _hop in range(max_redirects + 1):
        req = urllib.request.Request(
            current,
            headers={"User-Agent": "SPanel-Migration-Fetcher/1.0"},
            method="GET",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                written = 0
                with open(dest, "wb") as out:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > max_bytes:
                            raise ValueError(f"Remote file exceeds maximum allowed size ({max_bytes} bytes)")
                        out.write(chunk)
                return written
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                loc = str(exc.headers.get("Location") or "").strip()
                if not loc:
                    raise RuntimeError(f"Redirect HTTP {exc.code} missing Location header") from exc
                next_url = urllib.parse.urljoin(current, loc)
                current = validate_public_url(next_url)
                continue
            raise RuntimeError(f"Remote URL returned HTTP {exc.code}: {exc.reason}") from exc
    raise RuntimeError("Too many redirects while fetching remote URL")
