import os
import re
import html
import time
import threading
import datetime
import requests

try:
    import config
except Exception:
    config = None

try:
    import timeutil
except Exception:
    timeutil = None

USER_IDS_FILE = "users.txt"
API_URL = "https://labs.bible.org/api/"

# (time in your timezone, heading). The timezone is TIMEZONE in config.py
SLOTS = [
    ("09:00", "🌅 <b>Morning Devotion</b>"),
    ("14:00", "☀️ <b>Afternoon Reflection</b>"),
    ("20:00", "🌙 <b>Night Peace</b>"),
]

FALLBACK = ("Philippians 4:13", "I can do all things through Christ who strengthens me.")


# ---------------------------------------------------------------
# Saved users
# ---------------------------------------------------------------
def load_users():
    if not os.path.exists(USER_IDS_FILE):
        return set()
    with open(USER_IDS_FILE, "r") as f:
        return set(line.strip() for line in f if line.strip())


def save_user(user_id):
    users = load_users()
    if str(user_id) not in users:
        with open(USER_IDS_FILE, "a") as f:
            f.write(f"{user_id}\n")


# ---------------------------------------------------------------
# Formatting: the verse is shown as a Telegram quote block
# ---------------------------------------------------------------
def _clean(raw):
    raw = re.sub(r"<b>.*?</b>", "", raw or "", flags=re.S)   # section headings
    raw = re.sub(r"<[^>]+>", "", raw)
    return " ".join(html.unescape(raw).split()).strip(' "')


def format_verse_html(reference, text):
    return (f"📖 <b>{html.escape(reference, quote=False)}</b>\n"
            f"<blockquote>{html.escape(text, quote=False)}</blockquote>")


def _from_api(params):
    r = requests.get(API_URL, params=params, timeout=10)
    if r.status_code != 200:
        return None
    data = r.json()
    if not isinstance(data, list) or not data:
        return None
    first, last = data[0], data[-1]
    ref = f"{first['bookname']} {first['chapter']}:{first['verse']}"
    if len(data) > 1 and last["chapter"] == first["chapter"]:
        ref += f"-{last['verse']}"
    text = " ".join(_clean(v.get("text", "")) for v in data)
    return ref, text.strip()


def fetch_random_verse():
    """Returns a ready-to-send HTML string with the verse in a quote block."""
    try:
        found = _from_api({"passage": "random", "type": "json"})
        if found and found[1]:
            return format_verse_html(*found)
    except Exception as e:
        print(f"Error fetching verse: {e}")
    return format_verse_html(*FALLBACK)


# ---------------------------------------------------------------
# Looking up a verse by reference ("Matthew 11:25")
# ---------------------------------------------------------------
_BOOKS = [
    "Song of Solomon", "Song of Songs", "Genesis", "Exodus", "Leviticus", "Numbers",
    "Deuteronomy", "Joshua", "Judges", "Ruth", "Samuel", "Kings", "Chronicles",
    "Ezra", "Nehemiah", "Esther", "Job", "Psalms", "Psalm", "Proverbs",
    "Ecclesiastes", "Isaiah", "Jeremiah", "Lamentations", "Ezekiel", "Daniel",
    "Hosea", "Joel", "Amos", "Obadiah", "Jonah", "Micah", "Nahum", "Habakkuk",
    "Zephaniah", "Haggai", "Zechariah", "Malachi", "Matthew", "Mark", "Luke",
    "John", "Acts", "Romans", "Corinthians", "Galatians", "Ephesians",
    "Philippians", "Colossians", "Thessalonians", "Timothy", "Titus", "Philemon",
    "Hebrews", "James", "Peter", "Jude", "Revelation", "Revelations",
]
_BOOKS.sort(key=len, reverse=True)

BIBLE_REF_PATTERN = re.compile(
    r"\b((?:[123]\s*)?(?:" + "|".join(re.escape(b) for b in _BOOKS) + r"))"
    r"\s+(\d{1,3})\s*:\s*(\d{1,3})(?:\s*[-\u2013]\s*(\d{1,3}))?\b",
    re.IGNORECASE)


def find_reference(text):
    """Return a clean reference like 'Matthew 11:25' if the text contains one."""
    m = BIBLE_REF_PATTERN.search(text or "")
    if not m:
        return None
    book = " ".join(m.group(1).split()).title().replace("Of", "of")
    ref = f"{book} {m.group(2)}:{m.group(3)}"
    if m.group(4):
        ref += f"-{m.group(4)}"
    return ref


def lookup_verse(reference):
    """Return (reference, text) for a verse, or None."""
    try:
        found = _from_api({"passage": reference, "type": "json"})
        if found and found[1]:
            return found
    except Exception as e:
        print(f"Verse lookup error: {e}")
    return None


# ---------------------------------------------------------------
# Daily verses
# ---------------------------------------------------------------
def broadcast_verse(bot, header_title):
    """Sends a verse to every saved user. Accepts *markdown* or <b>html</b> headings."""
    users = load_users()
    if not users:
        print("No users registered for broadcast.")
        return

    header = re.sub(r"\*(.+?)\*", r"<b>\1</b>", header_title)
    full_message = f"{header}\n\n{fetch_random_verse()}"

    for user_id in users:
        try:
            bot.send_message(user_id, full_message, parse_mode="HTML")
            time.sleep(0.3)  # respect Telegram rate limits
        except Exception as e:
            print(f"Failed to send broadcast to {user_id}: {e}")


def _now():
    tz = getattr(config, "TIMEZONE", "Africa/Lagos") if config else "Africa/Lagos"
    if timeutil:
        return timeutil.now_in(tz)
    return datetime.datetime.now()


def due_slot(now, fired):
    """Return (time, heading) if a slot started in the last 10 minutes and has not run today."""
    today = now.strftime("%Y-%m-%d")
    minutes_now = now.hour * 60 + now.minute
    for hm, heading in SLOTS:
        h, m = map(int, hm.split(":"))
        start = h * 60 + m
        if start <= minutes_now < start + 10 and (today, hm) not in fired:
            return hm, heading
    return None


def run_scheduler(bot):
    fired = set()
    while True:
        try:
            now = _now()
            slot = due_slot(now, fired)
            if slot:
                fired.add((now.strftime("%Y-%m-%d"), slot[0]))
                broadcast_verse(bot, slot[1])
            today = now.strftime("%Y-%m-%d")
            fired = {k for k in fired if k[0] == today}
        except Exception as e:
            print(f"Scheduler error: {e}")
        time.sleep(20)


def start_scheduler_thread(bot):
    """Starts the daily verse scheduler in a background thread."""
    threading.Thread(target=run_scheduler, args=(bot,), daemon=True).start()
