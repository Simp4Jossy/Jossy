"""Premium (custom) emoji for Jay.

How it works
  * The owner sends  /addemoji  together with one or more premium emojis
    (or replies to a message that contains them). Jay saves
    "normal emoji -> premium emoji id" in premium_emojis.json.
  * From then on, every message Jay sends or edits swaps those normal emojis for
    the premium ones. HTML messages get <tg-emoji> tags, plain messages get
    custom_emoji entities.
  * If Telegram refuses (see the note below) Jay silently resends the normal
    version, so nothing ever breaks.

Note: Telegram only lets a bot show premium emojis in message text if the bot has
extra usernames bought on Fragment. Without that, the emojis show as normal ones.

Owner commands: /addemoji, /delemoji <emoji>, /emojis
"""
import json
import re
import threading

PATH = "premium_emojis.json"
_lock = threading.Lock()
_map = {}                 # normal emoji (no variation selector) -> custom emoji id
_rx = None
_VS16 = "\ufe0f"


def _norm(e):
    return (e or "").replace(_VS16, "")


def _load():
    global _map
    try:
        with open(PATH, "r") as f:
            _map = json.load(f)
    except Exception:
        _map = {}
    _rebuild()


def _save():
    try:
        with open(PATH, "w") as f:
            json.dump(_map, f, ensure_ascii=False)
    except Exception as e:
        print(f"[premoji] save error: {e}")


def _rebuild():
    global _rx
    keys = sorted(_map, key=len, reverse=True)
    _rx = re.compile("(?:" + "|".join(re.escape(k) for k in keys) + ")" + _VS16 + "?") if keys else None


def lookup(emoji):
    return _map.get(_norm(emoji))


def to_html(text):
    """Swap mapped emojis for <tg-emoji> tags, leaving existing tags alone."""
    if not _rx or not text:
        return text
    out, inside = [], False
    for part in re.split(r"(<[^>]+>)", text):
        if part.startswith("<"):
            low = part.lower()
            if low.startswith("<tg-emoji"):
                inside = True
            elif low.startswith("</tg-emoji"):
                inside = False
            out.append(part)
        elif inside:
            out.append(part)
        else:
            out.append(_rx.sub(
                lambda m: f'<tg-emoji emoji-id="{_map[_norm(m.group(0))]}">{m.group(0)}</tg-emoji>',
                part))
    return "".join(out)


def to_entities(text):
    """custom_emoji entities for a plain-text message (offsets are UTF-16 units)."""
    from telebot import types
    if not _rx or not text:
        return []
    ents = []
    for m in _rx.finditer(text):
        offset = len(text[:m.start()].encode("utf-16-le")) // 2
        length = len(m.group(0).encode("utf-16-le")) // 2
        ents.append(types.MessageEntity(
            type="custom_emoji", offset=offset, length=length,
            custom_emoji_id=_map[_norm(m.group(0))]))
    return ents


def _convert(text, kw):
    """Returns (new_text, new_kwargs), or None if nothing changes."""
    if not _map or not isinstance(text, str):
        return None
    mode = (kw.get("parse_mode") or "").upper()
    if mode == "HTML":
        new = to_html(text)
        return (new, kw) if new != text else None
    if not mode and not kw.get("entities"):
        ents = to_entities(text)
        if ents:
            kw2 = dict(kw)
            kw2["entities"] = ents
            return text, kw2
    return None


def install(bot):
    """Wrap send_message / edit_message_text on this bot instance."""
    from telebot.apihelper import ApiTelegramException
    _load()
    orig_send, orig_edit = bot.send_message, bot.edit_message_text

    def send_message(chat_id, text, *args, **kw):
        conv = None if args else _convert(text, kw)
        if conv:
            try:
                return orig_send(chat_id, conv[0], **conv[1])
            except ApiTelegramException as e:
                print(f"[premoji] premium emoji refused, sending normal version: {e}")
        return orig_send(chat_id, text, *args, **kw)

    def edit_message_text(text, *args, **kw):
        conv = None if args else _convert(text, kw)
        if conv:
            try:
                return orig_edit(conv[0], **conv[1])
            except ApiTelegramException as e:
                if "not modified" in str(e).lower():
                    raise
                print(f"[premoji] premium emoji refused, editing with normal version: {e}")
        return orig_edit(text, *args, **kw)

    orig_audio = bot.send_audio

    def send_audio(chat_id, audio, *args, **kw):
        cap = kw.get("caption")
        if _map and not args and cap and (kw.get("parse_mode") or "").upper() == "HTML":
            new_cap = to_html(cap)
            if new_cap != cap:
                try:
                    return orig_audio(chat_id, audio, **dict(kw, caption=new_cap))
                except ApiTelegramException as e:
                    print(f"[premoji] premium emoji refused in caption, resending normal: {e}")
                    if hasattr(audio, "seek"):
                        audio.seek(0)
        return orig_audio(chat_id, audio, *args, **kw)

    bot.send_message = send_message
    bot.edit_message_text = edit_message_text
    bot.send_audio = send_audio


def button_icon(emoji):
    """Premium icon id for an inline button, or None (buttons need Bot API 9.4+)."""
    return lookup(emoji)


def _utf16_slice(text, offset, length):
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le", "ignore")


def register(bot, owner_id):
    """Owner-only commands for managing the emoji map."""

    def owner_only(message):
        if owner_id and message.from_user.id == owner_id:
            return True
        bot.reply_to(message, "Only the owner can use this command.")
        return False

    def custom_pairs(msg):
        pairs = []
        text = msg.text or msg.caption or ""
        for e in (msg.entities or msg.caption_entities or []):
            if e.type == "custom_emoji" and getattr(e, "custom_emoji_id", None):
                base = _utf16_slice(text, e.offset, e.length)
                if base:
                    pairs.append((base, e.custom_emoji_id))
        return pairs

    @bot.message_handler(commands=["addemoji"])
    def add_emoji(message):
        if not owner_only(message):
            return
        pairs = custom_pairs(message)
        if message.reply_to_message:
            pairs += custom_pairs(message.reply_to_message)
        if not pairs:
            bot.reply_to(
                message,
                "Send /addemoji together with the premium emojis you want, for example:\n"
                "/addemoji (premium 👋) (premium 🍷)\n"
                "or reply to a message that has them.")
            return
        with _lock:
            for base, cid in pairs:
                _map[_norm(base)] = cid
            _save()
            _rebuild()
        shown = " ".join(b for b, _ in pairs)
        bot.reply_to(
            message,
            f"✅ Saved {len(pairs)} premium emoji(s): {shown}\n"
            "Jay will now use them wherever he uses the normal version.")

    @bot.message_handler(commands=["delemoji"])
    def del_emoji(message):
        if not owner_only(message):
            return
        text = (message.text or "").split(maxsplit=1)
        key = _norm(text[1].strip()) if len(text) > 1 else ""
        with _lock:
            if key and key in _map:
                _map.pop(key)
                _save()
                _rebuild()
                bot.reply_to(message, f"Removed {key}.")
            else:
                bot.reply_to(message, "Usage: /delemoji 👋 (the normal emoji you mapped)")

    @bot.message_handler(commands=["emojis"])
    def list_emojis(message):
        if not owner_only(message):
            return
        if not _map:
            bot.reply_to(message, "No premium emojis saved yet. Use /addemoji.")
            return
        bot.reply_to(message, "Mapped emojis: " + " ".join(_map.keys()))
