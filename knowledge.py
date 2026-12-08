"""Live facts for Jay: currency conversion and web look-ups.

Jay's AI brain has no clock and no internet, so it guesses prices, rates and counts.
This module finds the real answer FIRST and hands it to him as a line of context, so he
only has to say it in his own words.

  * Currency ("46$ to naira", "dollar rate"): exact maths on a free live rate feed.
  * Other facts ("how many songs has Davido released", "price of Telegram Premium for a
    year"): a grounded web search through Gemini or Claude, whichever key is configured.

lookup(text) returns a ready-made context line, or None when the message is plain chat.
It never raises: if the internet or the AI search is down, Jay is told not to guess.
"""
import datetime
import re
import time

import requests

try:
    import llm
except Exception:              # keeps selftests importable without the AI module
    llm = None

# ---------------------------------------------------------------- currency
CURRENCIES = {
    "usd": "USD", "$": "USD", "dollar": "USD", "dollars": "USD", "buck": "USD", "bucks": "USD",
    "dolla": "USD", "dollas": "USD",
    "ngn": "NGN", "naira": "NGN", "niara": "NGN", "₦": "NGN",
    "gbp": "GBP", "£": "GBP", "pound": "GBP", "pounds": "GBP", "quid": "GBP",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR",
    "cad": "CAD", "ghs": "GHS", "cedi": "GHS", "cedis": "GHS",
    "zar": "ZAR", "rand": "ZAR", "kes": "KES", "inr": "INR", "rupee": "INR", "rupees": "INR",
    "cny": "CNY", "yuan": "CNY", "rmb": "CNY", "jpy": "JPY", "yen": "JPY",
    "aed": "AED", "dirham": "AED", "dirhams": "AED", "xof": "XOF", "cfa": "XOF",
}
_CUR = "|".join(re.escape(k) for k in sorted(CURRENCIES, key=len, reverse=True))
_NUM = r"\d[\d,]*(?:\.\d+)?"
AMOUNT_RX = re.compile(
    rf"(?:(?P<sym>[$£€₦])\s*(?P<a1>{_NUM})\s*(?P<k1>[km](?![a-z]))?"
    rf"|(?P<a2>{_NUM})\s*(?P<k2>[km](?![a-z]))?\s*(?P<c>{_CUR})(?![a-z]))", re.I)
TARGET_RX = re.compile(
    rf"(?:\bto\b|\bin\b|\binto\b|=|->|\bequals?\b|\bis\b)\s*(?:how\s+much\s+)?(?:in\s+)?"
    rf"(?P<to>{_CUR})(?![a-z])", re.I)
RATE_RX = re.compile(
    r"\b(?P<c>dollar|dollars|usd|pound|pounds|gbp|euro|euros|eur|cad|cedi|cedis)\b"
    r"[^.?!]{0,20}\b(?:rate|exchange|worth|going for|price)\b"
    r"|\b(?:rate|exchange)\b[^.?!]{0,20}\b(?P<c2>dollar|dollars|usd|pound|pounds|gbp|euro|euros|eur)\b",
    re.I)
_RATES = {"t": 0.0, "rates": None, "date": ""}


def _rates():
    """Live rates against the dollar, cached for an hour. None if the feed is down."""
    if _RATES["rates"] and time.time() - _RATES["t"] < 3600:
        return _RATES["rates"], _RATES["date"]
    try:
        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=8)
        d = r.json()
        if d.get("result") == "success" and d.get("rates"):
            _RATES.update(t=time.time(), rates=d["rates"],
                          date=(d.get("time_last_update_utc") or "")[:16])
            return _RATES["rates"], _RATES["date"]
    except Exception as e:
        print(f"[knowledge] rate feed error: {e}")
    return (_RATES["rates"], _RATES["date"]) if _RATES["rates"] else (None, "")


def parse_conversion(text):
    """'46$ to naira' -> (46.0, 'USD', 'NGN'). 'dollar rate' -> (1.0, 'USD', 'NGN')."""
    t = text or ""
    m = AMOUNT_RX.search(t)
    if m:
        raw = (m.group("a1") or m.group("a2") or "").replace(",", "")
        mult = {"k": 1e3, "m": 1e6}.get((m.group("k1") or m.group("k2") or "").lower(), 1)
        cur = CURRENCIES.get((m.group("sym") or m.group("c") or "").lower())
        tgt = TARGET_RX.search(t, m.end())
        if raw and cur and tgt:
            to = CURRENCIES.get(tgt.group("to").lower())
            if to and to != cur:
                try:
                    return float(raw) * mult, cur, to
                except ValueError:
                    return None
    r = RATE_RX.search(t)
    if r:
        cur = CURRENCIES.get((r.group("c") or r.group("c2") or "").lower())
        if cur and cur != "NGN":
            return 1.0, cur, "NGN"
    return None


def convert(text):
    """A context line with the exact conversion, or None if this is not a conversion."""
    parsed = parse_conversion(text)
    if not parsed:
        return None
    amount, src, dst = parsed
    rates, date = _rates()
    if not rates or src not in rates or dst not in rates:
        return None
    rate = rates[dst] / rates[src]
    out = amount * rate
    fmt = (lambda v: f"{v:,.0f}") if dst in ("NGN", "JPY", "XOF") else (lambda v: f"{v:,.2f}")
    note = (" This is the official market rate; the street rate in Nigeria can differ a "
            "little." if "NGN" in (src, dst) else "")
    return (f"Exact conversion: {amount:,.2f} {src} = {fmt(out)} {dst} "
            f"(1 {src} = {rate:,.2f} {dst}, live rate as of {date or 'today'}).{note}")


