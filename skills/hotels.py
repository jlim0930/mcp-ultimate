import re
import time
from urllib.parse import quote

from playwright.async_api import async_playwright

from skills.config import BROWSER_TIMEOUT_MS

# fast-hotels hardcodes an outdated primp browser-impersonation string
# ("chrome_126") that current primp releases reject with "Invalid
# impersonate". Patch the Client fast_hotels.core actually calls (not primp
# itself -- primp.Client is a compiled PyO3 extension type whose __init__
# can be reassigned without error but is never actually invoked by
# construction, so patching it silently does nothing). See requirements.txt
# for the full explanation.
import fast_hotels.core as _fast_hotels_core
from primp import Client as _RealPrimpClient


def _patched_primp_client(*args, impersonate=None, **kwargs):
    if impersonate in ("chrome_126", "chrome_100"):
        impersonate = "chrome_146"
    return _RealPrimpClient(*args, impersonate=impersonate, **kwargs)


_fast_hotels_core.Client = _patched_primp_client

from fast_hotels import get_hotels  # noqa: E402
from fast_hotels.hotels_impl import Guests, HotelData  # noqa: E402

from skills.search_engines import kayak_hotel_search  # noqa: E402


def _deep_links(destination: str, check_in: str, check_out: str, adults: int, rooms: int) -> dict:
    dest_q = quote(destination)
    # Kayak's hotel URLs need a comma-free, hyphen-joined slug -- "Austin,-TX"
    # (comma preserved) silently redirects to Kayak's generic /stays landing
    # page instead of real results; "Austin-TX" resolves correctly. Confirmed
    # live by checking the final post-redirect URL and page title, not just
    # the HTTP status (a comma'd URL still returns 200, just on the wrong page).
    dest_path = quote(destination.replace(",", "").strip().replace(" ", "-"))
    return {
        "Booking.com": (
            f"https://www.booking.com/searchresults.html?ss={dest_q}"
            f"&checkin={check_in}&checkout={check_out}"
            f"&group_adults={adults}&no_rooms={rooms}"
        ),
        "Kayak": f"https://www.kayak.com/hotels/{dest_path}/{check_in}/{check_out}",
        "Expedia": (
            f"https://www.expedia.com/Hotel-Search?destination={dest_q}"
            f"&startDate={check_in}&endDate={check_out}"
            f"&adults={adults}&rooms={rooms}"
        ),
        # Priceline/Skyscanner block automated access (PerimeterX px-captcha /
        # unresolvable SPA routing respectively) -- no confirmed parameterized
        # URL scheme for either, so these are plain landing pages, not
        # prefilled deep links.
        "Priceline (search manually)": "https://www.priceline.com/hotels",
        "Skyscanner (search manually)": "https://www.skyscanner.com/hotels",
    }


def _looks_degraded(result) -> bool:
    """fast_hotels occasionally gets a Google Hotels response variant it parses
    into near-empty records (rating=None, price<=1.0, no amenities/url) instead
    of raising -- observed ~1 in 3 calls live, not rare. Detect that case so
    we can retry rather than present it as if it were real data.
    """
    if not result.hotels:
        return False
    bad = sum(1 for h in result.hotels if h.rating is None or h.price <= 1.0)
    return bad > len(result.hotels) / 2


_BOOKING_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


async def _booking_hotels(destination: str, check_in: str, check_out: str, adults: int, rooms: int, max_results: int = 5) -> list[dict]:
    """Booking.com fallback engine. Booking serves an Akamai JS challenge to
    plain HTTP clients (202 + challenge page), but headless Chromium passes
    it and the result cards render -- confirmed live (21 property cards for
    Austin). Cards without a price mean "no availability for these dates"
    and are skipped. Returns [] on failure or no results.
    """
    url = _deep_links(destination, check_in, check_out, adults, rooms)["Booking.com"]
    pw = browser = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch()
        page = await browser.new_page(user_agent=_BOOKING_UA)
        await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_TIMEOUT_MS)
        for _ in range(10):
            if await page.locator('[data-testid="property-card"]').count() > 0:
                break
            await page.wait_for_timeout(1500)
        raw = await page.eval_on_selector_all(
            '[data-testid="property-card"]',
            """(nodes, max) => nodes.slice(0, max).map(n => {
                const t = n.querySelector('[data-testid="title"]');
                const p = n.querySelector('[data-testid="price-and-discounted-price"]');
                const r = n.querySelector('[data-testid="review-score"]');
                const a = n.querySelector('a[href*="/hotel/"]');
                return {
                    name: t ? t.textContent.trim() : '',
                    price: p ? p.textContent.trim() : '',
                    rating: r ? r.textContent.trim() : '',
                    url: a ? a.href : '',
                };
            })""",
            max_results * 3,
        )
    except Exception:
        return []
    finally:
        if browser:
            await browser.close()
        if pw:
            await pw.stop()

    out, seen = [], set()
    for r in raw:
        if not r["name"] or not r["price"] or r["name"] in seen:
            continue
        seen.add(r["name"])
        score = label = count = ""
        # raw text looks like "Scored 8.8 8.8Excellent 18 reviews" (the
        # score appears twice, second run glued to the label) or
        # "Scored 5.3 5.3Review score 688 reviews" (no label word).
        m = re.match(r"Scored\s+([\d.]+)\s*[\d.]*\s*([A-Za-z][A-Za-z ]*?)\s*([\d,]+) reviews", r["rating"])
        if m:
            score, label, count = m.group(1), m.group(2).strip(), m.group(3)
        out.append({"name": r["name"], "price": r["price"], "score": score, "label": label, "count": count, "url": r["url"]})
        if len(out) >= max_results:
            break
    return out


