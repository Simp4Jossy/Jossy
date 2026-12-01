"""Join gate for Jay ("force join").

Nobody can use Jay until they have joined EVERY chat on the force-join list. The list is
changed from Telegram by the owner, no code editing needed:

    /forcejoin                         show the list and whether Jay can check each one
    /forcejoin add @name [label]       add a channel or group (also t.me/name links)
    /forcejoin add -100123... https://t.me/+invite [label]   a private chat (needs its invite link)
    /forcejoin remove <number|@name>   remove one
    /forcejoin on | off                switch the whole gate on or off

Only the owner can use /forcejoin, and Jay stays silent when anyone else tries it.

When someone who hasn't joined messages Jay (private chat) or tries to use him in a group
(command, reply to him, @mention, or calling "Jay"), Jay answers with one button per chat on
the list, then Verify. The owner gets a short private notice (DM) about who tried.

Jay must be a member of each chat to check membership (admin for channels). If a check fails
for a technical reason, nobody is blocked for that chat and the owner gets one alert.
The list is saved in forcejoin.json. Until you change it, it is the original two chats.
"""
import os
import re
import json
import time
import html
import threading

from telebot import types

try:
    import calco
except Exception:
    calco = None

CONFIG_FILE = "forcejoin.json"
DEFAULT_CONFIG = {
    "on": True,
    "items": [
        {"ref": "@Jossy_dynasty", "alt": -1004351377599, "label": "Group",
         "url": "https://t.me/Jossy_dynasty", "kind": "group"},
        {"ref": "@Jossydynasty", "alt": None, "label": "Channel",
         "url": "https://t.me/Jossydynasty", "kind": "channel"},
    ],
}

OK_TTL = 1800          # re-check a verified person every 30 minutes
BAD_TTL = 15           # don't hammer Telegram for someone who hasn't joined
NAME_RE = re.compile(r"\b(jay|jossy)\b", re.I)

PRIVATE_TYPES = ["text", "voice", "photo", "sticker", "video", "document",
                 "audio", "video_note"]


def _load_config():
    try:
        with open(CONFIG_FILE, "r") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict) and isinstance(cfg.get("items"), list):
            cfg.setdefault("on", True)
            return cfg
    except Exception:
        pass
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _save_config(cfg):
    try:
        with open(CONFIG_FILE + ".tmp", "w") as f:
            f.write(json.dumps(cfg))
        os.replace(CONFIG_FILE + ".tmp", CONFIG_FILE)
    except Exception as e:
        print(f"[gate] could not save {CONFIG_FILE}: {e}")


