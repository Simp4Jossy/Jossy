"""Who Jay has seen in each group, so /tagall can really mention people.

Telegram does not let a bot list the members of a group (it can only see the admins), so
Jay builds the list himself: he adds everyone who sends a message, joins or is replied to,
and removes people who leave. Saved in members.json, so it survives restarts.

The longer Jay stays in a group, the more complete the list gets.
"""
import json
import os
import threading

FILE = "members.json"
_lock = threading.Lock()
_data = {}                  # {"chat id": {"user id": {"n": first name, "u": username}}}
_dirty = {"v": False, "timer": None}


def _load():
    global _data
    try:
        with open(FILE, "r") as f:
            _data = json.load(f)
    except Exception:
        _data = {}


_load()


def _save_now():
    with _lock:
        _dirty["timer"] = None
        if not _dirty["v"]:
            return
        _dirty["v"] = False
        try:
            text = json.dumps(_data)
        except RuntimeError:
            _dirty["v"] = True
            return
    try:
        with open(FILE + ".tmp", "w") as f:
            f.write(text)
        os.replace(FILE + ".tmp", FILE)
    except Exception as e:
        print(f"[roster] save error: {e}")


def _mark_dirty():
    """Saves a few seconds after the last change, so busy groups do not hammer the disk."""
    _dirty["v"] = True
    if _dirty["timer"] is None:
        t = threading.Timer(15, _save_now)
        t.daemon = True
        _dirty["timer"] = t
        t.start()


def add(chat_id, user):
    """Remember a person in a group. Bots and unknown users are skipped."""
    if user is None or getattr(user, "is_bot", False):
        return
    entry = {"n": (user.first_name or "")[:30], "u": user.username or ""}
    with _lock:
        chat = _data.setdefault(str(chat_id), {})
        if chat.get(str(user.id)) != entry:
            chat[str(user.id)] = entry
            _mark_dirty()


def remove(chat_id, user_id):
    with _lock:
        chat = _data.get(str(chat_id), {})
        if chat.pop(str(user_id), None) is not None:
            _mark_dirty()


def members(chat_id):
    """[(user id, first name)] for everyone Jay knows in this group."""
    with _lock:
        chat = dict(_data.get(str(chat_id), {}))
    return [(int(uid), info.get("n") or "member") for uid, info in chat.items()]


def flush():
    _save_now()
