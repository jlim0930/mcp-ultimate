import time

from fast_flights import FlightQuery, Passengers, create_filter, create_query, get_flights

from skills.search_engines import kayak_flight_search


def _compare_links(from_airport: str, to_airport: str, departure_date: str, return_date: str) -> dict:
    # Expedia: documented query-param format (see search_hotels/search_car_rentals
    # for the general pattern). Skyscanner: confirmed working path format
    # (tested live). Priceline: no confirmed parameterized format -- PerimeterX
    # blocks automated verification of any guess, so this is a plain landing
    # page, not a prefilled deep link.
    y, m, d = departure_date.split("-")
    sky_date = f"{y[2:]}{m}{d}"
    trip = "roundtrip" if return_date else "oneway"
    expedia = (
        f"https://www.expedia.com/Flights-Search?flight-type=on&mode=search&trip={trip}"
        f"&leg1=from:{from_airport},to:{to_airport},departure:{m}/{d}/{y}TANYT"
    )
    if return_date:
        ry, rm, rd = return_date.split("-")
        expedia += f"&leg2=from:{to_airport},to:{from_airport},departure:{rm}/{rd}/{ry}TANYT"
    expedia += "&passengers=adults:1&options=cabinclass:economy"

    links = {
        "Expedia": expedia,
        "Skyscanner": f"https://www.skyscanner.com/transport/flights/{from_airport.lower()}/{to_airport.lower()}/{sky_date}/",
        "Priceline (search manually)": "https://www.priceline.com/fly",
    }
    return links


def _fmt_dt(dt) -> str:
    y, m, d = dt.date
    hh, mm = dt.time
    return f"{y:04d}-{m:02d}-{d:02d} {hh:02d}:{mm:02d}"


def _flight_query(date: str, from_airport: str, to_airport: str, filters: dict) -> FlightQuery:
    """FlightQuery with optional filters applied (only set when provided --
    FlightQuery's None defaults mean "no filter", 0 would mean nonstop-only
    for max_stops)."""
    kw = {}
    if filters.get("max_stops", 0) > 0:
        kw["max_stops"] = filters["max_stops"]
    if filters.get("airlines"):
        kw["airlines"] = [a.strip() for a in filters["airlines"].split(",") if a.strip()]
    if filters.get("earliest_departure_hour", -1) >= 0:
        kw["earliest_departure_hour"] = filters["earliest_departure_hour"]
    if filters.get("latest_departure_hour", -1) >= 0:
        kw["latest_departure_hour"] = filters["latest_departure_hour"]
    return FlightQuery(date=date, from_airport=from_airport, to_airport=to_airport, **kw)


def _search_leg(query, attempts: int = 3):
    """get_flights with retry. Google's protobuf response occasionally fails
    to parse on the first try (observed live: a round-trip return leg came
    back None ~1 call in 4); retrying after a short pause almost always
    succeeds, so a single flaky parse no longer fails the whole search."""
    last = None
    for i in range(attempts):
        try:
            return get_flights(query)
        except Exception as e:
            last = e
            if i < attempts - 1:
                time.sleep(1.5)
    raise last


def _render(results, max_n: int) -> str:
    if not results:
        return "No flights found."
    ranked = sorted(results, key=lambda f: f.price)[:max_n]
    lines = []
    for i, f in enumerate(ranked, 1):
        stops = len(f.flights) - 1
        legs = [
            f"{leg.from_airport.code} {_fmt_dt(leg.departure)} -> {leg.to_airport.code} {_fmt_dt(leg.arrival)} "
            f"({leg.plane_type}, {leg.duration}min)"
            for leg in f.flights
        ]
        lines.append(f"{i}. ${f.price} | {', '.join(f.airlines)} | {stops} stop(s)\n   " + "\n   ".join(legs))
    return "\n\n".join(lines)