async def search_hotels(destination: str, check_in: str, check_out: str, adults: int = 2, rooms: int = 1) -> str:
    """Search for hotels and return real prices/ratings plus comparison links.

    Tries real Google Hotels data first (name, price, rating, amenities,
    direct booking URL) via the fast-hotels package -- same undocumented
    internal-API approach fast-flights uses for Google Flights. If Google
    Hotels comes back degraded/unavailable (observed ~1 in 3 calls live),
    falls back to Booking.com via headless Chromium (its Akamai challenge
    needs JS, plain HTTP is blocked) so real prices are still returned.
    Always also lists deep links to Booking.com/Kayak/Expedia (prefilled) and
    Priceline/Skyscanner (plain landing pages -- both block automated access,
    so there's no reliable prefilled URL for either) to compare further or
    book elsewhere.

    destination: city/place name, e.g. "Austin, TX".
    check_in/check_out: YYYY-MM-DD.
    """
    lines = []
    google_ok = False

    try:
        hd = HotelData(checkin_date=check_in, checkout_date=check_out, location=destination)
        result = None
        for attempt in range(3):
            result = get_hotels(hotel_data=[hd], guests=Guests(adults=adults), limit=5)
            if not _looks_degraded(result):
                break
            if attempt < 2:
                time.sleep(1.5)

        if result.hotels and not _looks_degraded(result):
            google_ok = True
            lines.append(f"Google Hotels results for {destination}, {check_in} -> {check_out}:")
            for i, h in enumerate(result.hotels, 1):
                amenities = ", ".join(h.amenities[:5]) if h.amenities else ""
                lines.append(f"{i}. {h.name} -- ${h.price}/night, rating {h.rating}\n   {amenities}\n   {h.url}")
        elif result.hotels:
            lines.append(
                f"Google Hotels: results for {destination} came back incomplete after 3 attempts "
                "(this happens -- Google occasionally serves a response fast-hotels can't fully parse). "
                "Falling back to Booking.com below."
            )
        else:
            lines.append(f"Google Hotels: no results for {destination}.")
    except Exception as e:
        lines.append(f"Google Hotels: unavailable ({e}). Falling back to Booking.com below.")

    if not google_ok:
        try:
            bh = await _booking_hotels(destination, check_in, check_out, adults, rooms)
        except Exception as e:
            bh = []
            lines.append(f"Booking.com fallback also failed: {e}")
        if bh:
            lines.append(f"Booking.com prices for {destination}, {check_in} -> {check_out} ({adults} adults, {rooms} room(s)):")
            for i, h in enumerate(bh, 1):
                rating = f" -- {h['score']} {h['label']}" if h["score"] else ""
                reviews = f" ({h['count']} reviews)" if h["count"] else ""
                lines.append(f"{i}. {h['name']} -- {h['price']}/night{rating}{reviews}\n   {h['url']}")
        elif not lines or "Booking.com fallback also failed" not in "\n".join(lines):
            lines.append("Booking.com: no priced availability found either.")

    lines.append(f"\nMore options for {destination}, {check_in} -> {check_out} ({adults} adults, {rooms} room(s)):")
    for name, url in _deep_links(destination, check_in, check_out, adults, rooms).items():
        lines.append(f"- {name}: {url}")

    return "\n".join(lines)


async def search_hotels_kayak(destination: str, check_in: str, check_out: str, max_results: int = 5) -> str:
    """Cross-check real hotel prices/ratings from Kayak (separate from
    Google Hotels' data in search_hotels).

    Slower than search_hotels (~5-20s vs under a few seconds) -- Kayak's
    results are entirely client-side rendered and stream in progressively,
    so this needs a real headless-browser page load, not a quick HTTP
    request. Only call this when an actual price cross-check is worth the
    wait; for a fast default, use search_hotels.

    destination: city/place name, e.g. "Austin, TX".
    check_in/check_out: YYYY-MM-DD.
    """
    try:
        results = await kayak_hotel_search(destination, check_in, check_out, max_results)
    except Exception as e:
        return f"error searching Kayak: {e}"

    if not results:
        return f"No Kayak results for {destination} (or the page didn't load results in time -- try again)."

    lines = []
    for i, r in enumerate(results, 1):
        lines.append(
            f"{i}. {r['name']} ({r['location']}) -- {r['price']}/night, {r['score']} {r['rating_label']}"
        )
    return "\n".join(lines)


def register(mcp):
    mcp.tool()(search_hotels)
    mcp.tool()(search_hotels_kayak)
