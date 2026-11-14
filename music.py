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
import concurrent.futures

try:
    import yt_dlp
except Exception:
    yt_dlp = None

MAX_SECONDS = 2 * 60 * 60               # longest track I will take
PREVIEW_SECONDS = 45                    # SoundCloud previews are about 30 s (links)
MIN_SONG_SECONDS = 60                   # search results shorter than this are previews/clips
FULL_SONG_SECONDS = 90                  # prefer results at least this long
MAX_PART_BYTES = 45 * 1024 * 1024       # each part sent to Telegram (limit is 50 MB)
MAX_PARTS = 4
MIN_SEGMENT_SECONDS = 60                # shortest piece when cutting with ffmpeg
SEARCH_RESULTS = 6
YOUTUBE_FALLBACK = True                 # search YouTube when SoundCloud has no playable copy
MAX_TRIES = 8                           # candidates to try before giving up
COOKIES_FILE = "cookies.txt"            # optional: helps if YouTube asks to "confirm you're not a bot"

_MESSAGES = {
    "youtube": "I can't use YouTube links. Send a song name or a SoundCloud link.",
    "unsupported": "I can only use SoundCloud links. Or just send the song name.",
    "missing": "I couldn't find that song. Try adding the artist's name.",
    "previews": "I could only find 30-second previews of that one. Try another version or add the artist's name.",
    "long": "That one is too long. I can do up to 2 hours.",
    "big": "That track is too big for me to send.",
    "private": "That track is private.",
    "region": "That track isn't available from my server's region.",
    "drm": "I couldn't find a playable copy of that song. Try adding the artist's name.",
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
    if "drm" in s:
        return "drm"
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


def download(info, prefix, src="soundcloud"):
    """Downloads the audio. YouTube gives m4a (fast, no conversion); SoundCloud prefers mp3.
    Also fills in album / artist / track when the site knows them."""
    url = info.get("webpage_url") or info.get("url")
    extra = {}
    if src == "youtube":
        fmt = "bestaudio[ext=m4a]/bestaudio"
        if os.path.exists(COOKIES_FILE):
            extra["cookiefile"] = COOKIES_FILE
    else:
        fmt = "bestaudio[ext=mp3]/bestaudio"
    full = _extract(url, download=True, outtmpl=f"{prefix}.%(ext)s", format=fmt,
                    max_filesize=MAX_PART_BYTES * MAX_PARTS, **extra)
    for k in ("album", "artist", "track", "release_year"):
        if full and full.get(k) and not info.get(k):
            info[k] = full[k]
    path = _find_file(prefix)
    if not path:
        raise MusicError("big", detail="no file was produced within the size limit")
    # Anything that is not mp3/m4a (webm, opus...) becomes an mp3 so it plays as music
    if not path.lower().endswith((".mp3", ".m4a")) and shutil.which("ffmpeg"):
        out = f"{prefix}_conv.mp3"
        try:
            subprocess.run([shutil.which("ffmpeg"), "-y", "-i", path, "-vn",
                            "-c:a", "libmp3lame", "-q:a", "3", out],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=300)
            os.remove(path)
            path = out
        except Exception as e:
            print(f"ffmpeg convert failed: {e}")
    return path


# ---------------------------------------------------------------
# Finding the EXACT song: rank every candidate, then download the best
# ---------------------------------------------------------------
# Never wanted unless the person typed the word themselves
HARD_BLOCK = re.compile(
    r"\b(slowed|sped\s*up|speed\s*up|nightcore|8d|reverb|bass\s*boosted|mashup|karaoke|"
    r"cover|chopped|screwed|tiktok\s*version)\b", re.I)
# Allowed as a last resort, but ranked below the original
SOFT_BAD = re.compile(
    r"\b(remix|live|instrumental|acoustic|edit|version|extended|lofi|lo-fi|reprise|"
    r"demo|snippet|preview|teaser|clip|shorts?)\b", re.I)
_STOP = {"the", "a", "an", "by", "feat", "ft", "official", "audio", "song", "music", "and", "of"}


def parse_query(q):
    """'runaway by aurora' -> ('runaway', 'aurora'). Also 'artist - title' as ('title', 'artist')."""
    m = re.match(r"^(?P<t>.+?)\s+by\s+(?P<a>.+)$", q, re.I)
    if m:
        return m.group("t").strip(), m.group("a").strip()
    m = re.match(r"^(?P<a>.+?)\s+[-–—]\s+(?P<t>.+)$", q)
    if m:
        return m.group("t").strip(), m.group("a").strip()
    return q, ""


def _words(s):
    return [w for w in re.findall(r"[a-z0-9']+", (s or "").lower())
            if w not in _STOP and (len(w) > 1 or w.isdigit())]


def _score(entry, q, title_q, artist_q):
    etitle = (entry.get("title") or "").lower()
    up = (entry.get("uploader") or entry.get("channel") or "").lower()
    both = f"{etitle} {up}"
    qlow = q.lower()
    s = 0.0
    tw, aw = _words(title_q), _words(artist_q)
    if tw:
        s += 4 * sum(w in etitle for w in tw) / len(tw)
    if aw:
        s += 3 * sum(w in both for w in aw) / len(aw)
        if all(w in up for w in aw):
            s += 2                                   # uploaded by the artist
    if up.endswith("- topic"):
        s += 3                                       # YouTube's own studio-audio channel
    if "vevo" in up:
        s += 1.5
    if re.search(r"official\s+(audio|music|video|lyric)", etitle):
        s += 1
    if entry.get("channel_is_verified") or entry.get("uploader_verified"):
        s += 1
    for word in set(w.lower() for w in SOFT_BAD.findall(both)):
        if word not in qlow:
            s -= 3
    dur = entry.get("duration") or 0
    if dur:
        if 100 <= dur <= 420:
            s += 1
        elif dur > 600 and "mix" not in qlow:
            s -= 3
    return s


def _search(kind, q, n, src):
    """(entries, error). Never raises, so one site being down does not stop the other."""
    extra = {"socket_timeout": 12}
    if src == "youtube" and os.path.exists(COOKIES_FILE):
        extra["cookiefile"] = COOKIES_FILE
    try:
        found = _extract(f"{kind}{n}:{q}", extract_flat="in_playlist", **extra)
    except MusicError as e:
        return [], e
    entries = [e for e in ((found or {}).get("entries") or []) if e]
    for e in entries:
        e["_src"] = src
    return entries, None


def fetch(query, prefix):
    """Returns (info, file_path) for the best, original, full-length version.
    SoundCloud and YouTube are searched at the same time; a DRM-locked, preview-only or
    broken result never ends the search, the next best one is tried."""
    if yt_dlp is None:
        raise MusicError("generic", detail="yt-dlp is not installed")
    q = query.strip()

    if q.lower().startswith(("http://", "https://")) or re.search(r"(youtube\.com|youtu\.be)", q.lower()):
        info = find_track(q)                      # links keep the old, strict behaviour
        return info, download(info, prefix)

    title_q, artist_q = parse_query(q)
    plain = f"{title_q} {artist_q}".strip()
    errors, entries = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(_search, "scsearch", plain, SEARCH_RESULTS + 2, "soundcloud")]
        if YOUTUBE_FALLBACK:
            jobs.append(pool.submit(_search, "ytsearch", f"{plain} official audio", 6, "youtube"))
        for j in jobs:
            got, err = j.result()
            entries += got
            if err:
                errors.append(err)

    qlow = q.lower()
    ranked, seen, previews, too_long = [], set(), 0, False
    for entry in entries:
        url = entry.get("webpage_url") or entry.get("url")
        text = f"{entry.get('title') or ''} {entry.get('uploader') or ''}"
        if not url or url in seen:
            continue
        seen.add(url)
        bad = HARD_BLOCK.search(text)
        if bad and bad.group(0).lower() not in qlow:
            continue                              # slowed, sped up, nightcore, cover...
        dur = entry.get("duration") or 0
        if dur > MAX_SECONDS:
            too_long = True
            continue
        if 0 < dur < MIN_SONG_SECONDS:
            previews += 1
            continue
        ranked.append((_score(entry, q, title_q, artist_q), entry))
    ranked.sort(key=lambda x: -x[0])              # stable: ties keep search order

    tries = 0
    for score, entry in ranked:
        if tries >= MAX_TRIES:
            break
        tries += 1
        src = entry.get("_src", "soundcloud")
        url = entry.get("webpage_url") or entry.get("url")
        try:
            info = entry if entry.get("duration") else _extract(url)
            if not info:
                continue
            info.setdefault("webpage_url", url)
            path = download(info, prefix, src=src)
            # A SoundCloud preview reports the full length but the file is only ~30 s
            dur = info.get("duration") or 0
            if dur > 90 and os.path.getsize(path) < dur * 6000:
                raise MusicError("previews", detail="downloaded file is only a preview")
            return info, path
        except MusicError as e:
            print(f"Music: skipped one result ({src}, {e.kind}, score {score:.1f}): {e.detail[:160]}")
            errors.append(e)
            cleanup(prefix)

    if too_long and not errors:
        raise MusicError("long")
    if previews and not tries:
        raise MusicError("previews")
    real = [e for e in errors if e.kind not in ("drm", "missing", "previews")]
    if real:
        raise real[0]
    if errors or tries:
        raise MusicError("drm", detail="every result was locked, a preview, or unavailable")
    raise MusicError("missing")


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
