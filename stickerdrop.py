"""Random sticker drops for Jay: about one sticker every 2 hours in each group.

Drops land at random moments (2 hours, give or take 20%) between 06:00 and 23:50 in
the configured timezone, never at night. The next drop time of every group is saved
in sticker_next.json, so restarting the bot does not cause a burst of stickers.

Stickers come from stickers.py (sticker_list) plus any sticker Jay has seen in a
chat (learned_stickers.json), so it still works if sticker_list is empty.
"""
import json
import random
import threading
import time
import datetime

try:
    from zoneinfo import ZoneInfo
except Exception:          # very old Python
    ZoneInfo = None

STATE_FILE = "sticker_next.json"
LEARNED_FILE = "learned_stickers.json"
INTERVAL = 2 * 60 * 60     # one sticker per 2 hours
JITTER = 0.2               # +/- 20 % so it never feels like a clock
STALE = 30 * 60            # a drop missed by more than this (bot was off) is rescheduled
START_HOUR = 6
END_HOUR, END_MINUTE = 23, 50
TICK = 30                  # seconds between checks
MAX_LEARNED = 300

_lock = threading.Lock()
_warned = {"t": 0}


def _load(path, default):
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    try:
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"[stickerdrop] save error ({path}): {e}")


def learn(file_id):
    """Remember a sticker someone sent, so it can be dropped later."""
    if not file_id:
        return
    with _lock:
        learned = _load(LEARNED_FILE, [])
        if file_id in learned:
            return
        learned.append(file_id)
        _save(LEARNED_FILE, learned[-MAX_LEARNED:])


def _pool(sticker_list):
    pool = list(sticker_list or [])
    pool += _load(LEARNED_FILE, [])
    return pool


def _now_local(tz_name):
    if ZoneInfo:
        try:
            return datetime.datetime.now(ZoneInfo(tz_name))
        except Exception:
            pass
    return datetime.datetime.now()


def _in_hours(dt):
    start = dt.replace(hour=START_HOUR, minute=0, second=0, microsecond=0)
    end = dt.replace(hour=END_HOUR, minute=END_MINUTE, second=0, microsecond=0)
    return start <= dt <= end


def _fix_night(dt):
    """Night is quiet: move a time that falls outside 06:00-23:50 to the next morning."""
    if _in_hours(dt):
        return dt
    day = dt if dt.hour < START_HOUR else dt + datetime.timedelta(days=1)
    morning = day.replace(hour=START_HOUR, minute=0, second=0, microsecond=0)
    return morning + datetime.timedelta(minutes=random.randint(0, 60))


def _next_drop(now_local, seconds):
    return _fix_night(now_local + datetime.timedelta(seconds=seconds)).timestamp()


def _next_regular(now_local):
    return _next_drop(now_local, INTERVAL * random.uniform(1 - JITTER, 1 + JITTER))


def _next_first(now_local):
    """A group seen for the first time gets its first sticker within 10-110 minutes."""
    return _next_drop(now_local, random.uniform(10, 110) * 60)


def _drop(bot, gid, pool):
    """Send one sticker. Returns True if the slot should count as used."""
    if not pool:
        if time.time() - _warned["t"] > 3600:
            _warned["t"] = time.time()
            print("[stickerdrop] no stickers yet: fill stickers.py or let people "
                  "send stickers where Jay is, and he will learn them.")
        return False
    try:
        bot.send_sticker(int(gid), random.choice(pool))
    except Exception as e:
        print(f"[stickerdrop] could not drop in {gid}: {e}")
    return True


def _loop(bot, get_group_ids, sticker_list, tz_name):
    while True:
        try:
            now_local = _now_local(tz_name)
            now = time.time()
            state = _load(STATE_FILE, {})
            changed = False
            pool = _pool(sticker_list)
            for gid in get_group_ids():
                gid = str(gid)
                due = state.get(gid)
                if due is None:
                    state[gid] = _next_first(now_local)
                    changed = True
                elif now >= due:
                    if now - due > STALE or not _in_hours(now_local):
                        state[gid] = _next_regular(now_local)      # missed it: don't burst
                        changed = True
                    elif _drop(bot, gid, pool):
                        state[gid] = _next_regular(now_local)
                        changed = True
                        time.sleep(1)
            if changed:
                _save(STATE_FILE, state)
        except Exception as e:
            print(f"[stickerdrop] loop error: {e}")
        time.sleep(TICK)


def start(bot, get_group_ids, sticker_list, tz_name="Africa/Lagos"):
    """Start the background thread. get_group_ids() returns the current group ids."""
    threading.Thread(
        target=_loop, args=(bot, get_group_ids, sticker_list, tz_name),
        daemon=True, name="stickerdrop").start()
    print("[stickerdrop] started: about 1 sticker per group every 2 hours")
