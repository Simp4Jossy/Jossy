"""Group admin commands for Jay: /ban /unban /mute /unmute /promote + welcome message.

Replies are short and friendly. Raw Telegram errors (like "Error code: 400") are
written to the console only, never shown in the chat.
"""
import re
import html
import json
import time
import threading

from telebot import types

try:
    import config
except Exception:
    config = None

OWNER_ID = getattr(config, "OWNER_ID", 0) if config else 0
ADMIN_STATUSES = ("administrator", "creator")


def register_admin_handlers(bot):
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

    # ------------------------------------------------------------ welcome
    @bot.message_handler(content_types=["new_chat_members"])
    def welcome_new_members(message):
        if message.chat.type not in ("group", "supergroup"):
            return
        for member in message.new_chat_members:
            if member.id == my_id() or member.is_bot:
                continue
            title = html.escape(message.chat.title or "the group", quote=False)
            text = (f"Welcome to {title}, {tag(member.id, member.first_name)}! "
                    "Glad to have you here. Enjoy your stay!")
            try:
                bot.send_message(message.chat.id, text, parse_mode="HTML")
            except Exception as e:
                print(f"[admin] welcome error: {e}")
