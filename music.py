"""Music for /play: SoundCloud search and download through yt-dlp.

- Skips the 30-second previews SoundCloud shows for paid-only tracks.
- Long tracks and DJ mixes (up to 2 hours) are cut into parts that fit Telegram's
  50 MB upload limit. With ffmpeg the cuts are exact; without it, MP3 files are cut
  at frame boundaries, which also plays fine.
- Technical details go to the console and the owner. People see short messages.
"""
import os
import re
import glob
import math
import shutil
import subprocess

try:
    import yt_dlp
except Exception:
    yt_dlp = None

MAX_SECONDS = 2 * 60 * 60               # longest track I will take
PREVIEW_SECONDS = 35                    # SoundCloud previews are about 30 s
FULL_SONG_SECONDS = 90                  # prefer results at least this long
MAX_PART_BYTES = 45 * 1024 * 1024       # each part sent to Telegram (limit is 50 MB)
MAX_PARTS = 4
MIN_SEGMENT_SECONDS = 60                # shortest piece when cutting with ffmpeg
SEARCH_RESULTS = 6

_MESSAGES = {
    "youtube": "I can't use YouTube links. Send a song name or a SoundCloud link.",
    "unsupported": "I can only use SoundCloud links. Or just send the song name.",
    "missing": "I couldn't find that song. Try adding the artist's name.",
    "previews": "I could only find 30-second previews of that one. Try another version or add the artist's name.",
    "long": "That one is too long. I can do up to 2 hours.",
    "big": "That track is too big for me to send.",
    "private": "That track is private.",
    "region": "That track isn't available from my server's region.",
    "generic": "I couldn't get that song right now. Please try again later.",
}


class MusicError(Exception):
    """user_message is safe for the chat; detail is the real technical reason."""

    def __init__(self, kind, detail=""):
        self.kind = kind
        self.user_message = _MESSAGES.get(kind, _MESSAGES["generic"])
        self.detail = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", str(detail or "")).split())
        super().__init__(self.user_message)


def available():
    return yt_dlp is not None


def classify(e):
    s = str(e).lower()
    if "no video results" in s or "no results" in s:
        return "missing"
    if "unsupported url" in s:
        return "unsupported"
    if "private" in s:
        return "private"
    if "geo" in s or "not available in your country" in s or "not available from your location" in s:
        return "region"
    return "generic"


def _opts(**extra):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 30, "retries": 3, "concurrent_fragment_downloads": 4}
    opts.update(extra)
    return opts


def _extract(target, download=False, **extra):
    try:
        with yt_dlp.YoutubeDL(_opts(**extra)) as ydl:
            return ydl.extract_info(target, download=download)
    except MusicError:
        raise
    except Exception as e:
        raise MusicError(classify(e), detail=str(e))


# ---------------------------------------------------------------
# Finding the track
# ---------------------------------------------------------------
_BAD_WORDS = ("remix", "cover", "slowed", "sped up", "speed up", "nightcore", "8d",
              "reverb", "mashup", "karaoke", "bass boosted")


def _relevance(entry, query):
    """Words of the search found in the title or artist, minus a penalty for remixes etc."""
    text = f"{entry.get('title') or ''} {entry.get('uploader') or ''}".lower()
    q = query.lower()
    score = sum(1 for w in re.findall(r"[a-z0-9']+", q) if len(w) > 1 and w in text)
    for bad in _BAD_WORDS:
        if bad in text and bad not in q:
            score -= 2
    return score


def find_track(query):
    """Returns yt-dlp's info for the best matching full-length track."""
    if yt_dlp is None:
        raise MusicError("generic", detail="yt-dlp is not installed")
    q = query.strip()
    if re.search(r"(youtube\.com|youtu\.be)", q.lower()):
        raise MusicError("youtube")

    if q.lower().startswith(("http://", "https://")):
        if "soundcloud.com" not in q.lower():
            raise MusicError("unsupported")
        info = _extract(q)
        if info and info.get("entries"):
            info = next((e for e in info["entries"] if e), None)
        if not info:
            raise MusicError("missing")
        dur = info.get("duration") or 0
        if 0 < dur <= PREVIEW_SECONDS:
            raise MusicError("previews")
        if dur > MAX_SECONDS:
            raise MusicError("long")
        return info

    found = _extract(f"scsearch{SEARCH_RESULTS}:{q}", extract_flat="in_playlist")
    entries = [e for e in ((found or {}).get("entries") or []) if e]
    if not entries:
        raise MusicError("missing")

    entries.sort(key=lambda e: -_relevance(e, q))      # stable: ties keep SoundCloud's order

    full, short, previews, too_long, last_error = None, None, 0, False, None
    for entry in entries[:SEARCH_RESULTS]:
        try:
            info = entry if entry.get("duration") else _extract(
                entry.get("url") or entry.get("webpage_url"))
        except MusicError as e:               # one bad result should not stop the search
            last_error = e
            continue
        if not info:
            continue
        dur = info.get("duration") or 0
        if dur > MAX_SECONDS:
            too_long = True
        elif dur >= FULL_SONG_SECONDS:
            full = info
            break
        elif dur > PREVIEW_SECONDS and short is None:
            short = info
        elif dur <= PREVIEW_SECONDS:
            previews += 1

    if full or short:
        return full or short
    if too_long:
        raise MusicError("long")
    if previews:
        raise MusicError("previews")
    if last_error:
        raise last_error
    raise MusicError("missing")


