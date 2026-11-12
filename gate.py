"""Join gate for Jay.

Nobody can use Jay until they have joined BOTH:
  * the group    @Jossy_dynasty
  * the channel  @Jossydynasty

When someone who hasn't joined messages Jay (private chat) or tries to use him in a
group (command, reply to him, @mention, or calling "Jay"), Jay answers with three
stacked buttons: Group (top), Channel (middle), Verify (bottom). The owner's group
also gets a short notice about who tried.

Jay must be a member of the group and the channel to check membership
(admin is best for the channel). If a check fails for a technical reason, nobody is
blocked and the owner gets one alert.
"""
import re
import time
import html
import threading

from telebot import types

try:
    import config
except Exception:
    config = None

CHANNEL = "@Jossydynasty"
GROUP_USERNAME = "@Jossy_dynasty"
GROUP_ID = -1004351377599
LOG_CHAT = getattr(config, "GATE_LOG_CHAT", -1004351377599) if config else -1004351377599

GROUP_URL = "https://t.me/Jossy_dynasty"
CHANNEL_URL = "https://t.me/Jossydynasty"

OK_TTL = 1800          # re-check a verified person every 30 minutes
BAD_TTL = 15           # don't hammer Telegram for someone who hasn't joined
NAME_RE = re.compile(r"\b(jay|jossy)\b", re.I)

PRIVATE_TYPES = ["text", "voice", "photo", "sticker", "video", "document",
                 "audio", "video_note"]


def register(bot, owner_id=0):
    state = {"me": None}
    ok_at = {}                   # user_id -> time verified
    bad = {}                     # user_id -> (time, missing set)
    prompted = {}                # (chat_id, user_id) -> last prompt time
    logged = {}                  # user_id -> last notice time
    alerted = {"t": 0}

    def me():
        if state["me"] is None:
            state["me"] = bot.get_me()
        return state["me"]

    def alert(text):
        if owner_id and time.time() - alerted["t"] > 1800:
            alerted["t"] = time.time()
            try:
                bot.send_message(owner_id, text)
            except Exception:
                pass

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

    def in_group(uid):
        r = is_in(GROUP_ID, uid)
        return r if r is not None else is_in(GROUP_USERNAME, uid)

    def check(uid, force=False):
        """Returns the set of things the person still has to join."""
        now = time.time()
        if not force:
            t = ok_at.get(uid)
            if t and now - t < OK_TTL:
                return set()
            b = bad.get(uid)
            if b and now - b[0] < BAD_TTL:
                return b[1]
        g, c = in_group(uid), is_in(CHANNEL, uid)
        if g is None or c is None:
            alert("⚠️ Join gate can't check membership. Make sure Jay is a member of "
                  f"{GROUP_USERNAME} and an admin of {CHANNEL}. Until then, nobody is blocked.")
        missing = set()
        if g is False:
            missing.add("group")
        if c is False:
            missing.add("channel")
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
        if owner_id and user.id == owner_id:
            return False
        if not is_usage(message):
            return False
        return bool(check(user.id))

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
        m.row(button("👥", "Group", url=GROUP_URL))               # top
        m.row(button("📢", "Channel", url=CHANNEL_URL))           # middle
        m.row(button("✅", "Verify", callback_data=f"gate:v:{uid}"))  # bottom
        return m

    def prompt_text(user, missing):
        if missing == {"group"}:
            need = "my group"
        elif missing == {"channel"}:
            need = "my channel"
        else:
            need = "my group and channel"
        return (f"🔒 {tag(user)}, you need to join {need} before you can use Jay.\n\n"
                "<blockquote>1. Tap Group and join\n2. Tap Channel and join\n"
                "3. Come back and tap Verify</blockquote>")

    def notify_owner_group(message, missing):
        user = message.from_user
        now = time.time()
        if now - logged.get(user.id, 0) < 3600:
            return
        if message.chat.id == LOG_CHAT:
            return
        logged[user.id] = now
        where = ("a private chat" if message.chat.type == "private"
                 else f"<b>{html.escape(message.chat.title or 'a group', quote=False)}</b>")
        handle = f"@{user.username}" if user.username else "no username"
        text = (f"🚪 <b>Not joined yet</b>\n"
                f"{tag(user)} ({handle}, <code>{user.id}</code>) tried to use Jay in {where}.\n"
                f"Group: {'❌' if 'group' in missing else '✅'}  ·  "
                f"Channel: {'❌' if 'channel' in missing else '✅'}")
        try:
            bot.send_message(LOG_CHAT, text, parse_mode="HTML")
        except Exception as e:
            print(f"[gate] could not post in the log group {LOG_CHAT}: {e}")

    @bot.message_handler(func=blocked, content_types=PRIVATE_TYPES)
    def gate_prompt(message):
        user = message.from_user
        missing = bad.get(user.id, (0, {"group", "channel"}))[1]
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
            if missing == {"group"}:
                msg = "You haven't joined the group yet. Tap Group first."
            elif missing == {"channel"}:
                msg = "You haven't joined the channel yet. Tap Channel first."
            else:
                msg = "You haven't joined the group and the channel yet."
            bot.answer_callback_query(call.id, msg, show_alert=True)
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

    print("[gate] join gate active: group + channel required")
