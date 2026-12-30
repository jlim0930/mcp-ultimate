"""Render a URL or HTML string to PNG/PDF via the container's Chromium.

One tool:
- render_page  screenshot (full-page or viewport) or PDF of a live URL or an
               HTML string; writes into <workspace>/render/ and returns the path.

Uses the same headless Chromium the browser/search skills use -- no extra deps.
"""

import datetime as _dt

from playwright.async_api import async_playwright

from skills.config import BROWSER_TIMEOUT_MS
from skills.sandbox import WORKSPACE

RENDER_DIR = WORKSPACE / "render"


async def render_page(
    source: str,
    format: str = "png",
    width: int = 1280,
    height: int = 900,
    full_page: bool = True,
    output_path: str = "",
) -> str:
    """Render `source` (a URL, or an HTML string starting with '<') to PNG or PDF.

    format="png": screenshot. full_page=True captures the entire scrollable page,
    False the viewport only. format="pdf": page.pdf() (multi-page for long content,
    backgrounds printed). Output defaults to <workspace>/render/render-<timestamp>.<ext>;
    output_path overrides the filename (workspace-relative). Returns the path + size.
    """
    if format not in ("png", "pdf"):
        return f"error: format must be 'png' or 'pdf' (got {format!r})"
    if not source or not source.strip():
        return "error: empty source"

    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    ext = "pdf" if format == "pdf" else "png"
    if output_path:
        out = (WORKSPACE / output_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = RENDER_DIR / f"render-{_dt.datetime.now():%Y%m%d-%H%M%S}.{ext}"

    pw = await async_playwright().start()
    browser = await pw.chromium.launch()
    try:
        page = await browser.new_page(viewport={"width": width, "height": height})
        is_html = source.lstrip().startswith("<")
        if is_html:
            await page.set_content(source, wait_until="load")
        else:
            url = source if source.startswith(("http://", "https://")) else f"https://{source}"
            await page.goto(url, wait_until="load", timeout=BROWSER_TIMEOUT_MS)
        await page.wait_for_timeout(500)  # let late scripts/fonts settle
        data = await page.pdf(print_background=True) if format == "pdf" else await page.screenshot(full_page=full_page)
        out.write_bytes(data)
        kind = "pdf" if format == "pdf" else ("full-page png" if full_page else "viewport png")
        return f"rendered {kind} -> {out.relative_to(WORKSPACE)} ({len(data)} bytes, {width}x{height} viewport)"
    except Exception as e:
        return f"error: render failed: {e}"
    finally:
        await browser.close()
        await pw.stop()


def register(mcp):
    mcp.tool()(render_page)