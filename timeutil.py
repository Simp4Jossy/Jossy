"""Time and date helpers for Jay (needs the `tzdata` package on servers)."""
import re
import random
import datetime as dt

try:
    from zoneinfo import ZoneInfo
except Exception:  # very old Python
    ZoneInfo = None

# Used only if the system has no timezone database
_FIXED = {
    "UTC": dt.timezone.utc,
    "Africa/Lagos": dt.timezone(dt.timedelta(hours=1), "WAT"),
}

CITY_ZONES = {
    # Africa
    "nigeria": "Africa/Lagos", "lagos": "Africa/Lagos", "abuja": "Africa/Lagos",
    "port harcourt": "Africa/Lagos", "ibadan": "Africa/Lagos", "kano": "Africa/Lagos",
    "ghana": "Africa/Accra", "accra": "Africa/Accra",
    "kenya": "Africa/Nairobi", "nairobi": "Africa/Nairobi",
    "uganda": "Africa/Kampala", "kampala": "Africa/Kampala",
    "tanzania": "Africa/Dar_es_Salaam", "dar es salaam": "Africa/Dar_es_Salaam",
    "ethiopia": "Africa/Addis_Ababa", "addis ababa": "Africa/Addis_Ababa",
    "south africa": "Africa/Johannesburg", "johannesburg": "Africa/Johannesburg",
    "cape town": "Africa/Johannesburg", "pretoria": "Africa/Johannesburg",
    "egypt": "Africa/Cairo", "cairo": "Africa/Cairo",
    "morocco": "Africa/Casablanca", "casablanca": "Africa/Casablanca",
    "senegal": "Africa/Dakar", "dakar": "Africa/Dakar",
    "cameroon": "Africa/Douala", "douala": "Africa/Douala", "yaounde": "Africa/Douala",
    # Europe
    "uk": "Europe/London", "united kingdom": "Europe/London", "england": "Europe/London",
    "britain": "Europe/London", "london": "Europe/London",
    "ireland": "Europe/Dublin", "dublin": "Europe/Dublin",
    "france": "Europe/Paris", "paris": "Europe/Paris",
    "germany": "Europe/Berlin", "berlin": "Europe/Berlin",
    "spain": "Europe/Madrid", "madrid": "Europe/Madrid",
    "italy": "Europe/Rome", "rome": "Europe/Rome",
    "netherlands": "Europe/Amsterdam", "amsterdam": "Europe/Amsterdam",
    "portugal": "Europe/Lisbon", "lisbon": "Europe/Lisbon",
    "sweden": "Europe/Stockholm", "stockholm": "Europe/Stockholm",
    "norway": "Europe/Oslo", "oslo": "Europe/Oslo",
    "poland": "Europe/Warsaw", "warsaw": "Europe/Warsaw",
    "greece": "Europe/Athens", "athens": "Europe/Athens",
    "turkey": "Europe/Istanbul", "istanbul": "Europe/Istanbul",
    "russia": "Europe/Moscow", "moscow": "Europe/Moscow",
    "ukraine": "Europe/Kyiv", "kyiv": "Europe/Kyiv", "kiev": "Europe/Kyiv",
    # Middle East and Asia
    "dubai": "Asia/Dubai", "uae": "Asia/Dubai", "abu dhabi": "Asia/Dubai",
    "saudi arabia": "Asia/Riyadh", "saudi": "Asia/Riyadh", "riyadh": "Asia/Riyadh",
    "qatar": "Asia/Qatar", "doha": "Asia/Qatar",
    "israel": "Asia/Jerusalem", "jerusalem": "Asia/Jerusalem", "tel aviv": "Asia/Jerusalem",
    "india": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata", "kolkata": "Asia/Kolkata",
    "pakistan": "Asia/Karachi", "karachi": "Asia/Karachi",
    "bangladesh": "Asia/Dhaka", "dhaka": "Asia/Dhaka",
    "sri lanka": "Asia/Colombo", "colombo": "Asia/Colombo",
    "thailand": "Asia/Bangkok", "bangkok": "Asia/Bangkok",
    "vietnam": "Asia/Ho_Chi_Minh", "hanoi": "Asia/Ho_Chi_Minh",
    "indonesia": "Asia/Jakarta", "jakarta": "Asia/Jakarta",
    "malaysia": "Asia/Kuala_Lumpur", "kuala lumpur": "Asia/Kuala_Lumpur",
    "singapore": "Asia/Singapore",
    "philippines": "Asia/Manila", "manila": "Asia/Manila",
    "hong kong": "Asia/Hong_Kong",
    "china": "Asia/Shanghai", "beijing": "Asia/Shanghai", "shanghai": "Asia/Shanghai",
    "taiwan": "Asia/Taipei", "taipei": "Asia/Taipei",
    "japan": "Asia/Tokyo", "tokyo": "Asia/Tokyo",
    "korea": "Asia/Seoul", "south korea": "Asia/Seoul", "seoul": "Asia/Seoul",
    # Oceania
    "australia": "Australia/Sydney", "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne", "perth": "Australia/Perth",
    "new zealand": "Pacific/Auckland", "auckland": "Pacific/Auckland",
    # Americas
    "usa": "America/New_York", "us": "America/New_York", "america": "America/New_York",
    "new york": "America/New_York", "nyc": "America/New_York", "ny": "America/New_York",
    "miami": "America/New_York", "atlanta": "America/New_York",
    "washington": "America/New_York", "boston": "America/New_York",
    "chicago": "America/Chicago", "texas": "America/Chicago",
    "dallas": "America/Chicago", "houston": "America/Chicago",
    "denver": "America/Denver", "phoenix": "America/Phoenix", "arizona": "America/Phoenix",
    "los angeles": "America/Los_Angeles", "la": "America/Los_Angeles",
    "california": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "seattle": "America/Los_Angeles",
    "alaska": "America/Anchorage", "hawaii": "Pacific/Honolulu",
    "canada": "America/Toronto", "toronto": "America/Toronto",
    "vancouver": "America/Vancouver",
    "mexico": "America/Mexico_City", "mexico city": "America/Mexico_City",
    "brazil": "America/Sao_Paulo", "sao paulo": "America/Sao_Paulo",
    "rio": "America/Sao_Paulo",
    "argentina": "America/Argentina/Buenos_Aires",
    "buenos aires": "America/Argentina/Buenos_Aires",
    "colombia": "America/Bogota", "bogota": "America/Bogota",
    "jamaica": "America/Jamaica", "kingston": "America/Jamaica",
    # Generic
    "utc": "UTC", "gmt": "UTC", "zulu": "UTC",
}
_KEYS = sorted(CITY_ZONES, key=len, reverse=True)


