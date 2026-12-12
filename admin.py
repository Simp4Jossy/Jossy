"""Group admin commands for Jay: /ban /unban /mute /unmute /promote, anti-link,
anti-forward (/antiforward /permit /unpermit /permitted), /lock, /link, /admins + welcome.

Replies are short and friendly. Raw Telegram errors (like "Error code: 400") are
written to the console only, never shown in the chat.
"""
import os
import re
import copy
import html
import io
import json
import time
import random
import threading

from telebot import types

try:
    import config
except Exception:
    config = None

try:
    import roster
except Exception:
    roster = None

try:
    import welcome_banner
except Exception:
    welcome_banner = None

OWNER_ID = (getattr(config, "OWNER_ID", 0) if config else 0) or 5569206259
ADMIN_STATUSES = ("administrator", "creator")


# ---------------------------------------------------------------- plain-words commands
# "Jay mute @sam for 10 minutes", "jay ban him", "please demote her", "lock the group":
# the same actions as the slash commands, understood from normal sentences.
_LEAD_RX = re.compile(
    r"^(?:hey|hi|yo|oya|ok|okay|so|jay|@\w+|please|pls|abeg|kindly|just|now|go ahead and|go and|"
    r"can you|could you|will you|would you|i want you to|i need you to|i'd like you to|"
    r"you should|you need to|you have to|you must|let's|lets)\b[\s,:!\-]*", re.I)


def strip_lead(text):
    """Cuts 'hey Jay, please could you ...' off the front of a sentence."""
    t = (text or "").strip()
    for _ in range(6):
        m = _LEAD_RX.match(t)
        if not m or m.end() == 0:
            break
        t = t[m.end():]
    return t.strip()


_NL_ACTIONS = [
    ("unban", r"un-?ban\b"),
    ("unmute", r"(?:un-?mute|unsilence)\b|let\s+\S+\s+(?:talk|speak|chat)\b"),
    ("demote", r"(?:demote|dethrone|un-?admin)\b|(?:remove|take|strip)\s+(?:the\s+|his\s+|her\s+|their\s+)?admin\b"
               r"|take\s+admin\s+from\b|remove\s+\S+\s+as\s+(?:an\s+)?admin\b"),
    ("promote", r"promote\b|make\s+\S+(?:\s+\S+)?\s+(?:an\s+)?admin\b|give\s+\S+\s+admin\b"
                r"|add\s+\S+\s+as\s+(?:an\s+)?admin\b"),
    ("mute", r"(?:mute|silence|hush|shush|gag)\b|shut\s+\S+\s+up\b"),
    ("kick", r"(?:kick|boot|remove|throw\s+out|get\s+rid\s+of)\b"),
    ("ban", r"(?:ban|blacklist)\b"),
    ("unlock", r"unlock\b|open\s+(?:up\s+)?(?:the\s+|this\s+)?(?:group|chat|gc)\b"),
    ("lock", r"lock\s+(?:the\s+|this\s+)?(?:group|chat|gc)\b|lock\s*(?:it|down|up)?\s*[.!]*$"
             r"|(?:close|shut)\s+(?:down\s+)?(?:the\s+|this\s+)?(?:group|chat|gc)\b"),
    ("admins", r"(?:show|list|who(?:'s|\s+is|\s+are)|tell\s+me|get)\s+(?:me\s+)?(?:the\s+|all\s+|our\s+|my\s+)?"
               r"(?:group\s+)?admins?(?:\s+list)?\b|admins?\s+list\b|admins\??$"),
    ("link", r"(?:give|send|drop|show|get|post)\s+(?:me\s+|us\s+)?(?:the\s+|this\s+|our\s+)?"
             r"(?:group\s+|invite\s+|chat\s+)?link\b|(?:group|invite)\s+link\b"),
]
_NL_RX = [(name, re.compile(p, re.I)) for name, p in _NL_ACTIONS]
_ANTILINK_RX = re.compile(
    r"(?:(?:turn|switch)\s+(?P<a>on|off)|(?P<b>enable|activate)|(?P<c>disable|deactivate))\s+"
    r"(?:the\s+)?anti-?links?\b|anti-?links?\s+(?P<d>on|off)\b", re.I)
_DURATION_RX = re.compile(r"(\d+)\s*(m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?)\b", re.I)
_WORD_DURATION_RX = re.compile(r"\b(?:(a|an|one)\s+(minute|hour|day|week)|half\s+an?\s+hour)\b", re.I)


def _duration_token(text):
    """'for 10 minutes' -> '10m', 'an hour' -> '1h'. None if no time was given."""
    m = _DURATION_RX.search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        return f"{n * 7}d" if unit == "w" else f"{n}{unit}"
    m = _WORD_DURATION_RX.search(text)
    if m:
        if m.group(0).lower().startswith("half"):
            return "30m"
        return {"minute": "1m", "hour": "1h", "day": "1d", "week": "7d"}[m.group(2).lower()]
    return None


