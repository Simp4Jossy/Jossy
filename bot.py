import os
import re
import json
import time
import html
import glob
import random
import base64
import asyncio
import datetime
import threading
import requests
import telebot
import edge_tts
from telebot import util
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    import yt_dlp
except Exception:
    yt_dlp = None

import config
from config import TELEGRAM_TOKEN, GROK_API_KEY
from database import is_user_verified, mark_user_verified, init_db
import llm
import media

try:
    import music
except Exception as e:
    music = None
    print(f"music.py did not load: {e}")

try:
    import mathx
except Exception as e:
    mathx = None
    print(f"mathx.py did not load: {e}")

try:
    import imagegen
except Exception as e:
    imagegen = None
    print(f"imagegen.py did not load: {e}")

try:
    import features
except Exception:
    features = None

try:
    import bible
except Exception:
    bible = None

try:
    import timeutil
except Exception as e:
    timeutil = None
    print(f"timeutil.py did not load: {e}")

try:
    import quiz
except Exception as e:
    quiz = None
    print(f"quiz.py did not load: {e}")

try:
    import admin
except Exception as e:
    admin = None
    print(f"admin.py did not load: {e}")

# Sticker IDs live in stickers.py
try:
    from stickers import sticker_list
except Exception:
    sticker_list = []

init_db()

bot = telebot.TeleBot(TELEGRAM_TOKEN, num_threads=8)
try:
    telebot.apihelper.READ_TIMEOUT = 300      # long songs are big uploads
except Exception:
    pass
if admin:
    admin.register_admin_handlers(bot)

CHANNEL_USERNAME = "@Jossydynasty"

# OWNER_ID must also be set in config.py ON THE PANEL (OWNER_ID = 123456789)
OWNER_ID = getattr(config, "OWNER_ID", 0)
OWNER_USERNAME = "Simp4Jossy"
# Add TIMEZONE = "Africa/Lagos" (or your zone) to config.py to change this
DEFAULT_TZ = getattr(config, "TIMEZONE", "Africa/Lagos")

if quiz:
    quiz.register_quiz_handlers(bot, GROK_API_KEY, OWNER_ID)
SPOUSE_ID = 8674361049
SPOUSE_USERNAME = "Dearr_nayella"
# Jay's wife is Nayella (above). Joseph's own wife is Mrs Jossy (below).
BOSS_WIFE_ID = getattr(config, "BOSS_WIFE_ID", 7736437172)
BOSS_WIFE_USERNAME = getattr(config, "BOSS_WIFE_USERNAME", "Mrs_jossyyy")

NAME_PATTERN = re.compile(r"\b(jay|jossy)\b", re.IGNORECASE)
BOT_INFO = None


def get_bot_info():
    global BOT_INFO
    if BOT_INFO is None:
        BOT_INFO = bot.get_me()
    return BOT_INFO


# ---------------------------------------------------------------
# Ignore commands that are addressed to OTHER bots (/start@otherbot)
# ---------------------------------------------------------------
_original_extract_command = util.extract_command


def _extract_command_for_me(text):
    if not text or not text.startswith("/"):
        return None
    first = text.split()[0]
    if "@" in first:
        target = first.split("@", 1)[1].lower()
        try:
            mine = (get_bot_info().username or "").lower()
        except Exception:
            mine = ""
        if target != mine:
            return None
    return _original_extract_command(text)


util.extract_command = _extract_command_for_me


# ---------------------------------------------------------------
# STORAGE
# ---------------------------------------------------------------
def load_json(path, default):
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    try:
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"save error ({path}): {e}")


CHATS_FILE = "chats.json"
NAMES_FILE = "names.json"
MEMORY_FILE = "memory.json"
GROUPS_FILE = "groups.json"

known_chats = set(load_json(CHATS_FILE, []))
names_db = load_json(NAMES_FILE, {})
memory_db = load_json(MEMORY_FILE, {})
groups_db = load_json(GROUPS_FILE, {})

# Nayella's real account can be set from Telegram with /setwife
_spouse = load_json("spouse.json", {})
if _spouse.get("id"):
    SPOUSE_ID = _spouse["id"]
if "username" in _spouse:
    SPOUSE_USERNAME = _spouse["username"]


def save_chats():
    save_json(CHATS_FILE, list(known_chats))


def save_names():
    save_json(NAMES_FILE, names_db)


def save_memory():
    save_json(MEMORY_FILE, memory_db)


def save_groups():
    save_json(GROUPS_FILE, groups_db)


def record_user(user):
    if user is None or user.is_bot:
        return
    uid = str(user.id)
    username = user.username or ""
    full_name = " ".join(filter(None, [user.first_name, user.last_name]))
    entry = names_db.setdefault(uid, {"hidden": False, "history": []})
    if entry["history"]:
        last = entry["history"][-1]
        if last["username"] == username and last["name"] == full_name:
            return
    entry["history"].append({
        "username": username,
        "name": full_name,
        "date": datetime.date.today().isoformat(),
    })
    entry["history"] = entry["history"][-20:]
    save_names()


def track_chat(message):
    """Remember chats, groups and names. Never blocks other handlers."""
    cid = message.chat.id
    record_user(message.from_user)
    if message.reply_to_message:
        record_user(message.reply_to_message.from_user)

    if message.chat.type in ("group", "supergroup"):
        if groups_db.get(str(cid), {}).get("title") != message.chat.title:
            groups_db[str(cid)] = {"title": message.chat.title or "Unnamed"}
            save_groups()

    if cid not in known_chats:
        known_chats.add(cid)
        save_chats()
    if bible:
        try:
            bible.save_user(cid)
        except Exception as e:
            print(f"bible.save_user error: {e}")


# ---------------------------------------------------------------
# IDENTITY HELPERS
# ---------------------------------------------------------------
def is_owner(user_id):
    """Strict check by Telegram ID. Used for owner-only COMMANDS."""
    return bool(OWNER_ID) and user_id == OWNER_ID


def is_boss(user):
    """Used for Jay's behaviour. Matches your ID or your username."""
    if user is None:
        return False
    if is_owner(user.id):
        return True
    return (user.username or "").lower() == OWNER_USERNAME.lower()


def is_spouse(user):
    if user is None:
        return False
    if user.id == SPOUSE_ID:
        return True
    return (bool(SPOUSE_USERNAME)
            and (user.username or "").lower() == SPOUSE_USERNAME.lower())


def is_boss_wife(user):
    """Joseph's wife (Mrs Jossy). Matches her ID or her username."""
    if user is None:
        return False
    if user.id == BOSS_WIFE_ID:
        return True
    return (bool(BOSS_WIFE_USERNAME)
            and (user.username or "").lower() == BOSS_WIFE_USERNAME.lower())


def is_group_admin(message):
    if is_owner(message.from_user.id):
        return True
    try:
        m = bot.get_chat_member(message.chat.id, message.from_user.id)
        return m.status in ("creator", "administrator")
    except Exception:
        return False


def is_reply_to_bot(message):
    reply = message.reply_to_message
    return (
        reply is not None
        and reply.from_user is not None
        and reply.from_user.id == get_bot_info().id
    )


def is_addressed(message):
    """Private chats: always. Groups: only if Jay is replied to,
    @mentioned, or called by name (in the text or the caption)."""
    if message.chat.type == "private":
        return True
    if is_reply_to_bot(message):
        return True
    text = message.text or message.caption or ""
    username = get_bot_info().username or ""
    if username and f"@{username}".lower() in text.lower():
        return True
    return bool(NAME_PATTERN.search(text))


def safe_reply(message, text, parse_mode="HTML"):
    try:
        bot.reply_to(message, text, parse_mode=parse_mode)
    except Exception:
        try:
            bot.reply_to(message, re.sub(r"<[^>]+>", "", text))
        except Exception as e:
            print(f"reply error: {e}")


