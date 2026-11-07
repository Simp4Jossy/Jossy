"""Downloads for /play (audio) and /yt (video), using yt-dlp.

If YouTube blocks the server with "Sign in to confirm you're not a bot", put a
cookies.txt file (exported from a throwaway Google account) next to bot.py.
Technical details are printed to the console; people only see short messages.
"""
import os
import glob
import shutil

try:
    import yt_dlp
except Exception:
    yt_dlp = None

COOKIES_FILE = "cookies.txt"
MAX_UPLOAD_BYTES = 49 * 1024 * 1024      # Telegram bots can upload up to 50 MB
MAX_AUDIO_SECONDS = 15 * 60
MAX_VIDEO_SECONDS = 20 * 60

_MESSAGES = {
    "blocked": "YouTube is blocking downloads from this server right now. Please try again later.",
    "age": "That video is age-restricted, so I can't download it.",
    "private": "That video is private or members-only.",
    "unavailable": "That video is unavailable. It may have been removed or blocked in my region.",
    "live": "I can't download live streams.",
    "big": "That video is too big for Telegram (50 MB limit). Try a shorter one.",
    "missing": "I couldn't find anything for that.",
    "generic": "I couldn't download that one. Try another link.",
}


class MediaError(Exception):
    """An error whose message is safe to show to people."""

    def __init__(self, kind, message=None):
        self.kind = kind
        self.user_message = message or _MESSAGES.get(kind, _MESSAGES["generic"])
        super().__init__(self.user_message)


def available():
    return yt_dlp is not None


def status():
    """One line for the owner's /stats."""
    return "YouTube cookies: " + ("found" if os.path.exists(COOKIES_FILE) else "not added")


def classify(e):
    s = str(e).lower()
    if "confirm your age" in s or "age-restricted" in s or "age restricted" in s:
        return "age"
    if "not a bot" in s or "sign in to confirm" in s:
        return "blocked"
    if ("private video" in s or "members-only" in s or "members only" in s
            or "join this channel" in s):
        return "private"
    if "live event" in s or "is live" in s or "premieres in" in s:
        return "live"
    if "no video results" in s or "no results" in s:
        return "missing"
    if ("unavailable" in s or "has been removed" in s or "not available" in s
            or "copyright" in s):
        return "unavailable"
    return "generic"


def _wrap(e):
    return e if isinstance(e, MediaError) else MediaError(classify(e))


def _require():
    if yt_dlp is None:
        raise MediaError("generic", "Downloads are not installed on this server.")


def _opts(ipv4=False, **extra):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 30, "retries": 3}
    if os.path.exists(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    if ipv4:
        opts["source_address"] = "0.0.0.0"     # force IPv4, which is flagged less often
    opts.update(extra)
    return opts


def _with_retry(action):
    """Run action(ipv4); if YouTube shows the bot check, try once more over IPv4."""
    last = None
    for ipv4 in (False, True):
        try:
            return action(ipv4)
        except MediaError:
            raise
        except Exception as e:
            last = e
            if classify(e) != "blocked":
                break
    raise _wrap(last)


def _target(query):
    q = query.strip()
    return q if q.lower().startswith(("http://", "https://")) else f"ytsearch1:{q}"


def _probe(target):
    """Look the video up without downloading it."""
    def go(ipv4):
        with yt_dlp.YoutubeDL(_opts(ipv4, skip_download=True)) as ydl:
            return ydl.extract_info(target, download=False)
    info = _with_retry(go)
    if info and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        info = entries[0] if entries else None
    if not info:
        raise MediaError("missing")
    return info


def _check(info, max_seconds):
    if info.get("is_live"):
        raise MediaError("live")
    duration = info.get("duration")
    if duration and duration > max_seconds:
        raise MediaError(
            "long", f"That one is too long. I can do up to {max_seconds // 60} minutes.")


def _page_url(info):
    if info.get("webpage_url"):
        return info["webpage_url"]
    if info.get("id"):
        return f"https://www.youtube.com/watch?v={info['id']}"
    raise MediaError("missing")


def _download(url, prefix, fmt, extra=None):
    def go(ipv4):
        opts = _opts(ipv4, outtmpl=f"{prefix}.%(ext)s", format=fmt,
                     max_filesize=MAX_UPLOAD_BYTES, **(extra or {}))
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)
    return _with_retry(go)


def _find_file(prefix):
    files = [f for f in glob.glob(f"{prefix}.*")
             if not f.endswith((".part", ".ytdl", ".temp"))]
    return files[0] if files else None


def cleanup(prefix):
    for f in glob.glob(f"{prefix}.*"):
        try:
            os.remove(f)
        except Exception:
            pass


def download_audio(query, prefix):
    """Returns (file path, info). Raises MediaError with a friendly message."""
    _require()
    info = _probe(_target(query))
    _check(info, MAX_AUDIO_SECONDS)
    full = _download(_page_url(info), prefix, "bestaudio[ext=m4a]/bestaudio/best")
    path = _find_file(prefix)
    if not path or os.path.getsize(path) > MAX_UPLOAD_BYTES:
        cleanup(prefix)
        raise MediaError("big")
    return path, (full or info)


def download_video(query, prefix):
    """Returns (file path, info). Tries 720p, then 480p, then 360p to fit 50 MB."""
    _require()
    info = _probe(_target(query))
    _check(info, MAX_VIDEO_SECONDS)
    url = _page_url(info)
    have_ffmpeg = shutil.which("ffmpeg") is not None

    for height in (720, 480, 360):
        if have_ffmpeg:
            fmt = (f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
                   f"b[height<={height}][ext=mp4]/b[height<={height}]")
            extra = {"merge_output_format": "mp4"}
        else:
            fmt = f"b[height<={height}][ext=mp4]/b[height<={height}]"
            extra = {}
        full = _download(url, prefix, fmt, extra)
        path = _find_file(prefix)
        if path and os.path.getsize(path) <= MAX_UPLOAD_BYTES:
            return path, (full or info)
        cleanup(prefix)                      # too big (or skipped): try a lower quality
    raise MediaError("big")
