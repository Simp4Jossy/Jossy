"""Image generation for Jay, using Pollinations.

Optional: add POLLINATIONS_API_KEY = "..." to config.py (free key from
enter.pollinations.ai). Without a key Jay tries Pollinations' anonymous endpoint,
which may be slow or limited. Technical details never reach the chat.
"""
import re
import time
import random
import threading
import urllib.parse

import requests

try:
    import config
except Exception:
    config = None

MAX_PROMPT = 400
ANON_GAP = 16                    # the anonymous tier allows about one image per 15 seconds
_lock = threading.Lock()
_last = [0.0]

BLOCKED = re.compile(
    r"\b(nude|nudes|naked|nudity|porn\w*|sex\w*|nsfw|erotic\w*|hentai|boobs?|breasts?|"
    r"genitals?|penis|vagina|topless|lingerie|fetish|rape|gore|loli\w*|underage|"
    r"child\s*porn\w*)\b", re.I)

_MESSAGES = {
    "empty": "Tell me what to draw, for example: /imagine a lion wearing a crown",
    "blocked": "I don't make that kind of image.",
    "busy": "I'm making a lot of images right now. Try again in a minute.",
    "key": "The image maker isn't available right now. Please try again later.",
    "generic": "I couldn't make that image right now. Please try again later.",
}


class ImageError(Exception):
    """user_message is safe for the chat; detail is the technical reason."""

    def __init__(self, kind, detail=""):
        self.kind = kind
        self.user_message = _MESSAGES.get(kind, _MESSAGES["generic"])
        self.detail = detail
        super().__init__(self.user_message)


def _key():
    return (getattr(config, "POLLINATIONS_API_KEY", "") or "") if config else ""


def _scrub(text):
    key = _key()
    return str(text).replace(key, "***") if key else str(text)


def status():
    return "Images: " + ("key set" if _key() else "no key (anonymous)")


def clean_prompt(text):
    return " ".join((text or "").split())[:MAX_PROMPT].strip(" .,:;-\"'")


def generate(prompt):
    """Return image bytes. Raises ImageError."""
    prompt = clean_prompt(prompt)
    if not prompt:
        raise ImageError("empty")
    if BLOCKED.search(prompt):
        raise ImageError("blocked")

    q = urllib.parse.quote(prompt)
    seed = random.randint(1, 10 ** 6)
    base = {"model": "flux", "width": 1024, "height": 1024, "seed": seed}
    key = _key()
    attempts = []
    if key:
        url = f"https://gen.pollinations.ai/image/{q}"
        attempts.append((url, dict(base), {"Authorization": f"Bearer {key}"}))
        attempts.append((url, dict(base, key=key), {}))
    attempts.append((f"https://image.pollinations.ai/prompt/{q}",
                     dict(base, nologo="true"), {}))

    kind, detail = "generic", ""
    with _lock:                                  # one image at a time keeps us under the limit
        try:
            for url, params, headers in attempts:
                for _try in range(2):
                    if not headers and "key" not in params:
                        wait = ANON_GAP - (time.time() - _last[0])
                        if wait > 0:
                            time.sleep(wait)
                    try:
                        r = requests.get(url, params=params, headers=headers, timeout=120)
                    except Exception as e:
                        detail = _scrub(e)
                        break
                    finally:
                        _last[0] = time.time()
                    ctype = (r.headers.get("content-type") or "").lower()
                    if r.status_code == 200 and ctype.startswith("image/") and len(r.content) > 1000:
                        return r.content
                    detail = f"HTTP {r.status_code} {ctype}"
                    if r.status_code in (401, 402, 403):
                        kind = "key"
                        break
                    if r.status_code == 429:
                        kind = "busy"
                        time.sleep(ANON_GAP)      # wait out the limit, then try once more
                        continue
                    break
        finally:
            _last[0] = time.time()
    raise ImageError(kind, detail)