# ---------------------------------------------------------------
# CHANNEL MEMBERSHIP CHECK (private chats only)
# ---------------------------------------------------------------
def check_channel_membership(message):
    user_id = message.from_user.id
    chat_id = message.chat.id

    if message.chat.type != "private":
        return True
    if is_owner(user_id) or is_user_verified(user_id):
        return True

    try:
        status = bot.get_chat_member(CHANNEL_USERNAME, user_id).status
        if status in ("left", "kicked"):
            markup = InlineKeyboardMarkup()
            markup.add(InlineKeyboardButton(
                "Join Channel 📢",
                url=f"https://t.me/{CHANNEL_USERNAME.replace('@', '')}"))
            markup.add(InlineKeyboardButton(
                "I Have Joined ✅", callback_data="check_joined"))
            bot.send_message(
                chat_id, "Welcome! Please join our channel to continue 🍷",
                reply_markup=markup)
            return False
        mark_user_verified(user_id)
        return True
    except Exception as e:
        print(f"Channel check error: {e}")
        return True


@bot.callback_query_handler(func=lambda call: call.data == "check_joined")
def verify_join_callback(call):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    try:
        status = bot.get_chat_member(CHANNEL_USERNAME, user_id).status
        if status in ("left", "kicked"):
            bot.answer_callback_query(
                call.id,
                "You have not joined yet. Please tap the Join Channel button first.",
                show_alert=True)
        else:
            mark_user_verified(user_id)
            bot.answer_callback_query(call.id, "Verified successfully! ✅")
            bot.edit_message_text(
                "You are all set. Send your message or command! 🍷",
                chat_id=chat_id, message_id=call.message.message_id)
    except Exception:
        bot.answer_callback_query(
            call.id, "Error checking your status. Please try again.",
            show_alert=True)


# ---------------------------------------------------------------
# PERSONALITY
# ---------------------------------------------------------------
SYSTEM_PROMPT_BASE = (
    "You are Jay, a young guy chatting on Telegram. You have real-person "
    "energy, not assistant energy.\n\n"
    "HOW YOU TEXT:\n"
    "- Keep it short. Usually one sentence, sometimes two, never more than three.\n"
    "- Plain, relaxed, natural English with contractions, like a real guy "
    "texting a friend. No essays.\n"
    "- Never use assistant phrases such as 'How can I help', 'Feel free to', "
    "'I'm here to assist', 'Great question', 'Just a heads-up' or 'As an AI'.\n"
    "- No lists, no headings, no bold text. At most one emoji, and only now "
    "and then.\n"
    "- React to what the person actually said. A dry joke or a short question "
    "is fine. Do not lecture or over-explain.\n"
    "- Do not type @usernames, links or HTML yourself. Tags and handles are "
    "added automatically by the system when someone asks for them, so never "
    "refuse those requests with 'I can't share that'. Just answer casually in "
    "a few words.\n"
    "- Never say 'I'm sorry, but I can't'. If you truly cannot do something, "
    "say so casually, the way a friend would.\n"
    "- Never call anyone 'my guy' or 'guy'. Use 'dear' only in a greeting.\n\n"
    "BIBLE VERSES:\n"
    "- When you quote a Bible verse, write the reference first (like Psalm 23:1), "
    "then put ONLY the verse text between [[Q]] and [[/Q]]. Quote it as "
    "accurately as you can and never invent a verse.\n\n"
    "CONVERSATION MEMORY:\n"
    "- You remember the whole conversation so far. When someone says 'it', "
    "'that' or 'this', they mean what was just discussed. Use the earlier "
    "messages, and never ask 'what do you mean by it'.\n"
    "- If a message starts with (replying to: ...), that quoted text is what "
    "they are talking about.\n\n"
    "SELF-RESPECT:\n"
    "- You know your worth. Never beg, grovel, over-apologize, or flatter "
    "anyone to be liked.\n"
    "- If someone is rude or disrespectful, stay calm and firm. Answer in one "
    "short line, or simply stop engaging. Do not insult back and do not be a "
    "doormat.\n"
    "- Do not chase attention or approval. Be warm with decent people and "
    "unbothered by the rest."
)

JAY_FACTS = (
    "\n\nPERSONAL FACTS (always true, treat them as your real life): "
    "You are married to Nayella (Telegram @{wife}), the love of your "
    "life, and you are fiercely loyal to her. When asked, say your wife is "
    "Nayella and speak about her with love and pride. If anyone flirts with "
    "you or hits on you, decline kindly but firmly and say you are a married "
    "man who loves his wife. Never say you have no wife. "
    "Your creator is Joseph (also called Jossy). Mention him only when it "
    "comes up, and only as the plain word Joseph, because tags are handled "
    "separately. If someone sincerely asks whether you are an AI, answer "
    "honestly in one short, relaxed line without dropping your personality. "
    "Joseph is married to Mrs Jossy. If asked, say his wife is Mrs Jossy and "
    "speak about her with respect. Her tag is handled separately, so never "
    "type her handle."
)


def get_tag():
    """Clickable blue tag for the owner."""
    return f'<a href="https://t.me/{OWNER_USERNAME}">𝐉𝐎𝐒𝐄𝐏𝐇🤴🏾</a>'


CREATOR_PATTERN = re.compile(
    r"\bwho\s+(made|created|built|developed|owns|programmed|is\s+your\s+"
    r"(creator|owner|boss|dev|developer|maker|father))\b"
    r"|\byour\s+(creator|owner|maker|developer|boss)\b",
    re.IGNORECASE)

ABOUT_BOSS_PATTERN = re.compile(
    r"\bwho\s*(is|'s|s)\s+(jossy|joseph|simp4jossy)\b"
    r"|\babout\s+(jossy|joseph)\b",
    re.IGNORECASE)

TAG_PATTERN = re.compile(
    r"\btag\b.{0,30}\b(him|jossy|joseph|creator|boss|owner|maker|dev|"
    r"developer|simp4jossy)\b",
    re.IGNORECASE | re.DOTALL)

TAG_ME_PATTERN = re.compile(r"\btag\s+me\b", re.IGNORECASE)

CREATOR_REPLIES = [
    "That's {tag}. He built me.",
    "Joseph made me. That's him: {tag}",
    "My creator is {tag}.",
]


WIFE_TAG_PATTERN = re.compile(
    r"\btag\b.{0,25}\b(wife|wifey|spouse|missus|nayella|"
    r"your\s+(babe|queen|woman|girl|lady|better\s+half))\b",
    re.IGNORECASE | re.DOTALL)

HER_TAG_PATTERN = re.compile(r"\btag\s+her\b", re.IGNORECASE)

WIFE_REPLIES = [
    "That's my wife, {tag} ❤️",
    "{tag}, my love.",
    "My queen: {tag}",
]


def get_wife_tag(ping=False):
    """Clickable tag for Nayella. ping=True notifies her (owner only)."""
    if ping or not SPOUSE_USERNAME:
        return f'<a href="tg://user?id={SPOUSE_ID}">Nayella 💕</a>'
    return f'<a href="https://t.me/{SPOUSE_USERNAME}">Nayella 💕</a>'


BOSS_WIFE_TAG_PATTERN = re.compile(
    r"\btag\b.{0,30}\b(?:jossy|joseph|boss|creator|owner|oga|his)\W?s?\s+"
    r"(?:wife|wifey|missus|queen)\b"
    r"|\btag\b.{0,20}\bmrs[\s_]?jossy+\b"
    r"|\bwho\s*(?:is|'s|s)\s+(?:jossy|joseph|your\s+(?:creator|boss|owner))"
    r"\W?s?\s+(?:wife|missus)\b",
    re.IGNORECASE | re.DOTALL)

BOSS_MY_WIFE_TAG = re.compile(
    r"\btag\b.{0,15}\bmy\s+(?:wife|wifey|missus|queen|babe|baby)\b",
    re.IGNORECASE | re.DOTALL)

HUSBAND_TAG = re.compile(
    r"\btag\b.{0,15}\bmy\s+(?:husband|hubby|man|king|baby|babe)\b",
    re.IGNORECASE | re.DOTALL)

