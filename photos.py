"""Real photos for Jay: searches the web for existing pictures (not AI drawings).

Sources, tried in this order until enough pictures are found:
  1. DuckDuckGo images (broad, strict safe-search)
  2. Wikimedia Commons (stable, no limits)
  3. Openverse (free, openly licensed photos)

No API key and no extra packages: only `requests`, which Jay already uses.
Technical details go to the console, never to the chat.
"""
import re
import json
import urllib.parse

import requests

UA = {"User-Agent": ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")}
MAX_BYTES = 9 * 1024 * 1024         # Telegram photos are limited to 10 MB
MIN_BYTES = 8 * 1024                # tiny files are icons or broken pages
TIMEOUT = 10

BLOCKED = re.compile(
    r"\b(nude|nudes|naked|nudity|porn\w*|sex\w*|nsfw|erotic\w*|hentai|boobs?|breasts?|"
    r"genitals?|penis|vagina|topless|lingerie|fetish|rape|gore|loli\w*|underage|"
    r"child\s*porn\w*|dead\s+bod\w*|corpse|beheading|execution)\b", re.I)

_MESSAGES = {
    "empty": "Tell me what to look for, for example: /pic Eiffel Tower at night",
    "blocked": "I don't look for that kind of picture.",
    "none": "I couldn't find real pictures of that.",
}


class PhotoError(Exception):
    def __init__(self, kind, detail=""):
        self.kind = kind
        self.user_message = _MESSAGES.get(kind, _MESSAGES["none"])
        self.detail = detail
        super().__init__(self.user_message)


def clean(text):
    return " ".join((text or "").split())[:120].strip(" .,:;-\"'")


# ---------------------------------------------------------------- sources
def _ddg(q):
    s = requests.Session()
    s.headers.update(UA)
    r = s.get("https://duckduckgo.com/", params={"q": q, "iax": "images", "ia": "images"},
              timeout=TIMEOUT)
    m = re.search(r'vqd=["\']?([\d-]+)', r.text)
    if not m:
        return []
    r = s.get("https://duckduckgo.com/i.js",
              params={"l": "us-en", "o": "json", "q": q, "vqd": m.group(1),
                      "f": ",,,,,", "p": "1"},          # p=1 -> strict safe search
              headers={"Referer": "https://duckduckgo.com/"}, timeout=TIMEOUT)
    return [{"url": x["image"], "title": x.get("title") or ""}
            for x in (r.json().get("results") or [])[:24] if x.get("image")]


def _wikimedia(q):
    r = requests.get(
        "https://commons.wikimedia.org/w/api.php", headers=UA, timeout=TIMEOUT,
        params={"action": "query", "generator": "search", "gsrsearch": f"filetype:bitmap {q}",
                "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo",
                "iiprop": "url|mime", "iiurlwidth": 1280, "format": "json"})
    pages = list(((r.json().get("query") or {}).get("pages") or {}).values())
    pages.sort(key=lambda p: p.get("index", 99))
    out = []
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        url = info.get("thumburl") or info.get("url")
        if url:
            title = re.sub(r"^File:|\.\w+$", "", p.get("title") or "")
            out.append({"url": url, "title": title})
    return out


def _openverse(q):
    r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=TIMEOUT,
                     params={"q": q, "page_size": 20, "mature": "false"})
    return [{"url": x["url"], "title": x.get("title") or ""}
            for x in (r.json().get("results") or []) if x.get("url")]


SOURCES = (("duckduckgo", _ddg), ("wikimedia", _wikimedia), ("openverse", _openverse))


def candidates(q):
    """Yields {'url', 'title'} lazily: the next source is only asked when needed."""
    seen = set()
    for name, fn in SOURCES:
        try:
            found = fn(q)
        except Exception as e:
            print(f"[photos] {name} failed: {e}")
            continue
        for c in found:
            if c["url"] in seen or BLOCKED.search(c["title"]):
                continue
            seen.add(c["url"])
            yield c


# ---------------------------------------------------------------- downloading
def download(url):
    """Image bytes, or None if it is not a usable photo."""
    try:
        host = urllib.parse.urlparse(url).netloc
        r = requests.get(url, headers=dict(UA, Referer=f"https://{host}/"),
                         timeout=TIMEOUT + 4, stream=True)
        ctype = (r.headers.get("content-type") or "").lower()
        if r.status_code != 200 or not ctype.startswith("image/") or any(
                bad in ctype for bad in ("svg", "gif", "tiff", "icon")):
            return None
        data = b""
        for chunk in r.iter_content(64 * 1024):
            data += chunk
            if len(data) > MAX_BYTES:
                return None
        return data if len(data) >= MIN_BYTES else None
    except Exception:
        return None


def iter_images(query, max_tries=16):
    """Yields (bytes, title) for real pictures of `query`, best first."""
    q = clean(query)
    if not q:
        raise PhotoError("empty")
    if BLOCKED.search(q):
        raise PhotoError("blocked")
    tries = 0
    for cand in candidates(q):
        if tries >= max_tries:
            return
        tries += 1
        data = download(cand["url"])
        if data:
            yield data, cand["title"]