def parse_natural(text, bot_username=""):
    """Reads a sentence like 'jay mute @sam for 10 minutes'.
    Returns {'action': 'mute', 'args': ['@sam', '10m']} or None if it is not an order."""
    t = (text or "").strip()
    if not t or len(t) > 160 or t.startswith("/"):
        return None
    rest = strip_lead(t)
    if not rest or "?" in rest:                    # questions are chat, not orders
        return None
    action = None
    m = _ANTILINK_RX.search(rest)
    if m and m.start() <= 2:
        on = bool(m.group("a") == "on" or m.group("b") or m.group("d") == "on")
        return {"action": "antilink", "args": ["on" if on else "off"]}
    for name, rx in _NL_RX:
        if rx.match(rest):
            action = name
            break
    if not action:
        return None
    bot_at = ("@" + bot_username.lower()) if bot_username else None
    args = [tok for tok in re.findall(r"@\w{3,32}|(?<!\d)\d{6,}(?!\d)", t)
            if tok.lower() != bot_at]
    if action == "mute":
        d = _duration_token(rest)
        if d:
            args.append(d)
    return {"action": action, "args": args}


_natural = {"fn": None}


def natural_command(message, text):
    """True if the sentence was an admin order and was carried out."""
    fn = _natural["fn"]
    return bool(fn and fn(message, text))


