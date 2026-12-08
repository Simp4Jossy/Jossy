"""Song lyrics for Jay.

Looks the lyrics up on LRCLIB (free, no key needed) and falls back to lyrics.ovh.
The result is shown in a collapsible ("expandable") quote right under the song, so a
long song does not flood the chat: people tap the quote to open it.

No extra packages: only `requests`, which Jay already uses. Errors are printed to the
console and never shown in the chat; if nothing is found, Jay simply sends no lyrics.
"""
import re
import html
import urllib.parse

import requests

UA = {"User-Agent": "JayBot/1.0 (Telegram music bot)"}
TIMEOUT = 8
MAX_CHARS = 3400           # a Telegram message holds 4096 characters in total

_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*(?:official|lyric|audio|video|visuali[sz]er|remaster|hd|hq|"
    r"explicit|clean|music|mv)[^\)\]]*[\)\]]", re.I)
_TIMESTAMP = re.compile(r"^\s*\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]\s*", re.M)


def clean_title(title):
    """'Love Songs (Official Music Video)' -> 'Love Songs'."""
    t = _NOISE.sub("", title or "")
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft)\.?[^\)\]]*[\)\]]", "", t, flags=re.I)
    return " ".join(t.split()).strip(" -–—")


def _plain(item):
    """The plain lyrics of an LRCLIB result, or None (instrumental / empty)."""
    if not item or item.get("instrumental"):
        return None
    text = (item.get("plainLyrics") or "").strip()
    if not text and item.get("syncedLyrics"):
        text = _TIMESTAMP.sub("", item["syncedLyrics"]).strip()
    return text or None


def _lrclib(artist, title, duration):
    try:
        r = requests.get("https://lrclib.net/api/get", headers=UA, timeout=TIMEOUT,
                         params={k: v for k, v in (("artist_name", artist), ("track_name", title),
                                                   ("duration", duration or None)) if v})
        if r.status_code == 200:
            text = _plain(r.json())
            if text:
                return text
        r = requests.get("https://lrclib.net/api/search", headers=UA, timeout=TIMEOUT,
                         params={"q": f"{artist} {title}".strip()})
        results = r.json() if r.status_code == 200 else []
        if duration:                                  # prefer the same recording
            results.sort(key=lambda x: abs((x.get("duration") or 0) - duration))
        for item in results[:5]:
            text = _plain(item)
            if text:
                return text
    except Exception as e:
        print(f"[lyrics] LRCLIB failed: {e}")
    return None


def _ovh(artist, title):
    if not artist:
        return None
    try:
        url = "https://api.lyrics.ovh/v1/{}/{}".format(
            urllib.parse.quote(artist, safe=""), urllib.parse.quote(title, safe=""))
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        if r.status_code == 200:
            return (r.json().get("lyrics") or "").strip() or None
    except Exception as e:
        print(f"[lyrics] lyrics.ovh failed: {e}")
    return None


def find(artist, title, duration=0):
    """Plain-text lyrics, or None when nothing was found."""
    title = clean_title(title)
    artist = clean_title(artist)
    if not title:
        return None
    text = _lrclib(artist, title, int(duration or 0)) or _ovh(artist, title)
    if not text:
        return None
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def format_message(track, artist, text):
    """HTML for one message: a heading and the lyrics in an expandable quote."""
    esc = lambda s: html.escape(str(s), quote=False)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0].rstrip() + "\n…"
    head = f"🎤 <b>{esc(track)}</b>" + (f" — {esc(artist)}" if artist else "")
    return f"{head}\n<blockquote expandable>{esc(text)}</blockquote>"
