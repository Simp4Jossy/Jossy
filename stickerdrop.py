"""Random sticker drops for Jay: about one sticker every 2 hours in each group.

Drops land at random moments (2 hours, give or take 20%) between 06:00 and 23:50 in
the configured timezone, never at night. The next drop time of every group is saved
in sticker_next.json, so restarting the bot does not cause a burst of stickers.

Stickers come ONLY from the owner's sticker packs: the ones saved with /addpack
(reply to one of your stickers). If no pack is saved, Jay sends no stickers at all.
Stickers other people send in chats are never used.

Owner commands: /addpack, /delpack, /packs
"""
import re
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
PACKS_FILE = "sticker_packs.json"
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


_pack_cache = {}           # pack name -> (fetched_at, [file ids])


def _pack_ids(bot, name):
    hit = _pack_cache.get(name)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    try:
        ids = [st.file_id for st in bot.get_sticker_set(name).stickers]
    except Exception as e:
        print(f"[stickerdrop] could not read pack {name}: {e}")
        ids = hit[1] if hit else []
    _pack_cache[name] = (time.time(), ids)
    return ids


def pack_pool(bot):
    """Every sticker in the saved packs (empty if none were added)."""
    pool = []
    for name in _load(PACKS_FILE, []):
        pool += _pack_ids(bot, name)
    return pool


def _pool(bot, sticker_list=None):          # sticker_list is ignored: packs only
    return pack_pool(bot)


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
            print("[stickerdrop] no stickers yet: reply to one of your stickers with "
                  "/addpack so Jay knows which pack to use.")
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
            pool = _pool(bot, sticker_list)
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


def register(bot, owner_id):
    """Owner-only commands to choose which sticker packs Jay may drop."""

    def owner_only(message):
        if owner_id and message.from_user.id == owner_id:
            return True
        bot.reply_to(message, "Only the owner can use this command.")
        return False

    def pack_name_from(message):
        reply = message.reply_to_message
        if reply is not None and getattr(reply, "sticker", None) and reply.sticker.set_name:
            return reply.sticker.set_name
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) > 1:
            m = re.search(r"addstickers/([A-Za-z0-9_]+)", parts[1])
            return m.group(1) if m else parts[1].strip().split()[0]
        return None

    @bot.message_handler(commands=["addpack"])
    def add_pack(message):
        if not owner_only(message):
            return
        name = pack_name_from(message)
        if not name:
            bot.reply_to(message, "Reply to a sticker from your pack with /addpack, "
                                  "or send /addpack pack_name (or the t.me/addstickers link).")
            return
        try:
            count = len(bot.get_sticker_set(name).stickers)
        except Exception:
            bot.reply_to(message, "I couldn't find that sticker pack.")
            return
        packs = _load(PACKS_FILE, [])
        if name not in packs:
            packs.append(name)
            _save(PACKS_FILE, packs)
        _pack_cache.pop(name, None)
        bot.reply_to(message, f"✅ Saved pack {name} ({count} stickers). "
                              "Jay will only drop stickers from your packs.")

    @bot.message_handler(commands=["delpack"])
    def del_pack(message):
        if not owner_only(message):
            return
        name = pack_name_from(message)
        packs = _load(PACKS_FILE, [])
        if name in packs:
            packs.remove(name)
            _save(PACKS_FILE, packs)
            bot.reply_to(message, f"Removed {name}.")
        else:
            bot.reply_to(message, "That pack isn't saved. See /packs")

    @bot.message_handler(commands=["packs"])
    def list_packs(message):
        if not owner_only(message):
            return
        packs = _load(PACKS_FILE, [])
        bot.reply_to(message, ("Sticker packs Jay uses:\n" + "\n".join(packs)) if packs
                     else "No packs saved yet. Reply to one of your stickers with /addpack.")