def get_zone(name):
    if not name:
        return None
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return _FIXED.get(name)


def find_zone(text):
    """Turn 'London', 'new york' or 'Europe/Paris' into a timezone name."""
    if not text:
        return None
    clean = re.sub(r"[^a-z0-9/_ ]", " ", text.lower())
    clean = " ".join(clean.split())
    if not clean:
        return None
    if clean in CITY_ZONES:
        return CITY_ZONES[clean]
    if "/" in clean:
        guess = "/".join(p.title() for p in clean.replace(" ", "_").split("/"))
        if get_zone(guess):
            return guess
    for key in _KEYS:
        if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", clean):
            return CITY_ZONES[key]
    return None


def now_in(tz_name):
    return dt.datetime.now(get_zone(tz_name) or dt.timezone.utc)


def _fmt_time(now):
    return now.strftime("%I:%M %p").lstrip("0")


def _fmt_date(now):
    return f"{now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}"


def prompt_line(tz_name):
    """One line for the AI's system prompt so it always knows the date and time."""
    zone = get_zone(tz_name)
    label = tz_name if zone else "UTC"
    now = now_in(tz_name)
    utc = dt.datetime.now(dt.timezone.utc)
    return (
        f"CURRENT DATE AND TIME: right now it is {_fmt_date(now)}, "
        f"{_fmt_time(now)} ({now.tzname()}, {label}) for this person. "
        f"UTC is {utc.strftime('%H:%M')}. Use this for any question about the "
        "time, date, day or year, and for the time in other places. "
        "Do not mention it otherwise.")