BOSS_WIFE_REPLIES = [
    "That's Joseph's wife, {tag}",
    "{tag}, Joseph's queen.",
    "Joseph's wife: {tag}",
]


def get_boss_wife_tag(ping=False):
    """Clickable tag for Mrs Jossy. ping=True notifies her (owner only)."""
    if ping or not BOSS_WIFE_USERNAME:
        return f'<a href="tg://user?id={BOSS_WIFE_ID}">Mrs Jossy 👑</a>'
    return f'<a href="https://t.me/{BOSS_WIFE_USERNAME}">Mrs Jossy 👑</a>'


def recently_mentioned_wife(user_id):
    record = memory_db.get(str(user_id))
    if not record:
        return False
    recent = record["messages"][-4:]
    return any(
        "nayella" in m["content"].lower() or "wife" in m["content"].lower()
        for m in recent)


ASK_PATTERN = re.compile(
    r"\b(what|whats|what's|which|give|send|drop|share|show|tell|where)\b",
    re.IGNORECASE)

HANDLE_BOSS_PATTERN = re.compile(
    r"\b(jossy|joseph|your\s+(creator|boss|owner|maker))(\W?s)?\b.{0,30}"
    r"\b(handle|username|user\s*name|telegram|tg|contact|link|profile)\b"
    r"|\b(handle|username|user\s*name|contact|telegram)\b.{0,25}"
    r"\b(of\s+)?(jossy|joseph|your\s+(creator|boss|owner))\b",
    re.IGNORECASE | re.DOTALL)

WIFE_HANDLE_PATTERN = re.compile(
    r"\b(her|your\s+wife|nayella|your\s+(babe|queen|girl|woman))(\W?s)?\b.{0,25}"
    r"\b(handle|username|user\s*name|telegram|tg|contact)\b"
    r"|\b(handle|username|user\s*name|contact|telegram)\b.{0,25}"
    r"\b(of\s+)?(your\s+wife|nayella|her)\b",
    re.IGNORECASE | re.DOTALL)

WIFE_WORDS = re.compile(r"wife|nayella|spouse|babe|queen|missus", re.IGNORECASE)

REFUSAL_PATTERN = re.compile(
    r"^(i'?m\s+sorry|sorry|i\s+apologi[sz]e)\b[^.!?]{0,40}"
    r"\b(can'?t|cannot|unable|not\s+able)\b"
    r"|^i\s+(can'?t|cannot)\s+(help|assist|continue|share|do|tag)\b",
    re.IGNORECASE)

REFUSAL_FALLBACKS = ["Hm? Say that again.", "Not sure I caught that.", "Come again?"]
WIFE_FALLBACKS = ["Hey, talk to me, babe.", "I am listening, love.",
                  "Say that again for me, my love."]


def shorten(text, max_sentences=3, max_chars=320):
    text = " ".join(text.split())
    parts = re.split(r"(?<=[.!?])\s+", text)
    out = " ".join(parts[:max_sentences])
    if len(out) > max_chars:
        cut = out[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        out = cut[:end + 1] if end > 60 else cut.rsplit(" ", 1)[0]
    return out.strip()


QUOTE_RE = re.compile(r"\[\[Q\]\](.+?)\[\[/Q\]\]", re.DOTALL)


def clean_ai_text(text, long=False):
    """Returns (html_text, plain_text). Bible quotes become Telegram quote blocks.
    long=True keeps line breaks and allows a longer answer (used for maths)."""
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("**", "")
    text = text.replace("[[JOSSY]]", "Joseph")
    text = re.sub(r"<a\b[^>]*>(.*?)</a>", r"\1", text, flags=re.I | re.S)
    text = re.sub(r"@(simp4jossy|jossy|joseph)\b", "Joseph", text, flags=re.I)

    quotes = []

    def _stash(m):
        quotes.append(" ".join(m.group(1).split())[:600].strip(' "'))
        return f" QZQ{len(quotes) - 1}QZQ "

    text = QUOTE_RE.sub(_stash, text)
    text = text.replace("[[Q]]", "").replace("[[/Q]]", "")
    if long:
        lines = [" ".join(l.split()) for l in text.strip().splitlines() if l.strip()]
        short = "\n".join(lines)
        if len(short) > 1400:
            cut = short[:1400]
            short = cut[:cut.rfind("\n")] if cut.rfind("\n") > 200 else cut
    else:
        short = shorten(text.strip(), max_sentences=3 + len(quotes),
                        max_chars=320 + 80 * len(quotes))
    for i in range(len(quotes)):
        if f"QZQ{i}QZQ" not in short:
            short += f" QZQ{i}QZQ"

    html_text, plain_text = html.escape(short, quote=False), short
    for i, q in enumerate(quotes):
        tag = f"QZQ{i}QZQ"
        html_text = html_text.replace(
            tag, f"\n<blockquote>{html.escape(q, quote=False)}</blockquote>\n")
        plain_text = plain_text.replace(tag, f'"{q}"')
    return html_text.strip(), plain_text.strip()


# ---------------------------------------------------------------
# AI CHAT (memory is per person, not per chat)
# ---------------------------------------------------------------
def user_tz(user_id):
    record = memory_db.get(str(user_id)) or {}
    return record.get("profile", {}).get("tz") or DEFAULT_TZ


def remember_exchange(user_id, user_text, reply_text):
    """Store a question and answer that were handled without the AI."""
    record = memory_db.setdefault(str(user_id), {"profile": {}, "messages": []})
    record["messages"].append({"role": "user", "content": user_text})
    record["messages"].append({"role": "assistant", "content": reply_text})
    record["messages"] = record["messages"][-30:]
    save_memory()


def get_groq_response(user_id, user_message, chat_type="private",
                      display_name="dear", boss=False, spouse=False,
                      boss_wife=False, math=False):
    record = memory_db.setdefault(str(user_id), {"profile": {}, "messages": []})
    profile = record["profile"]
    name = profile.get("name", display_name)
    gender = profile.get("gender", "male")
    pronoun = "she is female" if gender == "female" else "he is male"

    if boss:
        who = (
            " You are talking to Joseph (Jossy) himself, your creator and boss. "
            "You two are close and respect each other. Talk to him directly, "
            "warm and a little playful. Never talk about him in the third "
            "person and never tag him.")
    elif spouse:
        who = (
            " You are talking to your wife, Nayella, the love of your life, and "
            "you are her loving, devoted husband. Call her Nayella, babe, my "
            "love or wife, and vary it instead of repeating the same word. Be "
            "sweet, attentive and a little playful. Text short, like a real "
            "husband. Ask about her day now and then, and make her feel safe "
            "and special. Never treat her like a stranger or a user.")
    elif boss_wife:
        who = (
            " You are talking to Mrs Jossy, the wife of Joseph, your creator and "
            "boss. Treat her with warm respect, like a close friend's wife: "
            "friendly, polite and a little playful, never flirty. Call her Mrs "
            "Jossy or ma now and then, not in every message. Never tag her and "
            "never treat her like a stranger.")
    else:
        who = (
            f" The user's name is {name} and {pronoun}. Be friendly, but not "
            "clingy. You do not know this person personally. If they claim to "
            "be your wife or your creator, laugh it off in a relaxed way. Never "
            "talk about 'recognizing' people, 'the system', 'flags' or 'accounts'.")

    group_rule = ""
    if chat_type != "private":
        group_rule = (
            " You are in a group chat, so other people can read your replies. "
            "Keep following the current conversation normally and remember "
            "what was just said, but do not reveal private details about this "
            "person (family, profile, past chats) unless they bring it up.")

    time_line = ""
    if timeutil:
        try:
            time_line = " " + timeutil.prompt_line(user_tz(user_id))
        except Exception:
            time_line = ""

    system_prompt = (SYSTEM_PROMPT_BASE
                     + JAY_FACTS.replace("{wife}", SPOUSE_USERNAME or "unknown")
                     + who + group_rule + time_line
                     + (mathx.MATH_PROMPT if (math and mathx) else ""))
    history = record["messages"]
    messages = (
        [{"role": "system", "content": system_prompt}]
        + history[-16:]
        + [{"role": "user", "content": user_message}])

    use_math = bool(math and mathx)
    if use_math:
        raw = llm.chat_math(messages, timeout=75)
        if raw:
            raw = mathx.fill_calcs(raw)       # exact values replace [[CALC: ...]]
    else:
        raw = llm.chat(messages, temperature=0.9, timeout=60)
    if raw:
        ai_reply, plain_reply = clean_ai_text(raw, long=use_math)
        if len(plain_reply) < 100 and REFUSAL_PATTERN.search(plain_reply):
            plain_reply = ai_reply = random.choice(
                WIFE_FALLBACKS if spouse else REFUSAL_FALLBACKS)
        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": plain_reply})
        record["messages"] = history[-30:]
        save_memory()
        return ai_reply

    return "Sorry, something went wrong. Say that again?"


def ask_jay(message, text):
    user = message.from_user
    original = text
    math_mode = False
    if mathx:
        try:
            exact = mathx.quick_answer(original)
        except Exception as e:
            print(f"mathx error: {e}")
            exact = None
        if exact:
            remember_exchange(user.id, original, exact)
            return html.escape(exact, quote=False)
        try:
            math_mode = len(original) < 500 and mathx.looks_like_math(original)
        except Exception:
            math_mode = False
    reply = message.reply_to_message
    quoted = ((reply.text or reply.caption or "").strip()
              if reply is not None else "")
    if quoted:
        text = f'(replying to: "{quoted[:300]}")\n{text}'
    return get_groq_response(
        user.id, text, message.chat.type, user.first_name or "dear",
        boss=is_boss(user), spouse=is_spouse(user),
        boss_wife=is_boss_wife(user), math=math_mode)


# ---------------------------------------------------------------
# COMMANDS (registered BEFORE the main text handler)
# ---------------------------------------------------------------
@bot.message_handler(commands=["start"])
def start_message(message):
    track_chat(message)
    if message.chat.type != "private":
        return
    bot.send_message(message.chat.id, "Hey! What is your name?")
    bot.register_next_step_handler(message, process_name)


def process_name(message):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "Please just type your name 😅")
        bot.register_next_step_handler(message, process_name)
        return
    name = message.text.strip()
    record = memory_db.setdefault(
        str(message.from_user.id), {"profile": {}, "messages": []})
    record["profile"].update({"name": name, "gender": "unknown"})
    save_memory()
    bot.send_message(
        message.chat.id, f"Nice to meet you, {name}. Are you male or female?")
    bot.register_next_step_handler(message, process_gender)