def register_admin_handlers(bot, after_antilink=None):
    cache = {}

    def my_id():
        if "me" not in cache:
            cache["me"] = bot.get_me().id
        return cache["me"]

    def tag(user_id, name):
        safe = html.escape(name or "this user", quote=False)
        return f'<a href="tg://user?id={user_id}">{safe}</a>'

    def say(message, text):
        try:
            bot.reply_to(message, text, parse_mode="HTML")
        except Exception as e:
            print(f"[admin] could not reply: {e}")

    def lookup(chat_id, user_id):
        """(display name, membership status) of someone in this chat."""
        try:
            member = bot.get_chat_member(chat_id, user_id)
            name = " ".join(filter(None, [member.user.first_name, member.user.last_name]))
            return (name or "this user"), member.status
        except Exception:
            return "this user", None

    def allowed(message):
        uid = message.from_user.id
        if OWNER_ID and uid == OWNER_ID:
            return True
        try:
            return bot.get_chat_member(message.chat.id, uid).status in ADMIN_STATUSES
        except Exception:
            return False

    def explain(e, need):
        """A short, friendly line for a failed action. Details go to the console."""
        s = str(e).lower()
        if "can't remove chat owner" in s or "owner" in s and "can't" in s:
            return "⚠️ I can't do that to the group owner."
        if "administrator of the chat" in s:
            return "⚠️ That person is an admin, so I can't do that."
        if ("chat_admin_required" in s or "not enough rights" in s
                or "need administrator rights" in s or "rights" in s):
            return f"⚠️ I need the “{need}” permission for that."
        if ("user_not_participant" in s or "participant_id_invalid" in s
                or "user not found" in s or "member not found" in s):
            return "⚠️ I can't find that person in this group."
        if "supergroup" in s:
            return "⚠️ This only works in supergroups."
        return "⚠️ I couldn't do that right now."

    def fail(message, e, need):
        print(f"[admin] {message.text!r} failed: {e}")
        say(message, explain(e, need))

    def lookup_username(username):
        try:
            with open("names.json", "r") as f:
                data = json.load(f)
        except Exception:
            return None
        want = username.lower()
        for uid, entry in data.items():
            for h in entry.get("history", []):
                if (h.get("username") or "").lower() == want:
                    return int(uid)
        return None

    def extract_user(message):
        reply = message.reply_to_message
        if reply is not None and reply.from_user is not None:
            return reply.from_user.id
        for entity in (message.entities or []):
            if entity.type == "text_mention" and entity.user:
                return entity.user.id
        for arg in (message.text or "").split()[1:]:
            bare = arg.lstrip("@")
            if bare.isdigit() and len(bare) >= 6:
                return int(bare)
            if arg.startswith("@"):
                uid = lookup_username(bare)
                if uid:
                    return uid
                try:
                    chat = bot.get_chat(arg)
                    if chat.type == "private":
                        return chat.id
                except Exception:
                    pass
        return None

    def begin(message):
        """Common checks. Returns the target's id, or None after replying."""
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return None
        if not allowed(message):
            bot.reply_to(message, "Only group admins can use this command.")
            return None
        target = extract_user(message)
        if not target:
            bot.reply_to(message, "Reply to the person's message, or add their @username or ID.")
            return None
        if target == my_id():
            bot.reply_to(message, "I can't do that to myself.")
            return None
        return target

    def full_permissions():
        try:
            return types.ChatPermissions(
                can_send_messages=True, can_send_audios=True, can_send_documents=True,
                can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
                can_send_voice_notes=True, can_send_polls=True,
                can_send_other_messages=True, can_add_web_page_previews=True,
                can_invite_users=True)
        except TypeError:
            return types.ChatPermissions(
                can_send_messages=True, can_send_media_messages=True,
                can_send_polls=True, can_send_other_messages=True,
                can_add_web_page_previews=True, can_invite_users=True)

    def restrict(chat_id, user_id, can_send, until=None):
        perms = full_permissions() if can_send else types.ChatPermissions(can_send_messages=False)
        try:
            bot.restrict_chat_member(chat_id, user_id, permissions=perms, until_date=until)
        except TypeError:   # older library versions
            bot.restrict_chat_member(
                chat_id, user_id, until_date=until, can_send_messages=can_send,
                can_send_media_messages=can_send, can_send_other_messages=can_send,
                can_add_web_page_previews=can_send)

    # ------------------------------------------------------------ anti-link
    # Links are deleted unless the sender is a group admin (or the owner).
    # Admins can switch it per group with /antilink on|off.
    LINK_FILE = "antilink.json"
    link_state = {}
    try:
        with open(LINK_FILE, "r") as f:
            link_state = json.load(f)
    except Exception:
        link_state = {}

    admin_cache = {}          # (chat_id, user_id) -> (checked_at, is_admin)
    warned = {}               # (chat_id, user_id) -> last warning time
    LINK_TEXT = re.compile(r"(?:https?://|www\.|tg://|t\.me/|telegram\.(?:me|dog)/)\S+", re.I)
    SYSTEM_SENDERS = (777000, 1087968824)   # Telegram service / anonymous-admin bot

    def antilink_on(chat_id):
        return link_state.get(str(chat_id), True)

    def save_link_state():
        try:
            with open(LINK_FILE, "w") as f:
                json.dump(link_state, f)
        except Exception as e:
            print(f"[admin] antilink save error: {e}")

    def is_admin_cached(chat_id, user_id):
        key = (chat_id, user_id)
        hit = admin_cache.get(key)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        try:
            ok = bot.get_chat_member(chat_id, user_id).status in ADMIN_STATUSES
        except Exception:
            ok = True            # if I can't tell, never delete
        admin_cache[key] = (time.time(), ok)
        return ok

    def entity_text(text, ent):
        """Telegram entity offsets are in UTF-16 units."""
        raw = (text or "").encode("utf-16-le")
        return raw[ent.offset * 2:(ent.offset + ent.length) * 2].decode("utf-16-le", "ignore")

    def find_links(message):
        text = message.text or message.caption or ""
        ents = message.entities or message.caption_entities or []
        found = []
        for e in ents:
            if e.type == "url":
                found.append(entity_text(text, e))
            elif e.type == "text_link" and e.url:
                found.append(e.url)
        found += LINK_TEXT.findall(text)
        return found

    def only_tiktok_command(message, links):
        """Let '/tt <tiktok link>' through, because Jay downloads those."""
        first = (message.text or "").split(maxsplit=1)[0].lower() if message.text else ""
        cmd = first.split("@")[0]
        return cmd in ("/tt", "/tiktok") and all("tiktok.com" in l.lower() for l in links)

    def should_delete(message):
        if message.chat.type not in ("group", "supergroup"):
            return False
        if not antilink_on(message.chat.id):
            return False
        if message.sender_chat is not None:        # channel posts / anonymous admins
            return False
        user = message.from_user
        if user is None or user.is_bot or user.id in SYSTEM_SENDERS:
            return False
        if OWNER_ID and user.id == OWNER_ID:
            return False
        links = find_links(message)
        if not links:
            return False
        if only_tiktok_command(message, links):
            return False
        return not is_admin_cached(message.chat.id, user.id)

    LINK_TYPES = ["text", "photo", "video", "document", "animation", "audio", "voice"]

    def kill_link(message):
        try:
            bot.delete_message(message.chat.id, message.message_id)
        except Exception as e:
            print(f"[admin] antilink could not delete (I need 'Delete Messages'): {e}")
            return
        key = (message.chat.id, message.from_user.id)
        if time.time() - warned.get(key, 0) < 30:
            return
        warned[key] = time.time()
        try:
            note = bot.send_message(
                message.chat.id,
                f"🚫 {tag(message.from_user.id, message.from_user.first_name)}, "
                "links aren't allowed here. Only admins can post them.",
                parse_mode="HTML")
            t = threading.Timer(8, lambda: bot.delete_message(note.chat.id, note.message_id))
            t.daemon = True
            t.start()
        except Exception as e:
            print(f"[admin] antilink warning failed: {e}")

    @bot.message_handler(func=should_delete, content_types=LINK_TYPES)
    def antilink_message(message):
        kill_link(message)

    @bot.edited_message_handler(func=should_delete, content_types=LINK_TYPES)
    def antilink_edited(message):
        kill_link(message)

    @bot.message_handler(commands=["antilink"])
    def antilink_command(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        if not allowed(message):
            bot.reply_to(message, "Only group admins can use this command.")
            return
        parts = (message.text or "").split()
        arg = parts[1].lower() if len(parts) > 1 else ""
        if arg in ("on", "off"):
            link_state[str(message.chat.id)] = (arg == "on")
            save_link_state()
        state = "ON ✅" if antilink_on(message.chat.id) else "OFF ❌"
        say(message, f"🔗 Anti-link is {state}. Use /antilink on or /antilink off.")

    # ------------------------------------------------------------ anti-forward
    # /antiforward on|off   ONLY the group owner can switch it
    # /permit               let one person forward anyway (reply, @username or ID)
    # /unpermit             take that away       /permitted   see the list
    # Forwarded messages are deleted unless the sender is the group owner or on the permitted
    # list. Admins are NOT exempt, and only the group owner decides who is permitted.
    # It is OFF until the group owner turns it on.
    FWD_FILE = "antiforward.json"
    fwd_lock = threading.Lock()
    fwd_warned = {}
    FWD_TYPES = ["text", "photo", "video", "document", "animation", "audio", "voice", "sticker",
                 "video_note", "poll", "contact", "location", "venue", "dice", "game"]

    def load_fwd():
        try:
            with open(FWD_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}

    fwd = load_fwd()          # {"chat id": {"on": bool, "permitted": [user ids]}}

    def save_fwd():
        try:
            text = json.dumps(fwd)
            with open(FWD_FILE + ".tmp", "w") as f:
                f.write(text)
            os.replace(FWD_FILE + ".tmp", FWD_FILE)
        except Exception as e:
            print(f"[admin] anti-forward save error: {e}")

    def fwd_cfg(chat_id):
        return fwd.setdefault(str(chat_id), {"on": False, "permitted": []})

    def is_forwarded(m):
        if getattr(m, "is_automatic_forward", False):      # a linked channel's post: not a person
            return False
        return bool(getattr(m, "forward_origin", None) or getattr(m, "forward_date", None)
                    or getattr(m, "forward_from", None) or getattr(m, "forward_from_chat", None)
                    or getattr(m, "forward_sender_name", None))

    def fwd_should_delete(message):
        if message.chat.type not in ("group", "supergroup"):
            return False
        cfg = fwd.get(str(message.chat.id))
        if not cfg or not cfg.get("on"):
            return False
        user = message.from_user
        if message.sender_chat is not None or user is None or user.is_bot:
            return False
        if not is_forwarded(message):
            return False
        if OWNER_ID and user.id == OWNER_ID:
            return False
        if user.id in cfg.get("permitted", []):
            return False
        return not is_owner_cached(message.chat.id, user.id)       # only the group owner passes

    owner_cache = {}          # (chat id, user id) -> (checked at, is the group owner)

    def is_owner_cached(chat_id, user_id):
        key = (chat_id, user_id)
        hit = owner_cache.get(key)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        try:
            ok = bot.get_chat_member(chat_id, user_id).status == "creator"
        except Exception:
            return True          # if I can't tell, never delete the group owner's message
        owner_cache[key] = (time.time(), ok)
        return ok

    def kill_forward(message):
        try:
            bot.delete_message(message.chat.id, message.message_id)
        except Exception as e:
            print(f"[admin] anti-forward could not delete: {e}")
            now = time.time()
            if now - fwd_warned.get(("rights", message.chat.id), 0) > 3600:
                fwd_warned[("rights", message.chat.id)] = now
                say(message, "⚠️ I need the “Delete messages” permission to block forwards.")
            return
        key = (message.chat.id, message.from_user.id)
        if time.time() - fwd_warned.get(key, 0) < 30:
            return
        fwd_warned[key] = time.time()
        try:
            note = bot.send_message(
                message.chat.id,
                f"🚫 {tag(message.from_user.id, message.from_user.first_name)}, forwarding is off "
                "in this group. Ask the group owner for permission.", parse_mode="HTML")
            t = threading.Timer(8, lambda: bot.delete_message(note.chat.id, note.message_id))
            t.daemon = True
            t.start()
        except Exception as e:
            print(f"[admin] anti-forward warning failed: {e}")

    @bot.message_handler(func=fwd_should_delete, content_types=FWD_TYPES)
    def antiforward_message(message):
        kill_forward(message)

    def is_group_owner(chat_id, user_id):
        try:
            return bot.get_chat_member(chat_id, user_id).status == "creator"
        except Exception:
            return False

    @bot.message_handler(commands=["antiforward"])
    def antiforward_command(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        parts = (message.text or "").split()
        arg = parts[1].lower() if len(parts) > 1 else ""
        if arg in ("on", "off"):
            if message.sender_chat is not None or message.from_user.id == 1087968824:
                say(message, "You're posting anonymously, so I can't tell you're the group owner. "
                             "Turn off “Remain anonymous” in your admin settings and send it again.")
                return
            if not is_group_owner(message.chat.id, message.from_user.id):
                say(message, "Only the group owner can turn anti-forward on or off.")
                return
            with fwd_lock:
                fwd_cfg(message.chat.id)["on"] = (arg == "on")
                save_fwd()
            if arg == "on":
                say(message, "🚫 <b>Anti-forward ON</b>\n<blockquote>Forwarded messages are deleted, "
                             "even from admins. Only you and the people you /permit can forward.</blockquote>")
            else:
                say(message, "✅ <b>Anti-forward OFF</b>\n<blockquote>Everyone can forward again.</blockquote>")
            return
        if not allowed(message):
            say(message, "Only group admins can see this.")
            return
        cfg = fwd_cfg(message.chat.id)
        say(message, f"🚫 Anti-forward is {'ON ✅' if cfg['on'] else 'OFF ❌'}. "
                     f"Permitted people: {len(cfg['permitted'])}.\n"
                     "Only the group owner turns it on or off (/antiforward on or off) and "
                     "decides who may forward (/permit).")

    def manage_target(message):
        """Only the group owner picks who may forward. Returns the user id, or None after replying."""
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return None
        if message.sender_chat is not None or message.from_user.id == 1087968824:
            bot.reply_to(message, "You're posting anonymously, so I can't tell you're the group owner. "
                                  "Turn off “Remain anonymous” and send it again.")
            return None
        if not is_group_owner(message.chat.id, message.from_user.id):
            bot.reply_to(message, "Only the group owner can decide who may forward.")
            return None
        target = extract_user(message)
        if not target:
            bot.reply_to(message, "Reply to the person's message, or add their @username or ID.")
            return None
        return target

    @bot.message_handler(commands=["permit"])
    def permit_user(message):
        target = manage_target(message)
        if not target:
            return
        name, _status = lookup(message.chat.id, target)
        with fwd_lock:
            cfg = fwd_cfg(message.chat.id)
            if target not in cfg["permitted"]:
                cfg["permitted"].append(target)
            save_fwd()
        say(message, f"✅ {tag(target, name)} can forward in this group now.")

    @bot.message_handler(commands=["unpermit"])
    def unpermit_user(message):
        target = manage_target(message)
        if not target:
            return
        name, _status = lookup(message.chat.id, target)
        with fwd_lock:
            cfg = fwd_cfg(message.chat.id)
            had = target in cfg["permitted"]
            if had:
                cfg["permitted"].remove(target)
                save_fwd()
        say(message, f"🚫 {tag(target, name)} can't forward here anymore." if had
            else f"{tag(target, name)} wasn't on the permitted list.")

    @bot.message_handler(commands=["permitted"])
    def permitted_list(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        if not allowed(message):
            bot.reply_to(message, "Only the group owner or admins can see this.")
            return
        cfg = fwd_cfg(message.chat.id)
        if not cfg["permitted"]:
            say(message, "Nobody is on the permitted list. Use /permit on someone's message to add them.")
            return
        lines = [f"• {tag(uid, lookup(message.chat.id, uid)[0])}" for uid in cfg["permitted"][:40]]
        say(message, "✅ <b>Allowed to forward</b>\n<blockquote>" + "\n".join(lines) + "</blockquote>")

    # The join gate (if given) is registered right after anti-link, so it also covers
    # the admin commands below.
    if after_antilink:
        after_antilink(bot)

    # ------------------------------------------------------------ ban / unban
    @bot.message_handler(commands=["ban"])
    def ban_user(message):
        target = begin(message)
        if not target:
            return
        name, status = lookup(message.chat.id, target)
        who = tag(target, name)
        if status in ADMIN_STATUSES:
            say(message, f"{who} is an admin, so I can't ban them.")
            return
        if status == "kicked":
            say(message, f"{who} is already banned.")
            return
        try:
            bot.ban_chat_member(message.chat.id, target)
            say(message, f"🚫 {who} has been banned.")
        except Exception as e:
            fail(message, e, "Ban Users")

    @bot.message_handler(commands=["unban"])
    def unban_user(message):
        target = begin(message)
        if not target:
            return
        name, _ = lookup(message.chat.id, target)
        try:
            bot.unban_chat_member(message.chat.id, target, only_if_banned=True)
            say(message, f"✅ {tag(target, name)} can join again.")
        except Exception as e:
            fail(message, e, "Ban Users")

    # ------------------------------------------------------------ mute / unmute
    @bot.message_handler(commands=["mute"])
    def mute_user(message):
        target = begin(message)
        if not target:
            return
        name, status = lookup(message.chat.id, target)
        who = tag(target, name)
        if status in ADMIN_STATUSES:
            say(message, f"{who} is an admin, so I can't mute them.")
            return

        secs, label = 3600, "1 hour"
        for arg in (message.text or "").split()[1:]:
            m = re.fullmatch(r"(\d+)([mhd])", arg.lower())
            if m:
                n, unit = int(m.group(1)), m.group(2)
                secs = max(60, n * {"m": 60, "h": 3600, "d": 86400}[unit])
                word = {"m": "minute", "h": "hour", "d": "day"}[unit]
                label = f"{n} {word}{'' if n == 1 else 's'}"
                if secs == 60 and n * {"m": 60, "h": 3600, "d": 86400}[unit] < 60:
                    label = "1 minute"
                break

        try:
            restrict(message.chat.id, target, False, until=int(time.time()) + secs)
            say(message, f"🔇 {who} has been muted for {label}.")
        except Exception as e:
            fail(message, e, "Ban Users")
            return

        if secs <= 7 * 86400:
            def notice():
                try:
                    bot.send_message(message.chat.id, f"🔊 {who} can speak again.",
                                     parse_mode="HTML")
                except Exception:
                    pass
            timer = threading.Timer(secs, notice)
            timer.daemon = True
            timer.start()

    @bot.message_handler(commands=["unmute"])
    def unmute_user(message):
        target = begin(message)
        if not target:
            return
        name, _ = lookup(message.chat.id, target)
        try:
            restrict(message.chat.id, target, True)
            say(message, f"🔊 {tag(target, name)} can speak again.")
        except Exception as e:
            fail(message, e, "Ban Users")

    # ------------------------------------------------------------ promote
    @bot.message_handler(commands=["promote"])
    def promote_user(message):
        target = begin(message)
        if not target:
            return
        name, status = lookup(message.chat.id, target)
        who = tag(target, name)
        if status in ADMIN_STATUSES:       # includes people promoted by other bots
            say(message, f"✅ {who} is already an admin.")
            return
        try:
            bot.promote_chat_member(
                message.chat.id, target,
                is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                can_manage_video_chats=False, can_restrict_members=True,
                can_promote_members=False, can_change_info=True,
                can_invite_users=True, can_pin_messages=True)
            say(message, f"⬆️ {who} is now an admin.")
        except Exception as e:
            fail(message, e, "Add New Admins")

    # ------------------------------------------------------------ demote / kick
    @bot.message_handler(commands=["demote"])
    def demote_user(message):
        target = begin(message)
        if not target:
            return
        name, status = lookup(message.chat.id, target)
        who = tag(target, name)
        if status == "creator":
            say(message, "⚠️ I can't demote the group owner.")
            return
        if status not in ADMIN_STATUSES:
            say(message, f"{who} isn't an admin.")
            return
        try:
            bot.promote_chat_member(
                message.chat.id, target,
                is_anonymous=False, can_manage_chat=False, can_delete_messages=False,
                can_manage_video_chats=False, can_restrict_members=False,
                can_promote_members=False, can_change_info=False,
                can_invite_users=False, can_pin_messages=False)
            say(message, f"⬇️ {who} is no longer an admin.")
        except Exception as e:
            print(f"[admin] demote failed: {e}")
            s = str(e).lower()
            if "rights" in s or "admin_required" in s or "not enough" in s or "can't" in s:
                say(message, f"⚠️ I can only demote admins that I promoted myself. "
                             f"Remove {who} from the admin list in the group settings.")
            else:
                say(message, explain(e, "Add New Admins"))

    @bot.message_handler(commands=["kick"])
    def kick_user(message):
        """Removes someone but lets them come back (a ban that is lifted straight away)."""
        target = begin(message)
        if not target:
            return
        name, status = lookup(message.chat.id, target)
        who = tag(target, name)
        if status in ADMIN_STATUSES:
            say(message, f"{who} is an admin, so I can't kick them.")
            return
        try:
            bot.ban_chat_member(message.chat.id, target)
            bot.unban_chat_member(message.chat.id, target, only_if_banned=True)
            say(message, f"👢 {who} has been kicked. They can join again with a link.")
        except Exception as e:
            fail(message, e, "Ban Users")

    # ------------------------------------------------------------ lock / unlock
    # /lock  -> only admins can send messages.  /unlock -> back to how it was.
    LOCK_FILE = "locked_groups.json"
    lock_lock = threading.Lock()

    def load_locks():
        try:
            with open(LOCK_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_locks(data):
        try:
            with open(LOCK_FILE, "w") as f:
                json.dump(data, f)
        except Exception as e:
            print(f"[admin] lock save error: {e}")

    NOBODY = dict(
        can_send_messages=False, can_send_audios=False, can_send_documents=False,
        can_send_photos=False, can_send_videos=False, can_send_video_notes=False,
        can_send_voice_notes=False, can_send_polls=False, can_send_other_messages=False,
        can_add_web_page_previews=False, can_send_media_messages=False,
        can_invite_users=False, can_pin_messages=False, can_change_info=False)
    OPEN = dict(
        can_send_messages=True, can_send_audios=True, can_send_documents=True,
        can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
        can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
        can_add_web_page_previews=True, can_send_media_messages=True,
        can_invite_users=True, can_pin_messages=False, can_change_info=False)

    def make_perms(flags):
        """ChatPermissions with only the fields this telebot version understands."""
        import inspect
        params = inspect.signature(types.ChatPermissions.__init__).parameters
        if any(p.kind == p.VAR_KEYWORD for p in params.values()):
            return types.ChatPermissions(**flags)
        return types.ChatPermissions(**{k: v for k, v in flags.items() if k in params})

    def lock_group(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        if not allowed(message):
            bot.reply_to(message, "Only group admins can lock the group.")
            return
        cid = str(message.chat.id)
        with lock_lock:
            locks = load_locks()
            if cid in locks:
                say(message, "🔒 The group is already locked. Send /unlock to open it.")
                return
            try:
                current = bot.get_chat(message.chat.id).permissions
                saved = current.to_dict() if current else dict(OPEN)
                bot.set_chat_permissions(message.chat.id, make_perms(NOBODY))
            except Exception as e:
                fail(message, e, "Ban users")
                return
            locks[cid] = saved
            save_locks(locks)
        say(message, "🔒 <b>Group locked</b>\n"
                     "<blockquote>Only admins can talk now. Send /unlock to open the chat again.</blockquote>")

    def unlock_group(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        if not allowed(message):
            bot.reply_to(message, "Only group admins can unlock the group.")
            return
        cid = str(message.chat.id)
        with lock_lock:
            locks = load_locks()
            saved = locks.get(cid)
            try:
                try:
                    perms = make_perms(saved or OPEN)
                except Exception:
                    perms = make_perms(OPEN)
                bot.set_chat_permissions(message.chat.id, perms)
            except Exception as e:
                fail(message, e, "Ban users")
                return
            locks.pop(cid, None)
            save_locks(locks)
        say(message, "🔓 <b>Group unlocked</b>\n<blockquote>Everyone can chat again.</blockquote>")

    @bot.message_handler(commands=["lock", "unlock"])
    def lock_toggle(message):
        """One command: /lock locks an open group and unlocks a locked one.
        /lock on, /lock off and /lock status also work, and /unlock still does."""
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "This command only works in groups.")
            return
        parts = (message.text or "").split()
        cmd = parts[0].lstrip("/").split("@")[0].lower()
        arg = parts[1].lower() if len(parts) > 1 else ""
        locked = str(message.chat.id) in load_locks()
        if arg == "status":
            say(message, "🔒 The group is locked." if locked else "🔓 The group is open.")
        elif cmd == "unlock" or arg in ("off", "open", "unlock"):
            unlock_group(message)
        elif arg in ("on", "close", "lock"):
            lock_group(message)
        else:
            (unlock_group if locked else lock_group)(message)

    # ------------------------------------------------------------ /admins
    @bot.message_handler(commands=["admins", "adminlist"])
    def list_admins(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "Use /admins inside a group.")
            return
        try:
            members = bot.get_chat_administrators(message.chat.id)
        except Exception as e:
            fail(message, e, "see the admin list")
            return
        esc = lambda s: html.escape(str(s or ""), quote=False)
        owner_line, lines, bots = None, [], 0
        for m in members:
            u = m.user
            if u.is_bot:
                bots += 1
                continue
            name = esc(u.first_name or "Unknown")
            handle = f" @{esc(u.username)}" if u.username else ""
            title = f" · {esc(m.custom_title)}" if getattr(m, "custom_title", None) else ""
            if m.status == "creator":
                owner_line = f"👑 {name}{handle}{title}"
            else:
                lines.append(f"• {name}{handle}{title}")
        body = ([owner_line] if owner_line else []) + sorted(lines, key=str.lower)
        text = body and "\n".join(body) or "No human admins found."
        if len(text) > 3500:
            text = text[:3500].rsplit("\n", 1)[0] + "\n…"
        count = len(body)
        extra = f" (+{bots} bot{'s' if bots != 1 else ''})" if bots else ""
        title_chat = esc(message.chat.title or "this group")
        say(message, f"👮 <b>Admins of {title_chat}</b> · {count}{extra}\n"
                     f"<blockquote>{text}</blockquote>")

    # ------------------------------------------------------------ /link
    LINKS_FILE = "group_links.json"

    @bot.message_handler(commands=["link"])
    def group_link(message):
        if message.chat.type not in ("group", "supergroup"):
            bot.reply_to(message, "Use /link inside the group you want the link for.")
            return
        cid = str(message.chat.id)
        chat, link = None, None
        try:
            chat = bot.get_chat(message.chat.id)
        except Exception as e:
            print(f"[admin] /link get_chat failed: {e}")
        if chat is not None:
            if getattr(chat, "username", None):
                link = f"https://t.me/{chat.username}"
            elif getattr(chat, "invite_link", None):
                link = chat.invite_link
        if not link:
            try:
                with open(LINKS_FILE, "r") as f:
                    link = json.load(f).get(cid)
            except Exception:
                link = None
        if not link:
            try:                                  # an extra link: the old ones keep working
                link = bot.create_chat_invite_link(message.chat.id, name="Jay").invite_link
                try:
                    with open(LINKS_FILE, "r") as f:
                        saved = json.load(f)
                except Exception:
                    saved = {}
                saved[cid] = link
                with open(LINKS_FILE, "w") as f:
                    json.dump(saved, f)
            except Exception as e:
                fail(message, e, "Invite users via link")
                return
        title = html.escape((chat.title if chat else message.chat.title) or "this group", quote=False)
        say(message, f"🔗 <b>{title}</b>\n<blockquote>{link}</blockquote>")

    # ------------------------------------------------------------ welcome / goodbye
    welcome_lock = threading.Lock()
    welcomed = {}             # (chat_id, user_id) -> time of last welcome
    last_welcome = {}         # chat_id -> message ids of my last welcome(s)
    said_bye = {}             # (chat_id, user_id) -> time of last goodbye
    last_bye = {}             # chat_id -> message id of my last goodbye

    WELCOME_LINES = [
        "Welcome, {who}! We're glad to have you here 🍷",
        "{who} just walked in 👑 Welcome, we're glad to have you.",
        "Welcome to {title}, {who}. We're glad to have you 🤍",
    ]
    GOODBYE_LINES = [
        "👋 {who} has left. Take care out there.",
        "{who} just left the group. We'll miss you 🤍",
        "Safe journey, {who} 👋",
    ]

    def profile_photo(user_id):
        """The biggest profile picture as bytes, or None (no photo or hidden by privacy)."""
        try:
            photos = bot.get_user_profile_photos(user_id, limit=1)
            if photos.total_count and photos.photos:
                info = bot.get_file(photos.photos[0][-1].file_id)
                return bot.download_file(info.file_path)
        except Exception as e:
            print(f"[admin] profile photo unavailable: {e}")
        return None

    def welcome_one(chat, member, count):
        """Banner with their picture, caption tags them. Text only if the banner fails."""
        title = html.escape(chat.title or "the group", quote=False)
        who = tag(member.id, member.first_name)
        caption = random.choice(WELCOME_LINES).format(who=who, title=f"<b>{title}</b>")
        if welcome_banner and welcome_banner.available():
            try:
                name = " ".join(filter(None, [member.first_name, member.last_name]))
                png = welcome_banner.make_banner(profile_photo(member.id), name,
                                                 chat.title or "the group", count)
                pic = io.BytesIO(png)
                pic.name = "welcome.png"
                return bot.send_photo(chat.id, pic, caption=caption, parse_mode="HTML")
            except Exception as e:
                print(f"[admin] banner failed, sending text instead: {e}")
        return bot.send_message(chat.id, caption, parse_mode="HTML")

    def send_welcome(chat, members):
        """Welcome banner for each new person (up to 3), tagging them. Skips repeats and bots."""
        with welcome_lock:
            fresh = []
            now = time.time()
            for m in members:
                if m.id == my_id() or m.is_bot:
                    continue
                if now - welcomed.get((chat.id, m.id), 0) < 120:
                    continue
                welcomed[(chat.id, m.id)] = now
                fresh.append(m)
            if not fresh:
                return
            if len(welcomed) > 2000:
                for k in [k for k, v in welcomed.items() if now - v > 600]:
                    welcomed.pop(k, None)
            old = last_welcome.pop(chat.id, [])
            for mid in old:                # keep the chat clean: one welcome at a time
                try:
                    bot.delete_message(chat.id, mid)
                except Exception:
                    pass
        try:
            count = bot.get_chat_member_count(chat.id)
        except Exception:
            count = None
        sent_ids = []
        if len(fresh) <= 3:
            for i, m in enumerate(fresh):
                try:
                    sent = welcome_one(chat, m, (count - len(fresh) + 1 + i) if count else None)
                    sent_ids.append(sent.message_id)
                except Exception as e:
                    print(f"[admin] welcome error: {e}")
        else:                              # a crowd: one tagged message
            title = html.escape(chat.title or "the group", quote=False)
            names = ", ".join(tag(m.id, m.first_name) for m in fresh[:30])
            try:
                sent = bot.send_message(
                    chat.id, f"Welcome to <b>{title}</b>, {names}! We're glad to have you 🍷",
                    parse_mode="HTML")
                sent_ids.append(sent.message_id)
            except Exception as e:
                print(f"[admin] welcome error: {e}")
        if sent_ids:
            last_welcome[chat.id] = sent_ids

    def send_goodbye(chat, user):
        """A short goodbye when someone leaves on their own (not when they are removed)."""
        if user is None or user.is_bot or user.id == my_id():
            return
        with welcome_lock:
            now = time.time()
            if now - said_bye.get((chat.id, user.id), 0) < 120:
                return
            said_bye[(chat.id, user.id)] = now
            if len(said_bye) > 2000:
                for k in [k for k, v in said_bye.items() if now - v > 600]:
                    said_bye.pop(k, None)
            old = last_bye.pop(chat.id, None)
        if old:
            try:
                bot.delete_message(chat.id, old)
            except Exception:
                pass
        text = random.choice(GOODBYE_LINES).format(who=tag(user.id, user.first_name))
        try:
            sent = bot.send_message(chat.id, text, parse_mode="HTML")
            last_bye[chat.id] = sent.message_id
        except Exception as e:
            print(f"[admin] goodbye error: {e}")

    @bot.message_handler(content_types=["left_chat_member"])
    def member_left(message):
        if message.chat.type not in ("group", "supergroup") or not message.left_chat_member:
            return
        if roster:
            roster.remove(message.chat.id, message.left_chat_member.id)
        # said goodbye only if they left themselves (an admin removing them stays quiet)
        if message.from_user and message.from_user.id == message.left_chat_member.id:
            send_goodbye(message.chat, message.left_chat_member)

    @bot.message_handler(content_types=["new_chat_members"])
    def welcome_new_members(message):
        if message.chat.type not in ("group", "supergroup"):
            return
        if roster:
            for u in message.new_chat_members:
                roster.add(message.chat.id, u)
        send_welcome(message.chat, message.new_chat_members)

    # Backup route: big groups hide "X joined" service messages, but if I'm an admin
    # Telegram still tells me about every new member through chat_member updates.
    try:
        @bot.chat_member_handler()
        def welcome_from_update(update):
            if update.chat.type not in ("group", "supergroup"):
                return
            old, new = update.old_chat_member, update.new_chat_member
            was_in = old.status in ("member", "administrator", "creator") or (
                old.status == "restricted" and getattr(old, "is_member", False))
            now_in = new.status == "member" or (
                new.status == "restricted" and getattr(new, "is_member", False))
            if now_in and not was_in:
                if roster:
                    roster.add(update.chat.id, new.user)
                send_welcome(update.chat, [new.user])
            elif was_in and not now_in:
                if roster:
                    roster.remove(update.chat.id, new.user.id)
                if new.status == "left" and update.from_user.id == new.user.id:
                    send_goodbye(update.chat, new.user)
    except AttributeError:
        print("[admin] this telebot version has no chat_member_handler; "
              "welcome works from join messages only.")

    # ------------------------------------------------------------ plain-words orders
    def natural_impl(message, text):
        if message.chat.type not in ("group", "supergroup") or message.from_user is None:
            return False
        try:
            if "bot_username" not in cache:
                cache["bot_username"] = bot.get_me().username or ""
            intent = parse_natural(text, cache["bot_username"])
        except Exception as e:
            print(f"[admin] natural parse error: {e}")
            return False
        if not intent:
            return False
        if not allowed(message):          # not an admin: just chat normally, no scolding
            return False
        action, args = intent["action"], intent["args"]
        if action in ("ban", "unban", "mute", "unmute", "promote", "demote", "kick") and not args:
            has_entity = any(e.type == "text_mention" for e in (message.entities or []))
            says_who = re.search(r"\b(him|her|them|this|that|user|member|guy|girl|person|dude|man|boy|one)\b",
                                 strip_lead(text), re.I)
            if message.reply_to_message is None and not has_entity and not says_who:
                return False                  # "remove the dishes" is not an order
        fake = copy.copy(message)
        fake.text = " ".join(["/" + action] + args).strip()
        print(f"[admin] plain-words order from {message.from_user.id}: {fake.text!r}")
        handlers = {"ban": ban_user, "unban": unban_user, "mute": mute_user,
                    "unmute": unmute_user, "promote": promote_user, "demote": demote_user,
                    "kick": kick_user, "lock": lock_group, "unlock": unlock_group,
                    "admins": list_admins, "link": group_link, "antilink": antilink_command}
        handlers[action](fake)
        return True

    _natural["fn"] = natural_impl