# ---------------------------------------------------------------
# Detecting "what time is it" style questions
# ---------------------------------------------------------------
_ASK = re.compile(r"\b(what|whats|what's|tell|give|show|check|know)\b", re.I)

_TIME_PATTERNS = [
    re.compile(r"\bwhat\s+time\s+is\s+it\b", re.I),
    re.compile(r"\bwhat(?:'?s|\s+is)\s+the\s+time\b", re.I),
    re.compile(r"\bwhats\s+the\s+time\b", re.I),
    re.compile(r"\b(current|present)\s+time\b", re.I),
    re.compile(r"\b(tell|give|show)\s+me\s+the\s+time\b", re.I),
]
_TIME_IN = re.compile(r"^\W*(the\s+)?time\s+(in|at|for)\s+\w", re.I)

_DATE_PATTERNS = [
    re.compile(r"\bwhat\s+(day|date)\s+is\s+(it|today)\b", re.I),
    re.compile(r"\bwhat\s+day\s+of\s+the\s+week\b", re.I),
    re.compile(r"\bwhat(?:'?s|\s+is)\s+the\s+(date|day)\b"
               r"(?!\s+(like|looking|going|been|gonna|of|for))", re.I),
    re.compile(r"\bwhats\s+the\s+(date|day)\b", re.I),
    re.compile(r"\btoday'?s\s+date\b", re.I),
    re.compile(r"\bwhat(?:'?s|\s+is)\s+today\b", re.I),
    re.compile(r"\bwhat\s+year\s+(is\s+it|are\s+we)\b", re.I),
]

_PLACE = re.compile(
    r"\b(?:in|for|at)\s+([A-Za-z][A-Za-z .'/_-]{1,40}?)\s*"
    r"(?:right\s+now|now|today|currently|please)?\s*[?.!]*\s*$", re.I)

_NOT_A_PLACE = {
    "home", "the moment", "the morning", "the evening", "the afternoon",
    "night", "the night", "your end", "your place", "your side", "your area",
    "your location", "here", "my place", "my area", "my side", "my location",
    "the moment please", "the day",
}


def _kind_of(text):
    is_time = bool(_TIME_IN.search(text))
    if not is_time and _ASK.search(text):
        is_time = any(p.search(text) for p in _TIME_PATTERNS)
    if is_time:
        return "time"
    if any(p.search(text) for p in _DATE_PATTERNS):
        return "date"
    return None


def answer_time_question(text, default_tz):
    """Return a short human answer, or None if this is not a time question."""
    if not text:
        return None
    kind = _kind_of(text)
    if not kind:
        return None

    tz_name, label = default_tz, None
    m = _PLACE.search(text.strip())
    if m:
        place = m.group(1).strip(" .'-").strip()
        if place.lower() not in _NOT_A_PLACE:
            zone = find_zone(place)
            if not zone:
                return "Not sure what timezone that is. Try a big city nearby."
            tz_name, label = zone, place.title()

    now = now_in(tz_name)
    if kind == "date":
        where = f" in {label}" if label else ""
        return random.choice([
            f"It's {_fmt_date(now)}{where}.",
            f"Today is {_fmt_date(now)}{where}."])

    t = _fmt_time(now)
    if label:
        reply = f"It's {t} in {label} right now"
        home = now_in(default_tz)
        if home.date() != now.date():
            reply += f" ({now.strftime('%A')})"
        return reply + "."
    return random.choice([
        f"It's {t} right now.",
        f"Right now it's {t}.",
        f"{t} on my clock."])
