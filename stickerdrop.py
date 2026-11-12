"""Random sticker drops for Jay.

Every day each group gets 10 to 14 stickers, spread from the moment Jay starts
(or 06:00) until about 23:50 in the configured timezone. The day's plan is saved
in sticker_plan.json, so restarting the bot does not lose or repeat drops.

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

PLAN_FILE = "sticker_plan.json"
LEARNED_FILE = "learned_stickers.json"
MIN_PER_DAY = 10
MAX_PER_DAY = 14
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


def _make_times(now_local):
    """10-14 evenly spread, slightly random times (epoch seconds) for the rest of today."""
    n = random.randint(MIN_PER_DAY, MAX_PER_DAY)
    day_start = now_local.replace(hour=START_HOUR, minute=0, second=0, microsecond=0)
    day_end = now_local.replace(hour=END_HOUR, minute=END_MINUTE, second=0, microsecond=0)
    start = max(now_local + datetime.timedelta(seconds=60), day_start)
    if start >= day_end:                       # started very late: still do the full count
        day_end = start + datetime.timedelta(minutes=45)
    span = (day_end - start).total_seconds()
    slot = span / n
    t0 = start.timestamp()
    return [t0 + i * slot + random.uniform(0.15, 0.85) * slot for i in range(n)]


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
            today = now_local.date().isoformat()
            plan = _load(PLAN_FILE, {})
            if plan.get("date") != today:
                plan = {"date": today, "groups": {}}

            changed = False
            pool = _pool(sticker_list)
            for gid in get_group_ids():
                gid = str(gid)
                entry = plan["groups"].get(gid)
                if entry is None:
                    entry = {"times": _make_times(now_local), "done": 0}
                    plan["groups"][gid] = entry
                    changed = True
                if entry["done"] < len(entry["times"]) and time.time() >= entry["times"][entry["done"]]:
                    if _drop(bot, gid, pool):
                        entry["done"] += 1
                        changed = True
                    time.sleep(1)
            if changed:
                _save(PLAN_FILE, plan)
        except Exception as e:
            print(f"[stickerdrop] loop error: {e}")
        time.sleep(TICK)


def start(bot, get_group_ids, sticker_list, tz_name="Africa/Lagos"):
    """Start the background thread. get_group_ids() returns the current group ids."""
    threading.Thread(
        target=_loop, args=(bot, get_group_ids, sticker_list, tz_name),
        daemon=True, name="stickerdrop").start()
    print("[stickerdrop] started: 10-14 stickers per group per day")