def _join_words(names):
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def register(bot, owner_id=0):
    state = {"me": None}
    cfg = _load_config()
    ok_at = {}                   # user_id -> time verified
    bad = {}                     # user_id -> (time, [labels still to join])
    prompted = {}                # (chat_id, user_id) -> last prompt time
    logged = {}                  # user_id -> last notice time
    alerted = {}                 # chat ref -> last technical alert time
    esc = lambda s: html.escape(str(s), quote=False)

    def me():
        if state["me"] is None:
            state["me"] = bot.get_me()
        return state["me"]

    def is_owner(user):
        return bool(owner_id) and user is not None and user.id == owner_id

    def alert(ref, text):
        if owner_id and time.time() - alerted.get(str(ref), 0) > 1800:
            alerted[str(ref)] = time.time()
            try:
                bot.send_message(owner_id, text)
            except Exception:
                pass

    def active_items():
        return cfg["items"] if cfg.get("on", True) else []

    def changed():
        """The list changed: everyone is checked again against the new rules."""
        ok_at.clear()
        bad.clear()
        _save_config(cfg)

    # ------------------------------------------------------------ membership
    def is_in(chat_ref, uid):
        """True / False, or None if Telegram would not tell me."""
        try:
            m = bot.get_chat_member(chat_ref, uid)
        except Exception as e:
            print(f"[gate] could not check {chat_ref} for {uid}: {e}")
            return None
        if m.status in ("member", "administrator", "creator"):
            return True
        if m.status == "restricted":
            return bool(getattr(m, "is_member", False))
        return False

    def joined(item, uid):
        r = is_in(item["ref"], uid) if item.get("ref") else None
        if r is None and item.get("alt"):
            r = is_in(item["alt"], uid)
        return r

    def check(uid, force=False):
        """The labels of the chats the person still has to join (empty = all good)."""
        items = active_items()
        if not items:
            return []
        now = time.time()
        if not force:
            t = ok_at.get(uid)
            if t and now - t < OK_TTL:
                return []
            b = bad.get(uid)
            if b and now - b[0] < BAD_TTL:
                return b[1]
        missing = []
        for item in items:
            r = joined(item, uid)
            if r is None:
                alert(item.get("ref"), "⚠️ Force join can't check "
                      f"{item.get('ref') or item.get('alt')}. Make sure Jay is a member there "
                      "(an admin for channels). Until then, nobody is blocked for it.")
            elif r is False:
                missing.append(item["label"])
        if missing:
            bad[uid] = (now, missing)
            ok_at.pop(uid, None)
        else:
            ok_at[uid] = now
            bad.pop(uid, None)
        return missing

    # ------------------------------------------------------------ is this "using Jay"?
    def command_for_me(text):
        first = text.split()[0]
        if "@" in first:
            return first.split("@", 1)[1].lower() == (me().username or "").lower()
        return True

    def is_usage(message):
        if message.chat.type == "private":
            return True
        if message.chat.type not in ("group", "supergroup"):
            return False
        if message.content_type not in ("text", "voice", "photo"):
            return False
        text = message.text or message.caption or ""
        if text.startswith("/"):
            return command_for_me(text)
        reply = message.reply_to_message
        if reply is not None and reply.from_user is not None and reply.from_user.id == me().id:
            return True
        if calco and calco.is_solve_request(reply, text):
            return True                 # a plain "solve" under a puzzle is also using Jay
        uname = me().username or ""
        if uname and f"@{uname}".lower() in text.lower():
            return True
        return bool(NAME_RE.search(text))

    def blocked(message):
        user = message.from_user
        if user is None or user.is_bot:
            return False
        if message.sender_chat is not None:
            return False
        if is_owner(user):
            return False
        if not active_items():
            return False
        if not is_usage(message):
            return False
        return bool(check(user.id))

    # ------------------------------------------------------------ /forcejoin (owner only)
    def parse_ref(token):
        """'@name', 't.me/name', 'https://t.me/name' or a numeric id -> (ref, url or None)."""
        t = token.strip()
        m = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})/?$", t)
        if m:
            return "@" + m.group(1), f"https://t.me/{m.group(1)}"
        if re.fullmatch(r"@[A-Za-z0-9_]{4,}", t):
            return t, f"https://t.me/{t[1:]}"
        if re.fullmatch(r"-?\d{6,}", t):
            return int(t), None
        return None, None

    def jay_can_check(item):
        try:
            st = bot.get_chat_member(item.get("ref") or item.get("alt"), me().id).status
            return st in ("member", "administrator", "creator")
        except Exception:
            return False

    def show_list():
        lines = []
        for i, item in enumerate(cfg["items"], 1):
            ok = jay_can_check(item)
            lines.append(f"{i}. {esc(item['label'])} — {esc(item.get('ref') or item.get('alt'))} "
                         f"{'✅' if ok else '⚠️ Jay is not in it, so he cannot check it'}")
        body = "\n".join(lines) or "Nothing on the list."
        return (f"🔒 <b>Force join is {'ON ✅' if cfg.get('on', True) else 'OFF ❌'}</b>\n"
                f"<blockquote>{body}</blockquote>\n"
                "/forcejoin add @name [label] · /forcejoin remove 1 · /forcejoin on or off")

    @bot.message_handler(commands=["forcejoin"])
    def forcejoin_command(message):
        if not is_owner(message.from_user):
            return                                    # silent for everyone else
        parts = (message.text or "").split(maxsplit=2)
        sub = parts[1].lower() if len(parts) > 1 else "list"
        rest = parts[2].strip() if len(parts) > 2 else ""
        reply = lambda text: bot.reply_to(message, text, parse_mode="HTML")

        if sub in ("list", "status", "show"):
            reply(show_list())
        elif sub in ("on", "off"):
            cfg["on"] = (sub == "on")
            changed()
            reply(f"🔒 Force join is now {'ON ✅' if cfg['on'] else 'OFF ❌'}.")
        elif sub == "add":
            tokens = rest.split()
            ref, url = parse_ref(tokens[0]) if tokens else (None, None)
            if ref is None:
                reply("Send it like this: /forcejoin add @channelname [label]\n"
                      "For a private chat: /forcejoin add -100123456789 https://t.me/+invite [label]")
                return
            tokens = tokens[1:]
            if isinstance(ref, int):
                if not tokens or not re.match(r"^https?://t\.me/", tokens[0]):
                    reply("A private chat needs its invite link too:\n"
                          "/forcejoin add -100123456789 https://t.me/+invite [label]")
                    return
                url = tokens.pop(0)
            try:
                chat = bot.get_chat(ref)
            except Exception:
                reply("I couldn't find that chat. Check the name, and make sure Jay is a member of it.")
                return
            kind = "channel" if chat.type == "channel" else "group"
            label = " ".join(tokens).strip()[:30] or (chat.title or kind.capitalize())[:30]
            item = {"ref": ref, "alt": None, "label": label, "url": url, "kind": kind}
            old = next((i for i in cfg["items"] if str(i.get("ref")).lower() == str(ref).lower()), None)
            if old:
                old.update(item)
            else:
                cfg["items"].append(item)
            changed()
            note = "" if jay_can_check(item) else (
                "\n⚠️ Jay is not a member there, so he can't check it yet. Add him "
                f"({'as an admin' if kind == 'channel' else 'to the group'}), "
                "or nobody will be blocked for it.")
            reply(f"✅ Added <b>{esc(label)}</b> ({esc(ref)}).{note}\n\n" + show_list())
        elif sub in ("remove", "del", "delete", "rm"):
            key = rest.strip().lower()
            target = None
            if key.isdigit() and 1 <= int(key) <= len(cfg["items"]):
                target = cfg["items"][int(key) - 1]
            else:
                ref, _ = parse_ref(key) if key else (None, None)
                for i in cfg["items"]:
                    if (ref is not None and str(i.get("ref")).lower() == str(ref).lower()) or \
                            i["label"].lower() == key:
                        target = i
                        break
            if target is None:
                reply("I don't see that one. Use the number from /forcejoin, like /forcejoin remove 2")
                return
            cfg["items"].remove(target)
            changed()
            reply(f"🗑 Removed <b>{esc(target['label'])}</b>.\n\n" + show_list())
        else:
            reply("Use /forcejoin, /forcejoin add @name, /forcejoin remove 1, /forcejoin on or /forcejoin off")

    # ------------------------------------------------------------ the prompt
    def tag(user):
        name = html.escape(user.first_name or "there", quote=False)
        return f'<a href="tg://user?id={user.id}">{name}</a>'

    def button(emoji, label, **kw):
        """Button with a premium icon when one is saved, else a normal emoji label."""
        try:
            import premoji
            icon = premoji.button_icon(emoji)
        except Exception:
            icon = None
        if icon:
            try:
                return types.InlineKeyboardButton(label, icon_custom_emoji_id=icon, **kw)
            except TypeError:
                pass
        return types.InlineKeyboardButton(f"{emoji} {label}", **kw)

    def keyboard(uid):
        m = types.InlineKeyboardMarkup()
        for item in active_items():                           # one button per chat, in list order
            emoji = "📢" if item.get("kind") == "channel" else "👥"
            m.row(button(emoji, item["label"], url=item["url"]))
        m.row(button("✅", "Verify", callback_data=f"gate:v:{uid}"))   # always last
        return m

    def prompt_text(user, missing):
        return (f"🔒 {tag(user)}, you need to join {esc(_join_words(missing))} before you can "
                "use Jay.\n\n<blockquote>1. Tap each button and join\n"
                "2. Come back and tap Verify</blockquote>")

    def notify_owner_group(message, missing):
        user = message.from_user
        now = time.time()
        if now - logged.get(user.id, 0) < 3600:
            return
        logged[user.id] = now
        where = ("a private chat" if message.chat.type == "private"
                 else f"<b>{esc(message.chat.title or 'a group')}</b>")
        handle = f"@{user.username}" if user.username else "no username"
        marks = "  ·  ".join(f"{esc(i['label'])}: {'❌' if i['label'] in missing else '✅'}"
                             for i in active_items())
        text = (f"🚪 <b>Not joined yet</b>\n"
                f"{tag(user)} ({handle}, <code>{user.id}</code>) tried to use Jay in {where}.\n"
                f"{marks}")
        if not owner_id:
            return
        try:
            bot.send_message(owner_id, text, parse_mode="HTML")      # your DM only
        except Exception as e:
            print(f"[gate] could not DM the owner: {e}")

    @bot.message_handler(func=blocked, content_types=PRIVATE_TYPES)
    def gate_prompt(message):
        user = message.from_user
        missing = bad.get(user.id, (0, [i["label"] for i in active_items()]))[1]
        key = (message.chat.id, user.id)
        gap = 10 if message.chat.type == "private" else 60
        if time.time() - prompted.get(key, 0) >= gap:
            prompted[key] = time.time()
            try:
                bot.reply_to(message, prompt_text(user, missing),
                             parse_mode="HTML", reply_markup=keyboard(user.id))
            except Exception as e:
                print(f"[gate] could not send the prompt: {e}")
        notify_owner_group(message, missing)

    # ------------------------------------------------------------ Verify button
    @bot.callback_query_handler(func=lambda c: bool(c.data) and c.data.startswith("gate:v:"))
    def gate_verify(call):
        try:
            target = int(call.data.split(":")[2])
        except Exception:
            bot.answer_callback_query(call.id)
            return
        if call.from_user.id != target:
            bot.answer_callback_query(call.id, "This button is for someone else.", show_alert=True)
            return
        missing = check(target, force=True)
        if missing:
            bot.answer_callback_query(
                call.id, f"You haven't joined {_join_words(missing)} yet. Tap each button first.",
                show_alert=True)
            return
        bot.answer_callback_query(call.id, "Verified ✅")
        try:
            bot.edit_message_text(
                f"✅ {tag(call.from_user)} is verified. You can use Jay now! 🍷",
                chat_id=call.message.chat.id, message_id=call.message.message_id,
                parse_mode="HTML")
            if call.message.chat.type != "private":
                t = threading.Timer(
                    10, lambda: bot.delete_message(call.message.chat.id, call.message.message_id))
                t.daemon = True
                t.start()
        except Exception as e:
            print(f"[gate] could not edit the prompt: {e}")

    print("[gate] force join active: " + (
        ", ".join(i["label"] for i in cfg["items"]) if cfg.get("on", True) and cfg["items"]
        else "OFF (no chats required)"))
