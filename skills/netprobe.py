"""Network probes: DNS records, RDAP whois, HTTP status + TLS certificate expiry.

Three tools:
- dns_lookup   resolve A/AAAA/MX/TXT/CNAME/NS/SOA/PTR records (dnspython)
- whois        domain registration data via RDAP (https://rdap.org -- no whois binary)
- http_status  HTTP status + timing + server header, and TLS cert expiry for https URLs
"""

import datetime as _dt
import socket
import ssl
import time
from urllib.parse import urlparse

import dns.resolver
import httpx

from skills.config import HTTP_TIMEOUT

_RDAP_TIMEOUT = HTTP_TIMEOUT * 2


def dns_lookup(domain: str, record: str = "A") -> str:
    """Resolve DNS records for a domain. record: A, AAAA, MX, TXT, CNAME, NS, SOA, PTR."""
    record = record.upper()
    try:
        answers = dns.resolver.resolve(domain.strip(), record)
        values = [str(r) for r in answers]
        return f"{record} for {domain} ({len(values)}):\n" + "\n".join(values)
    except dns.resolver.NoAnswer:
        return f"no {record} records for {domain}"
    except dns.resolver.NXDOMAIN:
        return f"error: NXDOMAIN -- {domain} does not exist"
    except Exception as e:
        return f"error: {record} lookup for {domain} failed: {e}"


def _vcard_field(entity: dict, field: str) -> str:
    for item in entity.get("vcardArray", ["", []])[1]:
        if item and item[0] == field:
            return str(item[3])
    return ""


def whois(domain: str) -> str:
    """Domain registration data via RDAP (rdap.org): registrar, status, dates, nameservers."""
    domain = domain.strip().lower().removeprefix("http://").removeprefix("https://")
    domain = domain.split("/")[0]
    try:
        resp = httpx.get(f"https://rdap.org/domain/{domain}", timeout=_RDAP_TIMEOUT, follow_redirects=True)
    except Exception as e:
        return f"error: rdap lookup failed: {e}"
    if resp.status_code != 200:
        return f"error: rdap returned HTTP {resp.status_code} for {domain}"
    try:
        d = resp.json()
    except Exception as e:
        return f"error: could not parse rdap response: {e}"

    events = {e.get("eventAction", ""): e.get("eventDate", "") for e in d.get("events", [])}
    registrar = next(
        (_vcard_field(e, "fn") for e in d.get("entities", []) if "registrar" in e.get("roles", [])),
        "",
    )
    nameservers = [str(ns.get("ldhName", "")) for ns in d.get("nameservers", []) if ns.get("ldhName")]
    lines = [
        f"domain: {d.get('ldhName', domain)}",
        f"registrar: {registrar or '(not listed)'}",
        f"status: {', '.join(d.get('status', [])) or '(none listed)'}",
    ]
    for action in ("registration", "expiration", "last changed"):
        if events.get(action):
            lines.append(f"{action}: {events[action]}")
    if nameservers:
        lines.append("nameservers: " + ", ".join(nameservers))
    return "\n".join(lines)


async def http_status(url: str) -> str:
    """HTTP status, timing, and server header for a URL; TLS cert expiry for https."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if not parsed.hostname:
        return f"error: could not parse URL: {url}"

    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT * 2, follow_redirects=True) as client:
            try:
                resp = await client.head(url)
            except httpx.HTTPError:
                resp = await client.get(url)
        elapsed = (time.monotonic() - t0) * 1000
    except Exception as e:
        return f"error: {url} unreachable: {e}"

    lines = [
        f"{parsed.scheme}://{parsed.netloc} -> HTTP {resp.status_code} {resp.reason_phrase} in {elapsed:.0f}ms",
        f"server: {resp.headers.get('server', '(not reported)')}",
    ]

    if parsed.scheme == "https":
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((parsed.hostname, 443), timeout=10) as sock:
                cert = ctx.wrap_socket(sock, server_hostname=parsed.hostname).getpeercert()
            not_after = cert.get("notAfter")
            if not_after:
                expiry = _dt.datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z")
                days = (expiry - _dt.datetime.utcnow()).days
                lines.append(f"tls cert expires: {expiry:%Y-%m-%d} ({days} days)")
        except Exception as e:
            lines.append(f"tls check: unavailable ({e})")

    return "\n".join(lines)


def register(mcp):
    mcp.tool()(dns_lookup)
    mcp.tool()(whois)
    mcp.tool()(http_status)