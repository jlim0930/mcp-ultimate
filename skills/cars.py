from urllib.parse import quote

from skills.search_engines import kayak_car_search


async def search_car_rentals(location: str, pickup_date: str, dropoff_date: str, max_results: int = 5) -> str:
    """Search car rental prices for a location and date range, with
    comparison links.

    Real prices come from Kayak (22 partners: Priceline, KAYAK, Booking.com,
    Turo, AirportRentalCars, ...) via headless Chromium -- ~10-20s, slower
    than the old links-only version. If Kayak's results don't load, falls
    back to ready-to-click search URLs (dates prefilled where the site's
    format is confirmed).

    location: city/place name, e.g. "Los Angeles, CA".
    pickup_date/dropoff_date: YYYY-MM-DD.
    """
    # Kayak's URLs need a comma-free, hyphen-joined slug -- "Los-Angeles,-CA"
    # (comma preserved) silently resolves to the WRONG city (Carlsbad, not
    # LA) instead of erroring; "Los-Angeles-CA" resolves correctly. Confirmed
    # live by checking the final post-redirect URL and page title, not just
    # the HTTP status (the broken form still returns 200, just for Carlsbad).
    loc_path = quote(location.replace(",", "").strip().replace(" ", "-"))
    loc_q = quote(location)
    y, m, d = pickup_date.split("-")

    links = {
        "Kayak": f"https://www.kayak.com/cars/{loc_path}/{pickup_date}/{dropoff_date}",
        # Expedia requires a numeric `dpln` region id for a fully-prefilled
        # result; without it this usually lands on a disambiguation step.
        "Expedia": f"https://www.expedia.com/carsearch?locn={loc_q}&date1={m}/{d}/{y}&date2={dropoff_date}",
        # Priceline/Skyscanner: no confirmed parameterized format for either
        # (Priceline blocks automated verification outright; Skyscanner's
        # car-hire city-slug scheme returned 404 on every guess tried) --
        # plain landing pages, not prefilled deep links.
        "Priceline (search manually)": "https://www.priceline.com/drive",
        "Skyscanner (search manually)": "https://www.skyscanner.com/car-hire",
        "Google (general search)": (
            f"https://www.google.com/search?q=car+rental+in+{loc_q}+from+{pickup_date}+to+{dropoff_date}"
        ),
    }

    link_lines = [f"- {name}: {url}" for name, url in links.items()]

    rentals = []
    for attempt in range(2):  # Kayak's card stream occasionally loads slow; one retry covers it
        try:
            rentals = await kayak_car_search(location, pickup_date, dropoff_date, max_results)
        except Exception:
            rentals = []
        if rentals:
            break

    if rentals:
        lines = [f"Car rentals in {location}, {pickup_date} -> {dropoff_date} (Kayak prices, 22 partners):"]
        for i, r in enumerate(rentals, 1):
            klass = f" ({r['car_class']})" if r["car_class"] else ""
            agency = f", via {r['agency']}" if r["agency"] else ""
            lines.append(f"{i}. {r['name']}{klass} -- {r['price']} total{agency}")
        lines.append(f"\nAlso compare/book:\n" + "\n".join(link_lines))
        return "\n".join(lines)

    lines = [
        f"Car rental search links for {location}, {pickup_date} -> {dropoff_date}:",
        "(Kayak prices didn't load this time -- links only.)",
    ]
    lines += link_lines
    lines.append(
        "\n(Kayak's URL scheme is confirmed working; Expedia/Priceline/Skyscanner "
        "are either best-effort or plain landing pages -- see the comments in "
        "cars.py for why. The Google link is a reliable fallback regardless.)"
    )
    return "\n".join(lines)


def register(mcp):
    mcp.tool()(search_car_rentals)