# ---------------------------------------------------------------
# Downloading and splitting
# ---------------------------------------------------------------
def _find_file(prefix):
    files = [f for f in glob.glob(f"{prefix}.*")
             if not f.endswith((".part", ".ytdl", ".temp"))]
    return files[0] if files else None


def cleanup(prefix):
    for f in glob.glob(f"{prefix}*"):
        try:
            os.remove(f)
        except Exception:
            pass


def download(info, prefix):
    """Downloads the audio (MP3 when possible, which works without ffmpeg)."""
    url = info.get("webpage_url") or info.get("url")
    _extract(url, download=True, outtmpl=f"{prefix}.%(ext)s",
             format="bestaudio[ext=mp3]/bestaudio",
             max_filesize=MAX_PART_BYTES * MAX_PARTS)
    path = _find_file(prefix)
    if not path:
        raise MusicError("big", detail="no file was produced within the size limit")
    return path


def _find_sync(window):
    """Position of the next MP3 frame header (0xFF 0xE?) in a block of bytes."""
    for i in range(len(window) - 1):
        if window[i] == 0xFF and (window[i + 1] & 0xE0) == 0xE0:
            return i
    return 0


def _split_mp3(path, prefix, size):
    count = math.ceil(size / MAX_PART_BYTES)
    chunk = math.ceil(size / count)
    cuts = [0]
    with open(path, "rb") as f:
        for i in range(1, count):
            pos = i * chunk
            f.seek(pos)
            cuts.append(pos + _find_sync(f.read(65536)))
    cuts.append(size)
    parts = []
    with open(path, "rb") as src:
        for i in range(count):
            out = f"{prefix}_part{i + 1:02d}.mp3"
            src.seek(cuts[i])
            remaining = cuts[i + 1] - cuts[i]
            with open(out, "wb") as dst:
                while remaining > 0:
                    buf = src.read(min(1 << 20, remaining))
                    if not buf:
                        break
                    dst.write(buf)
                    remaining -= len(buf)
            parts.append(out)
    return parts


def _split_ffmpeg(path, prefix, size, duration):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not duration:
        return None
    ext = os.path.splitext(path)[1]
    seconds = max(MIN_SEGMENT_SECONDS, int(MAX_PART_BYTES * 0.9 / (size / duration)))
    try:
        subprocess.run(
            [ffmpeg, "-y", "-i", path, "-f", "segment", "-segment_time", str(seconds),
             "-c", "copy", "-reset_timestamps", "1", f"{prefix}_part%02d{ext}"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
    except Exception as e:
        print(f"ffmpeg split failed: {e}")
        return None
    parts = sorted(glob.glob(f"{prefix}_part*{ext}"))
    return parts or None


def make_parts(path, prefix, duration):
    """Returns [(file, seconds), ...] with every file small enough for Telegram."""
    size = os.path.getsize(path)
    if size <= MAX_PART_BYTES:
        return [(path, duration or 0)]
    if math.ceil(size / MAX_PART_BYTES) > MAX_PARTS:
        raise MusicError("big", detail=f"{size // (1024 * 1024)} MB is over {MAX_PARTS} parts")

    parts = _split_ffmpeg(path, prefix, size, duration)
    if not parts and path.lower().endswith(".mp3"):
        parts = _split_mp3(path, prefix, size)
    if not parts:
        raise MusicError("big", detail="too large and no way to split this format")

    sizes = [os.path.getsize(p) for p in parts]
    if len(parts) > MAX_PARTS or max(sizes) > 49 * 1024 * 1024:
        raise MusicError("big", detail="split parts are still too large")
    total = sum(sizes) or 1
    return [(p, (duration or 0) * s / total) for p, s in zip(parts, sizes)]
