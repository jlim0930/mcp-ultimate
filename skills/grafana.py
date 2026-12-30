"""Grafana: PromQL queries via the datasource proxy + generic API requests.

Two tools:
- promql_query    instant or range query against the configured Prometheus datasource
- grafana_request generic GET/POST/PATCH/DELETE against Grafana's /api/* (dashboards,
                  datasources, search, users, ...) using the service-account token

Config via env: GRAFANA_URL, GRAFANA_TOKEN (service-account token). The Prometheus
datasource uid is discovered from /api/datasources on first use and cached for the
process lifetime.
"""

import os
import time

import httpx

from skills.config import HTTP_TIMEOUT

GRAFANA_URL = os.environ.get("GRAFANA_URL", "").rstrip("/")
GRAFANA_TOKEN = os.environ.get("GRAFANA_TOKEN", "")

_PROM_UID: str | None = None  # cached Prometheus datasource uid


def _configured() -> bool:
    return bool(GRAFANA_URL and GRAFANA_TOKEN)


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {GRAFANA_TOKEN}"}


async def _find_prom_uid(client: httpx.AsyncClient) -> str | None:
    global _PROM_UID
    if _PROM_UID:
        return _PROM_UID
    resp = await client.get(f"{GRAFANA_URL}/api/datasources", headers=_headers())
    resp.raise_for_status()
    for ds in resp.json():
        if ds.get("type") == "prometheus":
            _PROM_UID = str(ds.get("uid"))
            return _PROM_UID
    return None


def _ts(ms: int) -> str:
    return time.strftime("%H:%M:%S", time.gmtime(ms / 1000))


def _fmt_frame(frame: dict, max_points: int) -> str:
    """Render one Grafana data frame: labels + values (single value or time series)."""
    fields = frame.get("schema", {}).get("fields", [])
    labels = fields[1].get("labels", {}) if len(fields) > 1 else {}
    columns = frame.get("data", {}).get("values", [])
    if len(columns) < 2:
        return ""
    times, values = columns[0], columns[1]
    label_str = ", ".join(f"{k}={v}" for k, v in sorted(labels.items())) or "(no labels)"
    if len(values) == 1:
        return f"{{{label_str}}} -> {values[0]}"
    pts = list(zip(times, values))[:max_points]
    rendered = ", ".join(f"{_ts(t)}:{v}" for t, v in pts)
    suffix = f" (+{len(values) - max_points} more points)" if len(values) > max_points else ""
    return f"{{{label_str}}} [{len(values)} pts] {rendered}{suffix}"


async def promql_query(
    expr: str,
    range_minutes: int = 0,
    step_seconds: int = 60,
    max_series: int = 10,
    max_points: int = 20,
) -> str:
    """Run a PromQL query against the configured Prometheus datasource via Grafana.

    range_minutes=0 -> instant query (current value per series).
    range_minutes=N -> range query over the last N minutes at step_seconds resolution.
    Requires GRAFANA_URL + GRAFANA_TOKEN (service account) and a Prometheus datasource
    in Grafana. Example: promql_query('up', range_minutes=60).
    """
    if not _configured():
        return "error: GRAFANA_URL / GRAFANA_TOKEN not configured (see docker-compose .env)"
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT * 3) as client:
            uid = await _find_prom_uid(client)
            if not uid:
                return "error: no Prometheus datasource found in Grafana"
            now_ms = int(time.time() * 1000)
            instant = range_minutes <= 0
            body = {
                "queries": [{
                    "datasource": {"type": "prometheus", "uid": uid},
                    "expr": expr,
                    "instant": instant,
                    "range": not instant,
                    "intervalMs": max(15, step_seconds) * 1000,
                    "maxDataPoints": 1000,
                    "refId": "A",
                }],
                "from": str(now_ms - (max(1, range_minutes) * 60 if not instant else 5) * 60 * 1000),
                "to": str(now_ms),
            }
            resp = await client.post(f"{GRAFANA_URL}/api/ds/query", json=body, headers=_headers())
            if resp.status_code != 200:
                return f"error: ds/query -> HTTP {resp.status_code}: {resp.text[:300]}"
            result = resp.json().get("results", {}).get("A", {})
            if result.get("status") not in (200, None):
                return f"error: query failed: {result.get('error', result.get('status'))}"
            frames = result.get("frames", [])
            lines = [out for out in (_fmt_frame(f, max_points) for f in frames) if out]
            if not lines:
                return f"query ok, no series matched: {expr}"
            if len(frames) > max_series:
                lines.append(f"(+{len(frames) - max_series} more series)")
            kind = "range" if not instant else "instant"
            return f"{kind} '{expr}' -- {len(frames)} series:\n" + "\n".join(lines[:max_series])
    except Exception as e:
        return f"error: {e}"


async def grafana_request(
    method: str = "GET",
    path: str = "/api/health",
    body: dict | None = None,
    params: dict | None = None,
    max_chars: int = 4000,
) -> str:
    """Call the Grafana HTTP API with the service-account token.

    path is relative to the Grafana root and should start with /api/ (e.g.
    /api/search?query=dashboard, /api/dashboards/uid/<uid>, /api/datasources).
    method: GET/POST/PATCH/DELETE. body (dict) is sent as JSON.
    """
    if not _configured():
        return "error: GRAFANA_URL / GRAFANA_TOKEN not configured (see docker-compose .env)"
    method = method.upper()
    url = f"{GRAFANA_URL}{path if path.startswith('/api') else '/api' + path}"
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT * 3) as client:
            resp = await client.request(method, url, json=body, params=params, headers=_headers())
        text = resp.text
        truncated = text[:max_chars]
        note = f"\n... [truncated, {len(text)} chars total]" if len(text) > max_chars else ""
        return f"HTTP {resp.status_code} {resp.reason_phrase}\n{truncated}{note}"
    except Exception as e:
        return f"error: {e}"


def register(mcp):
    mcp.tool()(promql_query)
    mcp.tool()(grafana_request)