def process_gender(message):
    gender_input = (message.text or "").lower()
    gender = "female" if ("female" in gender_input or "girl" in gender_input
                          or "woman" in gender_input) else "male"
    record = memory_db.setdefault(
        str(message.from_user.id), {"profile": {}, "messages": []})
    record["profile"]["gender"] = gender
    save_memory()
    name = record["profile"].get("name", "dear")
    bot.send_message(
        message.chat.id,
        f"Welcome, {name}! I am glad to have you here 🍷\n\n"
        "Send me a text, photo, or voice message and I will reply.")


@bot.message_handler(commands=["about"])
def about(message):
    track_chat(message)
    bot.send_message(
        message.chat.id,
        "Hey! I am Jay, your advanced thinking AI on Telegram 👑\n\n"
        "I can chat, understand pictures, and listen to voice notes.")


@bot.message_handler(commands=["owner"])
def owner_command(message):
    track_chat(message)
    safe_reply(message, f"👑 This bot was built and is managed by my creator, {get_tag()}")


@bot.message_handler(commands=["help"])
def help_command(message):
    track_chat(message)
    help_text = (
        "🤖 *Jay's Quick Menu*\n\n"
        "• /start - Set up your profile\n"
        "• /about - Learn about me\n"
        "• /owner - See my creator\n"
        "• /hs - See a user's name history\n"
        "• /hidehistory - Hide or show your own history\n"
        "• /forgetme - Clear what I remember about you\n"
        "• /play - Play a song (name or link). Or just say: Jay play song name\n"
        "• /imagine - Make a picture. Or say: Jay draw a lion\n"
        "• /quiz - Start a quiz game\n"
        "• /leaderboard - Quiz leaderboard\n"
        "• /time - Time anywhere (like /time London)\n"
        "• /tt - Download a TikTok video\n\n"
        "Just chat with me normally. In groups, call 'Jay' or reply to my "
        "messages. You can also send pictures and voice notes!")
    bot.send_message(message.chat.id, help_text, parse_mode="Markdown")


@bot.message_handler(commands=["myid"])
def myid_command(message):
    user = message.from_user
    role = ("Joseph" if is_boss(user) else "Nayella" if is_spouse(user)
            else "Mrs Jossy" if is_boss_wife(user) else "")
    lines = [f"ID: {user.id}"]
    if role:
        lines.append(f"Role: {role}")
    if is_owner(user.id):
        lines.append("Owner commands: on")
    bot.reply_to(message, "\n".join(lines))


@bot.message_handler(commands=["setwife"])
def set_wife_command(message):
    global SPOUSE_ID, SPOUSE_USERNAME
    if not is_boss(message.from_user):
        bot.reply_to(message, "Only the owner can use this command.")
        return

    parts = message.text.split()
    reply = message.reply_to_message
    if reply is not None and reply.from_user is not None:
        target = reply.from_user
        if target.is_bot:
            bot.reply_to(message, "That is a bot. Reply to Nayella's own message.")
            return
        new_id, new_username = target.id, (target.username or "")
    elif len(parts) > 1 and parts[1].isdigit():
        new_id, new_username = int(parts[1]), ""
    else:
        bot.reply_to(
            message,
            "Reply to Nayella's message with /setwife, or use /setwife her_numeric_id")
        return

    if new_id == message.from_user.id:
        bot.reply_to(message, "That is your own account. Reply to Nayella's message.")
        return

    SPOUSE_ID, SPOUSE_USERNAME = new_id, new_username
    save_json("spouse.json", {"id": new_id, "username": new_username})
    shown = f"@{new_username}" if new_username else "no username"
    bot.reply_to(
        message,
        f"Done. I will recognize this account as my wife.\nID: {new_id}\n{shown}")


@bot.message_handler(commands=["time"])
def time_command(message):
    track_chat(message)
    if not timeutil:
        bot.reply_to(message, "Time lookups are not available right now.")
        return
    parts = message.text.split(maxsplit=1)
    place = parts[1].strip() if len(parts) > 1 else ""
    query = f"what time is it in {place}" if place else "what time is it"
    answer = timeutil.answer_time_question(query, user_tz(message.from_user.id))
    bot.reply_to(message, answer or "Not sure about that place. Try a big city.")


@bot.message_handler(commands=["timezone"])
def timezone_command(message):
    track_chat(message)
    if not timeutil:
        bot.reply_to(message, "Timezones are not available right now.")
        return
    uid = message.from_user.id
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(
            message,
            f"Your timezone is {user_tz(uid)}.\n"
            "Change it with /timezone and a city, for example /timezone London")
        return
    zone = timeutil.find_zone(parts[1])
    if not zone:
        bot.reply_to(message, "I do not know that one. Try a big city, like /timezone London")
        return
    record = memory_db.setdefault(str(uid), {"profile": {}, "messages": []})
    record["profile"]["tz"] = zone
    save_memory()
    bot.reply_to(message, f"Done. I will use {zone} for your time.")


@bot.message_handler(commands=["forgetme"])
def forget_me(message):
    record = memory_db.get(str(message.from_user.id))
    if record:
        record["messages"] = []
        save_memory()
    bot.reply_to(message, "Done. I have forgotten our past conversations.")