def search_flights(
    from_airport: str,
    to_airport: str,
    departure_date: str,
    return_date: str = "",
    adults: int = 1,
    seat: str = "economy",
    max_results: int = 5,
    max_stops: int = 0,
    airlines: str = "",
    earliest_departure_hour: int = -1,
    latest_departure_hour: int = -1,
    exclude_basic_economy: bool = False,
) -> str:
    """Search Google Flights for the cheapest options on a route, ranked by price.

    from_airport/to_airport: IATA airport codes, e.g. SFO, JFK.
    departure_date/return_date: YYYY-MM-DD. Omit return_date for a one-way search.
    seat: economy, premium-economy, business, or first.
    max_stops: 0 = any (default), 1 = max one stop, etc.
    airlines: comma-separated IATA codes or names, e.g. "AA, DL" (empty = any).
    earliest_departure_hour/latest_departure_hour: local-hour bounds for
    departure (e.g. 6 and 12 for morning flights); -1 = unbounded.
    exclude_basic_economy: drop fares sold as basic economy.

    Round-trip searches do BOTH: a bundled round-trip query (Google's
    combined-fare options -- the headline "from $X" reflects the round-trip
    discount) AND the two legs searched independently, so you can compare
    bundled vs two one-ways and still see per-leg options. Each leg query is
    retried up to 3x internally (Google's response parser is occasionally
    flaky), so transient failures self-heal.

    NOTE: scrapes Google Flights' internal endpoints (no official API exists
    for this data without a paid partner agreement). Data quality and
    availability can change if Google alters their site.

    Also appends comparison links to Expedia/Skyscanner (prefilled) and
    Priceline (plain landing page, no confirmed deep-link format) -- Expedia
    and Priceline both block automated price scraping outright (PerimeterX),
    so these three never return real prices the way this tool's own Google
    Flights data does, just a place to check and compare manually.
    """
    compare = "\n".join(f"- {name}: {url}" for name, url in _compare_links(
        from_airport, to_airport, departure_date, return_date
    ).items())

    filters = {
        "max_stops": max_stops,
        "airlines": airlines,
        "earliest_departure_hour": earliest_departure_hour,
        "latest_departure_hour": latest_departure_hour,
    }
    q_kwargs = dict(seat=seat, passengers=Passengers(adults=adults),
                    exclude_basic_economy=exclude_basic_economy)

    def _one_way(dep_date: str, dep_airport: str, arr_airport: str):
        return create_filter(
            flights=[_flight_query(dep_date, dep_airport, arr_airport, filters)],
            trip="one-way", **q_kwargs,
        )

    try:
        outbound = _search_leg(_one_way(departure_date, from_airport, to_airport))
    except Exception as e:
        return f"error searching outbound flights: {e}"

    if not return_date:
        if not outbound:
            return f"No flights found for {from_airport} -> {to_airport} on {departure_date}"
        return f"{_render(outbound, max_results)}\n\nAlso compare:\n{compare}"

    # Bundled round-trip query: Google's combined-fare options (cheapest
    # "from" price includes the round-trip discount). Best-effort: legs below
    # still render if this fails.
    bundled = None
    try:
        b_query = create_query(
            flights=[
                _flight_query(departure_date, from_airport, to_airport, filters),
                _flight_query(return_date, to_airport, from_airport, filters),
            ],
            trip="round-trip", **q_kwargs,
        )
        bundled = _search_leg(b_query)
    except Exception:
        bundled = None

    try:
        inbound = _search_leg(_one_way(return_date, to_airport, from_airport))
    except Exception as e:
        return f"Outbound found, but error searching return flights: {e}"

    head = ""
    if bundled:
        b_min = min(f.price for f in bundled)
        o_min = min((f.price for f in outbound), default=None)
        i_min = min((f.price for f in inbound), default=None)
        note = ""
        if o_min is not None and i_min is not None:
            total = o_min + i_min
            if total > b_min:
                note = f" vs ${total} booked as two one-ways -- save ${total - b_min}"
            elif total == b_min:
                note = " (same as two one-ways on these dates)"
        head = (
            f"Bundled round-trip from ${b_min}{note} (outbound options; "
            f"select the return leg on Google/Expedia to lock the combined fare):\n"
            f"{_render(bundled, min(3, max_results))}\n\n"
        )
    else:
        head = "(bundled round-trip query failed this time -- legs shown separately below)\n\n"

    return (
        f"{head}"
        f"Outbound ({from_airport} -> {to_airport}, {departure_date}):\n"
        f"{_render(outbound, max_results)}\n\n"
        f"Return ({to_airport} -> {from_airport}, {return_date}):\n"
        f"{_render(inbound, max_results)}\n\n"
        f"Also compare:\n{compare}"
    )


async def search_flights_kayak(from_airport: str, to_airport: str, departure_date: str, max_results: int = 5) -> str:
    """Cross-check real one-way flight prices from Kayak (separate from
    Google Flights' data in search_flights).

    Slower than search_flights (~5-20s vs under a second) -- Kayak's results
    are entirely client-side rendered and stream in progressively, so this
    needs a real headless-browser page load, not a quick HTTP request. Only
    call this when an actual price cross-check is worth the wait; for a fast
    default, use search_flights. No round-trip support (call twice with
    airports swapped for a return leg if needed).
    """
    try:
        results = await kayak_flight_search(from_airport, to_airport, departure_date, max_results)
    except Exception as e:
        return f"error searching Kayak: {e}"

    if not results:
        return f"No Kayak results for {from_airport} -> {to_airport} on {departure_date} (or the page didn't load results in time -- try again)."

    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r['price']} | {r['airline']} | {r['stops']} ({r['duration']})\n   {r['times']}")
    return "\n\n".join(lines)


def register(mcp):
    mcp.tool()(search_flights)
    mcp.tool()(search_flights_kayak)