# ---------------------------------------------------------------- web facts
QUESTION_RX = re.compile(
    r"\b(how\s+many|how\s+much|how\s+(?:old|tall|long|far|big)\s+(?:is|are|was)|price|prices|"
    r"cost|costs|worth|net\s*worth|salary|rate|released?|discography|albums?|songs?|"
    r"latest|newest|current(?:ly)?|right\s+now|today|tonight|news|score|results?|"
    r"who\s+(?:won|is|are|was|owns|plays|sings)|when\s+(?:did|was|is|does|will)|"
    r"what\s+(?:year|date|time)|population|capital\s+of|subscription|premium|"
    r"weather|fixture|standings?|ranking|champion|winner|trending|box\s*office)\b", re.I)
ABOUT_JAY_RX = re.compile(
    r"\b(?:do|did|are|have|can|will|would|were|r)\s+(?:you|u)\b|"
    r"\b(?:your|ur)\s+(?:name|age|dad|mum|mom|family|sister|brother|birthday|voice|number)\b|"
    r"\bhow\s+(?:old|tall)\s+(?:are|r)\s+(?:you|u)\b", re.I)
SKIP_RX = re.compile(r"^\s*(?:/|play\b|sing\b|draw\b|tag\b|ping\b)", re.I)
_BAD = {"t": 0.0}


def needs_lookup(text):
    t = " ".join((text or "").split())
    if len(t) < 12 or len(t) > 300 or SKIP_RX.search(t) or ABOUT_JAY_RX.search(t):
        return False
    asks = "?" in t or re.match(
        r"^(?:how|what|whats|what's|who|when|where|which|is|are|does|do|tell|give|show)\b", t, re.I)
    return bool(asks and QUESTION_RX.search(t))


def _today():
    return datetime.date.today().strftime("%A, %d %B %Y")


def _prompt(question):
    return (f"Today is {_today()}. Use web search and answer this with current, correct "
            "facts. Give the exact figure and say which date or year it is from. At most "
            "two short sentences, no preamble, no links, no markdown. If sources disagree, "
            f"give the range. Question: {question}")


def _ask_gemini(question):
    if not llm:
        return None
    for key in llm._keys("GEMINI_API_KEY"):
        for model in llm.GEMINI_MODELS:
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    params={"key": key},
                    json={"contents": [{"role": "user", "parts": [{"text": _prompt(question)}]}],
                          "tools": [{"google_search": {}}],
                          "generationConfig": {"temperature": 0.2, "maxOutputTokens": 300}},
                    timeout=20)
                if r.status_code != 200:
                    print(f"[knowledge] gemini {model}: {r.status_code} {r.text[:120]}")
                    continue
                parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                text = " ".join(p.get("text", "") for p in parts).strip()
                if text:
                    return text
            except Exception as e:
                print(f"[knowledge] gemini error: {e}")
    return None


def _ask_claude(question):
    if not llm:
        return None
    for key in llm._keys("ANTHROPIC_API_KEY"):
        for model in llm.ANTHROPIC_MODELS:
            try:
                r = requests.post(
                    llm.ANTHROPIC_URL,
                    headers={"x-api-key": key, "anthropic-version": llm.ANTHROPIC_VERSION,
                             "content-type": "application/json"},
                    json={"model": model, "max_tokens": 400,
                          "tools": [{"type": "web_search_20250305", "name": "web_search",
                                     "max_uses": 2}],
                          "messages": [{"role": "user", "content": _prompt(question)}]},
                    timeout=40)
                if r.status_code != 200:
                    print(f"[knowledge] claude {model}: {r.status_code} {r.text[:120]}")
                    continue
                blocks = r.json().get("content") or []
                text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                text = " ".join(text.split())
                if text:
                    return text
            except Exception as e:
                print(f"[knowledge] claude error: {e}")
    return None


def web_answer(question):
    """A short, current answer from a grounded web search, or None."""
    if time.time() < _BAD["t"]:                  # search was down a moment ago: do not wait again
        return None
    text = _ask_gemini(question) or _ask_claude(question)
    if not text:
        _BAD["t"] = time.time() + 120
        return None
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text).replace("**", "")
    return " ".join(text.split())[:700]


def lookup(text):
    """Context line for Jay's brain, or None when the message needs no look-up."""
    try:
        line = convert(text)
        if line:
            return f"[Looked up just now (exact, use these figures): {line}]"
        if needs_lookup(text):
            ans = web_answer(text)
            if ans:
                ans = ans.replace("[", "(").replace("]", ")")
                return ("[Looked up just now on the web (reliable, use these figures and "
                        f"keep the date if it matters): {ans}]")
            return ("[A live look-up was tried and failed. Do NOT guess any price, count, "
                    "rate, date or news. Say casually that you can't check it right now.]")
    except Exception as e:
        print(f"[knowledge] lookup error: {e}")
    return None