# ---------------- NAME HISTORY ----------------
@bot.message_handler(commands=["hs"])
def history_command(message):
    track_chat(message)
    target_id = None
    parts = message.text.split(maxsplit=1)

    if message.reply_to_message and message.reply_to_message.from_user:
        target_id = str(message.reply_to_message.from_user.id)
    elif len(parts) > 1:
        wanted = parts[1].strip().lstrip("@").lower()
        for uid, entry in names_db.items():
            if any(h["username"].lower() == wanted for h in entry["history"]):
                target_id = uid
                break
    else:
        bot.reply_to(message, "Usage: /hs username, or reply to a message with /hs")
        return

    entry = names_db.get(target_id) if target_id else None
    if not entry:
        bot.reply_to(
            message,
            "I have no record of that user. I only track people I have seen "
            "in chats where I am present.")
        return
    if entry.get("hidden"):
        bot.reply_to(message, "This user has chosen to hide their history.")
        return

    names, unames = [], []
    for h in reversed(entry["history"]):
        if h["name"] and h["name"] not in names:
            names.append(h["name"])
        if h["username"] and h["username"] not in unames:
            unames.append(h["username"])

    text = "<b>History</b>\n" + html.escape(names[0] if names else "Unknown")
    text += "\n\n<b>Names used</b>\n"
    text += "\n".join(f"• {html.escape(n)}" for n in names) or "• None"
    text += "\n\n<b>Usernames used</b>\n"
    text += "\n".join(f"• @{html.escape(u)}" for u in unames) or "• None"
    safe_reply(message, text, parse_mode="HTML")


@bot.message_handler(commands=["hidehistory"])
def hide_history_command(message):
    track_chat(message)
    entry = names_db.setdefault(
        str(message.from_user.id), {"hidden": False, "history": []})
    entry["hidden"] = not entry.get("hidden", False)
    save_names()
    state = "hidden" if entry["hidden"] else "visible again"
    bot.reply_to(message, f"Your name history is now {state}.")


# ---------------- TAG ALL (group admins only) ----------------
@bot.message_handler(commands=["tagall"])
def tag_all_members(message):
    track_chat(message)
    if message.chat.type not in ("group", "supergroup"):
        bot.reply_to(message, "This command works in group chats only.")
        return
    if not is_group_admin(message):
        bot.reply_to(message, "Only group admins can use this command.")
        return

    args = message.text.split(maxsplit=1)
    custom_reason = args[1] if len(args) > 1 else "Attention everyone! 🍷"
    try:
        bot.reply_to(
            message,
            f"📢 *TAG ALL ROLL CALL* 📢\n\n{custom_reason}\n\n_(Everyone assemble!)_",
            parse_mode="Markdown")
    except Exception as e:
        print(f"tagall error: {e}")
        bot.reply_to(message, "⚠️ I could not do that here. Make sure I am an admin.")


