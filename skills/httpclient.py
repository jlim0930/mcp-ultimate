"""Generic HTTP client: any method, headers, JSON body, query params.

One tool:
- http_request  issue an HTTP request and return status, timing, content-type,
                and the decoded body (text types, truncated at max_chars).

Complements fetch_url (readability extraction) and browse (JS rendering): this is
the raw client for poking APIs -- Grafana, SearXNG, anything -- from the tool layer.
"""

import httpx

from skills.config import HTTP_TIMEOUT, random_headers

DEFAULT_TIMEOUT = HTTP_TIMEOUT * 3  # 30s default; per-request override via timeout


async def http_request(
    method: str = "GET",
    url: str = "",
    headers: dict | None = None,
    json_body: dict | None = None,
    body: str = "",
    params: dict | None = None,
    timeout: int | None = None,
    max_chars: int = 4000,
) -> str:
    """Issue an HTTP request and return status, timing, and the response body.

    method: GET/POST/PUT/PATCH/DELETE/HEAD. Provide json_body (dict, sent as
    application/json) or body (raw string). params -> query string. headers are
    merged over a default browser User-Agent. Text-ish responses are decoded and
    truncated at max_chars; binary bodies report size only.
    """
    if not url:
        return "error: url is required"
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    hdrs = random_headers()
    if headers:
        hdrs.update(headers)

    try:
        async with httpx.AsyncClient(timeout=timeout or DEFAULT_TIMEOUT, follow_redirects=True) as client:
            resp = await client.request(
                method.upper(),
                url,
                headers=hdrs,
                json=json_body,
                content=body or None,
                params=params,
            )
    except Exception as e:
        return f"error: {method.upper()} {url} failed: {e}"

    ct = resp.headers.get("content-type", "?")
    elapsed = resp.elapsed.total_seconds()
    head = (
        f"HTTP {resp.status_code} {resp.reason_phrase} ({method.upper()} {url})\n"
        f"elapsed: {elapsed:.2f}s | content-type: {ct} | "
        f"content-length: {resp.headers.get('content-length', '?')}"
    )

    textish = any(t in ct for t in ("text", "json", "xml", "html", "javascript")) or ct == "?"
    if textish and resp.content:
        text = resp.text
        shown = text[:max_chars]
        note = f"\n... [truncated, {len(text)} chars total]" if len(text) > max_chars else ""
        return f"{head}\n\n{shown}{note}"
    return f"{head}\n\n[binary body: {len(resp.content)} bytes]"


def register(mcp):
    mcp.tool()(http_request)