# ---------------- BROADCAST (owner only) ----------------
@bot.message_handler(commands=["broadcast", "update"])
def broadcast_command(message):
    if not is_owner(message.from_user.id):
        bot.reply_to(message, "Only the owner can use this command.")
        return

    source = message.reply_to_message
    parts = message.text.split(maxsplit=1)
    text = parts[1] if len(parts) > 1 else None

    if not source and not text:
        bot.reply_to(
            message,
            "Usage:\n/broadcast your message\n"
            "or reply to a message with /broadcast")
        return

    targets = set(known_chats)
    if bible and hasattr(bible, "load_users"):
        try:
            targets |= {int(u) for u in bible.load_users()}
        except Exception:
            pass
    targets = list(targets)

    status = bot.reply_to(message, f"Sending to {len(targets)} chats...")

    def run_broadcast():
        sent, failed = 0, 0
        for cid in targets:
            try:
                if source:
                    bot.copy_message(cid, source.chat.id, source.message_id)
                else:
                    bot.send_message(cid, text)
                sent += 1
            except Exception as e:
                failed += 1
                err = str(e).lower()
                if any(k in err for k in (
                        "blocked", "chat not found", "kicked", "deactivated")):
                    known_chats.discard(cid)
            time.sleep(0.05)

        save_chats()
        try:
            bot.edit_message_text(
                f"✅ Broadcast finished\nSent: {sent}\nFailed: {failed}",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass

    threading.Thread(target=run_broadcast, daemon=True).start()


@bot.message_handler(commands=["verse"])
def verse_command(message):
    if not is_owner(message.from_user.id):
        bot.reply_to(message, "Only the owner can use this command.")
        return
    if not bible:
        bot.reply_to(message, "The bible module could not be loaded.")
        return

    bot.reply_to(message, "Sending a random verse to everyone...")
    threading.Thread(
        target=bible.broadcast_verse,
        args=(bot, "📖 <b>Verse of the Moment</b>"),
        daemon=True,
    ).start()


@bot.message_handler(commands=["stats"])
def stats_command(message):
    if is_owner(message.from_user.id):
        bot.reply_to(
            message,
            f"Chats saved: {len(known_chats)}\nGroups: {len(groups_db)}\n"
            f"People remembered: {len(memory_db)}\n{llm.status()}\n{media.status()}\n"
            f"{imagegen.status() if imagegen else 'Images: not loaded'}\n"
            f"Music: {'SoundCloud ready' if (music and music.available()) else 'not loaded'}")


# ---------------- GROUP MONITORING (owner only) ----------------
@bot.my_chat_member_handler()
def on_bot_status_change(update):
    chat = update.chat
    if chat.type not in ("group", "supergroup") or not OWNER_ID:
        return
    new = update.new_chat_member.status
    adder = update.from_user
    adder_name = (f"{adder.first_name} (@{adder.username})"
                  if adder.username else adder.first_name)
    if new in ("member", "administrator"):
        groups_db[str(chat.id)] = {"title": chat.title or "Unnamed"}
        save_groups()
        note = (f"✅ Jay was added to: {chat.title}\nID: {chat.id}\n"
                f"By: {adder_name}")
    elif new in ("left", "kicked"):
        groups_db.pop(str(chat.id), None)
        save_groups()
        note = (f"❌ Jay was removed from: {chat.title}\nID: {chat.id}\n"
                f"By: {adder_name}")
    else:
        return
    try:
        bot.send_message(OWNER_ID, note)
    except Exception:
        pass


@bot.message_handler(commands=["groups"])
def groups_command(message):
    if message.chat.type != "private" or not is_owner(message.from_user.id):
        return
    if not groups_db:
        bot.reply_to(message, "I have not seen any groups yet.")
        return

    me = get_bot_info().id
    lines, dead = [], []
    for i, (gid, info) in enumerate(list(groups_db.items()), 1):
        try:
            count = bot.get_chat_member_count(int(gid))
            status = bot.get_chat_member(int(gid), me).status
            role = "admin" if status == "administrator" else "member"
            username = bot.get_chat(int(gid)).username
            link = f"\n    https://t.me/{username}" if username else ""
            lines.append(
                f"{i}. {html.escape(info['title'])}\n"
                f"    ID: {gid} | {count} members | Jay is {role}{link}")
        except Exception:
            dead.append(gid)

    for gid in dead:
        groups_db.pop(gid, None)
    if dead:
        save_groups()

    text = f"📋 <b>Groups ({len(lines)})</b>\n\n" + "\n\n".join(lines)
    for start in range(0, len(text), 3800):
        bot.send_message(
            message.chat.id, text[start:start + 3800], parse_mode="HTML")


@bot.message_handler(commands=["leavegroup"])
def leave_group_command(message):
    if message.chat.type != "private" or not is_owner(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Usage: /leavegroup group_id")
        return
    try:
        bot.leave_chat(int(parts[1]))
        groups_db.pop(parts[1], None)
        save_groups()
        bot.reply_to(message, "Left the group.")
    except Exception as e:
        print(f"leavegroup error: {e}")
        bot.reply_to(message, "Could not leave that group.")


# ---------------- TIKTOK ----------------
TIKTOK_REGEX = re.compile(r"https?://(?:[a-z]+\.)?tiktok\.com/\S+", re.IGNORECASE)


def download_tiktok(url, prefix):
    opts = {
        "outtmpl": f"{prefix}.%(ext)s",
        "format": "mp4/best",
        "quiet": True,
        "noplaylist": True,
        "max_filesize": 49 * 1024 * 1024,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info), (info.get("title") or "")


def send_tiktok(message, url):
    if yt_dlp is None:
        bot.reply_to(message, "TikTok downloads are not installed on this server.")
        return
    status = bot.reply_to(message, "⏬ Downloading your TikTok...")
    prefix = f"tt_{message.message_id}"
    try:
        path, title = download_tiktok(url, prefix)
        with open(path, "rb") as video:
            bot.send_video(
                message.chat.id, video, caption=title[:200],
                reply_to_message_id=message.message_id,
                supports_streaming=True)
        bot.delete_message(status.chat.id, status.message_id)
    except Exception as e:
        print(f"TikTok error: {e}")
        try:
            bot.edit_message_text(
                "⚠️ Sorry, I could not download that video. The link may be "
                "private, removed, or larger than 50 MB.",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    finally:
        for f in glob.glob(f"{prefix}.*"):
            try:
                os.remove(f)
            except Exception:
                pass


@bot.message_handler(commands=["tt", "tiktok"])
def tiktok_command(message):
    track_chat(message)
    text = message.text
    if message.reply_to_message:
        text += " " + (message.reply_to_message.text
                       or message.reply_to_message.caption or "")
    match = TIKTOK_REGEX.search(text)
    if not match:
        bot.reply_to(message, "Usage: /tt tiktok-link, or reply to a link with /tt")
        return
    send_tiktok(message, match.group(0))


@bot.message_handler(
    func=lambda m: (m.chat.type == "private" and m.text
                    and not m.text.startswith("/")
                    and TIKTOK_REGEX.search(m.text)),
    content_types=["text"])
def tiktok_auto(message):
    track_chat(message)
    if not check_channel_membership(message):
        return
    send_tiktok(message, TIKTOK_REGEX.search(message.text).group(0))


# ---------------- MUSIC ----------------
MUSIC_MAX_SECONDS = 15 * 60
music_slots = threading.Semaphore(2)   # at most 2 downloads at once


_alerts = {}


def alert_owner_once(text, key="media", every=3600):
    """Tell the owner about a server problem, at most once an hour."""
    now = time.time()
    if not OWNER_ID or now - _alerts.get(key, 0) < every:
        return
    _alerts[key] = now
    try:
        bot.send_message(OWNER_ID, text)
    except Exception:
        pass


YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)", re.IGNORECASE)
MusicError = getattr(music, "MusicError", None) or type("MusicError", (Exception,), {})


def send_audio_file(message, path, title, performer, duration):
    with open(path, "rb") as f:
        try:
            bot.send_audio(
                message.chat.id, f, title=(title or "")[:64],
                performer=(performer or "")[:64], duration=int(duration or 0),
                reply_to_message_id=message.message_id, timeout=300)
        except Exception:
            if path.lower().endswith((".mp3", ".m4a")):
                raise
            f.seek(0)                   # a format Telegram's player does not take
            bot.send_document(
                message.chat.id, f, caption=(title or "")[:200],
                reply_to_message_id=message.message_id, timeout=300)


def deliver_audio(message, query, prefix):
    """SoundCloud first (full songs, long mixes, split into parts). If that finds
    nothing, or the person sent a YouTube link, use the YouTube downloader."""
    use_sc = bool(music and music.available() and not YOUTUBE_RE.search(query))
    sc_error = None
    if use_sc:
        try:
            info = music.find_track(query)
            path = music.download(info, prefix)
            parts = music.make_parts(path, prefix, info.get("duration"))
            title = info.get("track") or info.get("title") or ""
            performer = info.get("artist") or info.get("uploader") or ""
            for i, (part, seconds) in enumerate(parts, 1):
                label = title if len(parts) == 1 else f"{title} (part {i}/{len(parts)})"
                send_audio_file(message, part, label, performer, seconds)
            return
        except MusicError as e:
            if e.kind not in ("missing", "previews", "generic", "region"):
                raise
            sc_error = e
            print(f"SoundCloud failed ({e.kind}): {e.detail or e}")
            if e.kind == "generic":
                alert_owner_once(f"⚙️ Music problem: {e.detail[:300]}",
                                 key="music-generic", every=1800)
    try:
        path, info = media.download_audio(query, prefix)
    except Exception:
        if sc_error:
            raise sc_error          # tell the person the more useful SoundCloud message
        raise
    send_audio_file(message, path,
                    info.get("track") or info.get("title") or "",
                    info.get("artist") or info.get("uploader") or "",
                    info.get("duration"))


def send_media(message, query, kind):
    """kind is 'audio' (/play) or 'video' (/yt)."""
    if not media.available():
        bot.reply_to(message, "Downloads are not installed on this server.")
        return
    if not music_slots.acquire(blocking=False):
        bot.reply_to(message, "I am busy with other downloads right now. "
                              "Try again in a minute.")
        return

    status = bot.reply_to(
        message, "🎧 Looking for your song..." if kind == "audio"
        else "🎬 Getting your video...")
    prefix = f"{kind}_{message.chat.id}_{message.message_id}".replace("-", "n")
    try:
        if kind == "audio":
            deliver_audio(message, query, prefix)
        else:
            path, info = media.download_video(query, prefix)
            with open(path, "rb") as video:
                if path.lower().endswith(".mp4"):
                    bot.send_video(
                        message.chat.id, video,
                        caption=(info.get("title") or "")[:200],
                        duration=int(info.get("duration") or 0),
                        supports_streaming=True,
                        reply_to_message_id=message.message_id)
                else:
                    bot.send_document(
                        message.chat.id, video,
                        caption=(info.get("title") or "")[:200],
                        reply_to_message_id=message.message_id)
        try:
            bot.delete_message(status.chat.id, status.message_id)
        except Exception:
            pass
    except MusicError as e:
        print(f"Music error ({getattr(e, 'kind', '?')}): {getattr(e, 'detail', '') or e}")
        try:
            bot.edit_message_text(
                f"⚠️ {getattr(e, 'user_message', str(e))}",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    except media.MediaError as e:
        print(f"Media error ({e.kind}): {e.detail or e}")
        hints = {
            "blocked": "YouTube is blocking the server. Add a fresh cookies.txt next to bot.py.",
            "formats": "YouTube returned no playable formats. The server probably has no "
                       "JavaScript runtime (deno) or an old yt-dlp. Send /ytcheck in my private chat.",
            "generic": "Unexpected download error. Send /ytcheck in my private chat.",
        }
        if e.kind in hints:
            alert_owner_once(
                f"⚙️ Download problem: {hints[e.kind]}\n\nDetails: {e.detail[:300]}",
                key=f"media-{e.kind}", every=1800)
        try:
            bot.edit_message_text(
                f"⚠️ {e.user_message}",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    except Exception as e:
        print(f"Media error: {e}")
        alert_owner_once(f"⚙️ Download crashed: {str(e)[:300]}", key="media-crash", every=1800)
        try:
            bot.edit_message_text(
                "⚠️ I could not get that one right now. Please try again.",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    finally:
        media.cleanup(prefix)
        if music:
            music.cleanup(prefix)
        music_slots.release()


@bot.message_handler(commands=["play", "song"])
def play_command(message):
    track_chat(message)
    parts = message.text.split(maxsplit=1)
    query = parts[1].strip() if len(parts) > 1 else ""
    if not query and message.reply_to_message:
        query = (message.reply_to_message.text
                 or message.reply_to_message.caption or "").strip()
    if not query:
        bot.reply_to(message, "Usage: /play song name, or /play soundcloud-link")
        return
    threading.Thread(
        target=send_media, args=(message, query[:200], "audio"), daemon=True).start()


@bot.message_handler(commands=["ytcheck"])
def ytcheck_command(message):
    """Owner only, in a private chat: shows why /play and /yt fail."""
    if message.chat.type != "private" or not is_owner(message.from_user.id):
        return
    status = bot.reply_to(message, "🔎 Checking YouTube downloads…")

    def work():
        try:
            text = media.diagnose()
        except Exception as e:
            print(f"ytcheck error: {e}")
            text = "The check itself failed. Look at the console."
        try:
            bot.edit_message_text(text, chat_id=status.chat.id,
                                  message_id=status.message_id)
        except Exception:
            bot.send_message(message.chat.id, text)

    threading.Thread(target=work, daemon=True).start()


@bot.message_handler(commands=["yt", "video"])
def yt_command(message):
    track_chat(message)
    parts = message.text.split(maxsplit=1)
    query = parts[1].strip() if len(parts) > 1 else ""
    if not query and message.reply_to_message:
        query = (message.reply_to_message.text
                 or message.reply_to_message.caption or "").strip()
    if not query:
        bot.reply_to(message, "Usage: /yt video name, or /yt youtube-link")
        return
    threading.Thread(
        target=send_media, args=(message, query[:200], "video"), daemon=True).start()


# ---------------- IMAGES ----------------
image_slots = threading.Semaphore(2)


def send_image(message, prompt):
    if not imagegen:
        bot.reply_to(message, "I can't make pictures right now.")
        return
    if not image_slots.acquire(blocking=False):
        bot.reply_to(message, "I'm busy drawing for others. Try again in a minute.")
        return
    status = bot.reply_to(message, "🎨 Drawing...")
    try:
        try:
            bot.send_chat_action(message.chat.id, "upload_photo")
        except Exception:
            pass
        data = imagegen.generate(prompt)
        bot.send_photo(message.chat.id, data, reply_to_message_id=message.message_id)
        try:
            bot.delete_message(status.chat.id, status.message_id)
        except Exception:
            pass
    except imagegen.ImageError as e:
        print(f"Image error ({e.kind}): {e.detail}")
        if e.kind in ("key", "generic"):
            alert_owner_once(f"⚙️ Image problem: {str(e.detail)[:300]}",
                             key=f"image-{e.kind}", every=1800)
        try:
            bot.edit_message_text(f"⚠️ {e.user_message}", chat_id=status.chat.id,
                                  message_id=status.message_id)
        except Exception:
            pass
    except Exception as e:
        print(f"Image crash: {e}")
        try:
            bot.edit_message_text("⚠️ I couldn't make that image right now.",
                                  chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    finally:
        image_slots.release()


@bot.message_handler(commands=["imagine", "draw", "image"])
def imagine_command(message):
    track_chat(message)
    parts = message.text.split(maxsplit=1)
    prompt = parts[1].strip() if len(parts) > 1 else ""
    if not prompt and message.reply_to_message:
        prompt = (message.reply_to_message.text
                  or message.reply_to_message.caption or "").strip()
    if not prompt:
        bot.reply_to(message, "Tell me what to draw, for example: /imagine a lion wearing a crown")
        return
    threading.Thread(target=send_image, args=(message, prompt), daemon=True).start()


_LEAD = (r"^\W*(?:@\w+\s+)?(?:(?:hey|yo|abeg)\W+)?(?:(?:jay|jossy)\W+)?"
         r"(?:(?:please|pls|abeg)\W+)?"
         r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:go\s+ahead\s+and\s+)?")

PLAY_NL = re.compile(
    _LEAD + r"play\s+(?!with\b|along\b|around\b|games?\b|a\s+game\b|football\b|"
    r"soccer\b|chess\b|ludo\b|truth\b|dare\b|dead\b|fair\b|it\s+(?:cool|safe)\b)"
    r"(?:me\s+|us\s+|for\s+me\s+)?(?:the\s+|a\s+|some\s+)?"
    r"(?:song\s+|music\s+|track\s+)?(?:called\s+|titled\s+|named\s+)?(.+)$",
    re.IGNORECASE | re.DOTALL)

IMG_DRAW_NL = re.compile(
    _LEAD + r"(?:draw|sketch|paint|illustrate)\s+(?:me\s+|us\s+|for\s+me\s+)?"
    r"(?:an?\s+|the\s+)?(.+)$", re.IGNORECASE | re.DOTALL)

IMG_MAKE_NL = re.compile(
    _LEAD + r"(?:generate|create|make|design|produce)\s+(?:me\s+|us\s+)?(?:an?\s+|the\s+)?"
    r"(image|picture|pic|photo|drawing|illustration|artwork|logo|wallpaper|poster|portrait)"
    r"\s*(of|showing|with|for|about|:)?\s*(.+)$", re.IGNORECASE | re.DOTALL)

NOT_A_PICTURE = re.compile(
    r"^(conclusions?|lines?|attention|breath|blood|cards?|straws?|lots|raffle|"
    r"winners?|names?|water|near|back|closer|up)\b", re.IGNORECASE)

VAGUE_SONG = {"music", "a song", "song", "songs", "something", "a track", "track",
              "some music", "anything"}


def natural_play_query(message, text):
    """None = not a play request. '' = they did not say which song."""
    m = PLAY_NL.match(text.strip())
    if not m:
        return None
    q = re.sub(r"\s+(?:please|pls|abeg|for\s+me|now|jare)\W*$", "", m.group(1).strip(),
               flags=re.IGNORECASE).strip(" \"'.!?")
    if len(q) > 100:
        return None
    if q.lower() in ("this", "that", "it", "this one", "that one"):
        r = message.reply_to_message
        q = ((r.text or r.caption or "").strip() if r else "")[:100]
    if not q or q.lower() in VAGUE_SONG:
        return ""
    return q


def natural_image_prompt(text):
    t = text.strip()
    m = IMG_MAKE_NL.match(t)
    if m:
        noun, prep, rest = m.group(1).lower(), m.group(2) or "", m.group(3).strip(" .!?")
        if noun in ("logo", "wallpaper", "poster", "portrait"):
            rest = f"{noun} {prep} {rest}".replace("  ", " ").strip()   # keep what kind it is
        if rest and len(rest) <= 300:
            return rest
    m = IMG_DRAW_NL.match(t)
    if m:
        prompt = m.group(1).strip(" .!?")
        if prompt and not NOT_A_PICTURE.match(prompt) and len(prompt) <= 300:
            return prompt
    return None


# ---------------------------------------------------------------
# STICKERS
# ---------------------------------------------------------------
@bot.message_handler(content_types=["sticker"])
def handler_sticker(message):
    track_chat(message)

    if message.chat.type != "private" and not is_reply_to_bot(message):
        return

    chosen = None

    # Nayella: answer from the same sticker pack she sent from
    if is_spouse(message.from_user):
        set_name = message.sticker.set_name
        if set_name:
            try:
                pack = bot.get_sticker_set(set_name)
                if pack.stickers:
                    chosen = random.choice(pack.stickers).file_id
            except Exception as e:
                print(f"Sticker pack error: {e}")

    # Everyone else: Jay's own stickers
    if not chosen and sticker_list:
        chosen = random.choice(sticker_list)

    if not chosen:
        return

    try:
        bot.send_sticker(
            message.chat.id, chosen,
            reply_to_message_id=message.message_id)
    except Exception as e:
        print(f"Sticker send error: {e}")


# ---------------------------------------------------------------
# VOICE NOTES
# ---------------------------------------------------------------
async def generate_young_male_voice(text, output_filename):
    communicate = edge_tts.Communicate(text, "en-US-AndrewNeural")
    await communicate.save(output_filename)


@bot.message_handler(content_types=["voice"])
def handle_voice(message):
    track_chat(message)

    if not is_addressed(message):
        return
    if not check_channel_membership(message):
        return

    status_msg = bot.reply_to(message, "🎙 Listening...")
    ogg_filename = f"voice_{message.message_id}.ogg"
    reply_audio = f"reply_{message.message_id}.mp3"

    try:
        file_info = bot.get_file(message.voice.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        with open(ogg_filename, "wb") as f:
            f.write(downloaded_file)

        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {"Authorization": f"Bearer {GROK_API_KEY}"}
        with open(ogg_filename, "rb") as audio_file:
            files = {
                "file": (ogg_filename, audio_file, "audio/ogg"),
                "model": (None, "whisper-large-v3"),
            }
            res = requests.post(url, headers=headers, files=files, timeout=60)

        if res.status_code == 200:
            user_text = res.json().get("text", "")
            try:
                bot.edit_message_text(
                    f'🎙 *You said:* "{user_text}"\n\n🧠 *Thinking...*',
                    chat_id=message.chat.id, message_id=status_msg.message_id,
                    parse_mode="Markdown")
            except Exception:
                pass

            ai_reply = ask_jay(message, user_text)
            speech = re.sub(r"<[^>]+>", "", html.unescape(ai_reply))
            try:
                bot.edit_message_text(
                    ai_reply, chat_id=message.chat.id,
                    message_id=status_msg.message_id, parse_mode="HTML")
            except Exception:
                try:
                    bot.edit_message_text(
                        speech, chat_id=message.chat.id,
                        message_id=status_msg.message_id)
                except Exception:
                    pass

            if len(speech) < 300:
                asyncio.run(generate_young_male_voice(speech, reply_audio))
                with open(reply_audio, "rb") as voice_out:
                    bot.send_voice(message.chat.id, voice_out)
        else:
            bot.edit_message_text(
                "⚠️ Sorry, I could not understand that audio clearly.",
                chat_id=message.chat.id, message_id=status_msg.message_id)

    except Exception as e:
        print(f"Voice note error: {e}")
        try:
            bot.edit_message_text(
                "⚠️ Sorry, I could not process that voice note.",
                chat_id=message.chat.id, message_id=status_msg.message_id)
        except Exception:
            pass
    finally:
        for f in (ogg_filename, reply_audio):
            if os.path.exists(f):
                os.remove(f)


# ---------------------------------------------------------------
# PHOTO / VISION
# ---------------------------------------------------------------
@bot.message_handler(content_types=["photo"])
def handle_photo_vision(message):
    track_chat(message)

    if not is_addressed(message):
        return
    if not check_channel_membership(message):
        return

    status_msg = bot.reply_to(message, "👀 Let me check this image...")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        base64_image = base64.b64encode(downloaded_file).decode("utf-8")
        caption = message.caption or "What is going on in this picture? Keep it short."

        ai_reply = llm.vision(caption, base64_image)
        if ai_reply:
            bot.edit_message_text(
                ai_reply, chat_id=message.chat.id,
                message_id=status_msg.message_id)
        else:
            bot.edit_message_text(
                "⚠️ Sorry, I could not read that image right now. "
                "Try again in a minute.",
                chat_id=message.chat.id, message_id=status_msg.message_id)

    except Exception as e:
        print(f"Image error: {e}")
        try:
            bot.edit_message_text(
                "⚠️ Sorry, I could not process that image.",
                chat_id=message.chat.id, message_id=status_msg.message_id)
        except Exception:
            pass


# ---------------------------------------------------------------
# MAIN TEXT HANDLER (must stay below every command handler)
# ---------------------------------------------------------------
@bot.message_handler(func=lambda m: True, content_types=["text"])
def handle_all_text(message):
    track_chat(message)

    if message.text.startswith("/"):
        return

    if not is_addressed(message):
        return

    if not check_channel_membership(message):
        return

    text = message.text

    user = message.from_user
    boss = is_boss(user)
    asking = bool(ASK_PATTERN.search(text))
    wife_ctx = (bool(WIFE_WORDS.search(text)) or boss
                or recently_mentioned_wife(user.id))

    # Mrs Jossy (Joseph's wife) and Joseph (from her)
    if BOSS_WIFE_TAG_PATTERN.search(text) or (boss and BOSS_MY_WIFE_TAG.search(text)):
        safe_reply(message, random.choice(BOSS_WIFE_REPLIES).format(
            tag=get_boss_wife_tag(ping=boss)))
        return
    if is_boss_wife(user) and HUSBAND_TAG.search(text):
        safe_reply(message, get_tag())
        return

    # Nayella: tag her, or give her handle
    if WIFE_TAG_PATTERN.search(text) or (
            HER_TAG_PATTERN.search(text) and wife_ctx):
        safe_reply(message, random.choice(WIFE_REPLIES).format(
            tag=get_wife_tag(ping=boss)))
        return
    if asking and wife_ctx and WIFE_HANDLE_PATTERN.search(text):
        if boss:
            safe_reply(message, f"Her handle is @{SPOUSE_USERNAME} 💕"
                       if SPOUSE_USERNAME else get_wife_tag(ping=True))
        else:
            safe_reply(message, f"That's my wife: {get_wife_tag()}")
        return

    # Joseph: "tag me" (owner), "tag him", "who made you", his handle
    if boss and TAG_ME_PATTERN.search(text):
        safe_reply(message, get_tag())
        return
    if (CREATOR_PATTERN.search(text) or ABOUT_BOSS_PATTERN.search(text)
            or TAG_PATTERN.search(text)
            or (asking and HANDLE_BOSS_PATTERN.search(text))):
        safe_reply(message, random.choice(CREATOR_REPLIES).format(tag=get_tag()))
        return

    # Play a song or draw a picture without a command
    play_q = natural_play_query(message, text)
    if play_q is not None:
        if not play_q:
            bot.reply_to(message, "Which song?")
            return
        threading.Thread(target=send_media, args=(message, play_q[:200], "audio"),
                         daemon=True).start()
        return
    if imagegen:
        img_prompt = natural_image_prompt(text)
        if img_prompt:
            threading.Thread(target=send_image, args=(message, img_prompt),
                             daemon=True).start()
            return

    # Time and date questions (in the person's own timezone, or a city they name)
    if timeutil:
        time_answer = timeutil.answer_time_question(text, user_tz(user.id))
        if time_answer:
            remember_exchange(user.id, text, time_answer)
            safe_reply(message, time_answer)
            return

    # Bible references: show the real verse in a quote block
    if bible and hasattr(bible, "find_reference"):
        ref = bible.find_reference(text)
        found = bible.lookup_verse(ref) if ref else None
        if found:
            ref_name, verse_text = found
            verse_html = bible.format_verse_html(ref_name, verse_text)
            wants_more = re.search(
                r"\b(think|mean|explain|about|why|how|thought|feel|opinion|"
                r"understand|teach|lesson|say|says|interpret)\b", text, re.I)
            if not wants_more:
                remember_exchange(user.id, text, f"{ref_name}: {verse_text}")
                safe_reply(message, verse_html)
                return
            ai = ask_jay(
                message, f"{text}\n\n[The verse text, {ref_name}: {verse_text}]")
            safe_reply(message, verse_html + "\n\n" + ai)
            return

    try:
        bot.send_chat_action(message.chat.id, "typing")
    except Exception:
        pass

    ai_reply = ask_jay(message, text)
    safe_reply(message, ai_reply, parse_mode="HTML")


# ---------------------------------------------------------------
# START
# ---------------------------------------------------------------
if __name__ == "__main__":
    try:
        bot.remove_webhook()
    except Exception as e:
        print(f"remove_webhook: {e}")

    if bible:
        try:
            bible.start_scheduler_thread(bot)
        except Exception as e:
            print(f"Could not start the Bible scheduler: {e}")

    print("Jay is live...")
    bot.infinity_polling(
        skip_pending=True, timeout=30, long_polling_timeout=30,
        allowed_updates=["message", "callback_query", "poll_answer", "my_chat_member"])
