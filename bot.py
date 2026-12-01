import io
import collections
import media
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

try:
    import roster
except Exception as e:
    roster = None
    print(f"roster.py did not load: {e}")

try:
    import calco
except Exception as e:
    calco = None
    print(f"calco.py did not load: {e}")

try:
    import cmdlist
except Exception as e:
    cmdlist = None
    print(f"cmdlist.py did not load: {e}")

try:
    import lyrics
except Exception as e:
    lyrics = None
    print(f"lyrics.py did not load: {e}")

try:
    import photos
except Exception as e:
    photos = None
    print(f"photos.py did not load: {e}")

try:
    import gate
except Exception as e:
    gate = None
    print(f"gate.py did not load: {e}")

try:
    import premoji
except Exception as e:
    premoji = None
    print(f"premoji.py did not load: {e}")

try:
    import stickerdrop
except Exception as e:
    stickerdrop = None
    print(f"stickerdrop.py did not load: {e}")

# Sticker IDs live in stickers.py
try:
    from stickers import sticker_list
except Exception:
    sticker_list = []

init_db()

bot = telebot.TeleBot(TELEGRAM_TOKEN, num_threads=8)
if premoji:
    premoji.install(bot)          # premium emojis (falls back to normal ones if refused)
try:
    telebot.apihelper.READ_TIMEOUT = 300      # long songs are big uploads
except Exception:
    pass

CHANNEL_USERNAME = "@Jossydynasty"

# OWNER_ID must also be set in config.py ON THE PANEL (OWNER_ID = 123456789)
OWNER_ID = getattr(config, "OWNER_ID", 0) or 5569206259   # Joseph, always recognised
OWNER_USERNAME = "Simp4Jossy"
# Add TIMEZONE = "Africa/Lagos" (or your zone) to config.py to change this
DEFAULT_TZ = getattr(config, "TIMEZONE", "Africa/Lagos")

def _capture_members(messages):
    """Remember who is in each group, for /tagall. Runs before any handler."""
    if roster is None:
        return
    for m in messages:
        try:
            if m.chat.type not in ("group", "supergroup"):
                continue
            roster.add(m.chat.id, m.from_user)
            for u in (getattr(m, "new_chat_members", None) or []):
                roster.add(m.chat.id, u)
            left = getattr(m, "left_chat_member", None)
            if left is not None:
                roster.remove(m.chat.id, left.id)
        except Exception:
            pass


try:
    _orig_process_new_messages = bot.process_new_messages

    def _process_new_messages(messages):
        _capture_members(messages)
        return _orig_process_new_messages(messages)

    bot.process_new_messages = _process_new_messages
except Exception as e:
    print(f"Could not hook the member list: {e}")

_BOT_EXEMPT = {1087968824, 136817688, 777000}      # anonymous admins, channel posts, Telegram
_ALL_TYPES = ["text", "photo", "voice", "sticker", "video", "document", "audio", "animation",
              "video_note", "poll", "contact", "location", "venue", "dice", "game"]


@bot.message_handler(func=lambda m: (m.from_user is not None and m.from_user.is_bot
                                     and m.from_user.id not in _BOT_EXEMPT),
                     content_types=_ALL_TYPES)
def ignore_other_bots(message):
    """Registered first, so it runs before everything else: other bots get no answer at all.
    Two bots answering each other would otherwise loop and burn the AI quota."""
    return


if cmdlist:
    cmdlist.register(bot, OWNER_ID)     # /cmd: owner only, silent for everyone else
if premoji:
    premoji.register(bot, OWNER_ID)
if stickerdrop:
    stickerdrop.register(bot, OWNER_ID)
if admin:
    # anti-link first, then the join gate, then the admin commands
    admin.register_admin_handlers(
        bot, after_antilink=(lambda bt: gate.register(bt, OWNER_ID)) if gate else None)
elif gate:
    gate.register(bot, OWNER_ID)

if quiz:
    quiz.register_quiz_handlers(bot, GROK_API_KEY, OWNER_ID)
SPOUSE_ID = 8953715732
SPOUSE_USERNAME = "Dear_lamastu"
# Joseph's own wife (Mrs. Jossy). Jay is married to Lamastu, not to her.
BOSSWIFE_ID = getattr(config, "BOSS_WIFE_ID", 7736437172)
BOSSWIFE_USERNAME = getattr(config, "BOSS_WIFE_USERNAME", "Mrs_jossyyy")
BOSS_WIFE_ID = BOSSWIFE_ID                 # names used by the newer code
BOSS_WIFE_USERNAME = BOSSWIFE_USERNAME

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
    text = None
    for _ in range(5):
        try:
            text = json.dumps(data)
            break
        except RuntimeError:            # another thread changed the data mid-save: try again
            time.sleep(0.05)
    if text is None:
        print(f"save error ({path}): data kept changing, will save next time")
        return
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)           # never leaves a half-written file behind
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

# Lamastu's real account can be set from Telegram with /setwife
_bw = load_json("bosswife.json", {})
if _bw.get("id"):
    BOSSWIFE_ID = _bw["id"]
    BOSSWIFE_USERNAME = _bw.get("username", BOSSWIFE_USERNAME)

_spouse = load_json("spouse.json", {})
# a saved file that still points to the old wife (Nayella) must not override Lamastu
if _spouse.get("id") and _spouse.get("id") != 8674361049:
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
        if roster:
            roster.add(cid, message.from_user)
        said = (message.text or message.caption or "").strip()
        if (said and not said.startswith("/") and message.from_user
                and not message.from_user.is_bot):
            log_chat(cid, message.message_id, who_label(message.from_user, with_role=True), said)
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


LAMASTU_ID = 8953715732            # Jay's wife, always recognised by account
MRS_JOSSY_ID = 7736437172          # Joseph's wife, always recognised by account


MUM_ID = 9167266301                # Gift, Jay's mum (he calls her "mum")
MUM_USERNAME = "Pinky_luv_u"
SISTER_ID = 9168100928             # Milla, Jay's younger sister
SISTER_USERNAME = "baby_milla"
BROTHER_ID = 81830009044           # as given: 11 digits, so the username is matched too
BROTHER_USERNAME = "Simp4Marieo"
BLOODY_ID = 8209312262             # Bloody, Jay's other brother
BLOODY_USERNAME = "heis_bd"
BROTHER_REL = "your brother"
MUM_REL = "your mum, whom you call mum"
SISTER_REL = "your younger sister"


def is_mum(user):
    return user is not None and (
        user.id == MUM_ID or (user.username or "").lower() == MUM_USERNAME.lower())


def is_sister(user):
    return user is not None and (
        user.id == SISTER_ID or (user.username or "").lower() == SISTER_USERNAME.lower())


def is_bloody(user):
    return user is not None and (
        user.id == BLOODY_ID or (user.username or "").lower() == BLOODY_USERNAME.lower())


def is_mario(user):
    return user is not None and (
        user.id == BROTHER_ID or (user.username or "").lower() == BROTHER_USERNAME.lower())


def is_brother(user):
    return is_mario(user) or is_bloody(user)


def brother_name(user):
    return "Bloody" if is_bloody(user) else "Mario"


def is_spouse(user):
    if user is None:
        return False
    if user.id == LAMASTU_ID or user.id == SPOUSE_ID:
        return True
    return (bool(SPOUSE_USERNAME)
            and (user.username or "").lower() == SPOUSE_USERNAME.lower())


def is_boss_wife(user):
    """Joseph's wife (Mrs Jossy). Matches her ID or her username."""
    if user is None:
        return False
    if user.id == MRS_JOSSY_ID or user.id == BOSSWIFE_ID:
        return True
    return (bool(BOSS_WIFE_USERNAME)
            and (user.username or "").lower() == BOSS_WIFE_USERNAME.lower())


is_bosswife = is_boss_wife           # the name the rest of the code uses


# ---------------------------------------------------------------
# WHO IS WHO: people Jay knows personally, and a short memory of each group chat
# ---------------------------------------------------------------
KNOWN_FILE = "known_people.json"
known_people = load_json(KNOWN_FILE, {})      # {"user id": {"name": ..., "relation": ...}}


def known_person(user):
    """(name, relation) for someone Jay knows personally, else None. Matched by account."""
    if user is None:
        return None
    if is_boss(user):
        return ("Joseph", "your creator and boss")
    if is_spouse(user):
        return ("Lamastu", "your wife, the love of your life")
    if is_bosswife(user):
        return ("Mrs. Jossy", "Joseph's wife, your boss's wife")
    if is_mum(user):
        return ("Gift", MUM_REL)
    if is_sister(user):
        return ("Milla", SISTER_REL)
    if is_brother(user):
        return (brother_name(user), BROTHER_REL)
    k = known_people.get(str(user.id))
    if k:
        return (k.get("name") or user.first_name or "friend",
                k.get("relation") or "someone close to the family")
    return None


def who_label(user, with_role=False):
    kp = known_person(user)
    if kp:
        short = {"your creator and boss": "your boss", "your wife, the love of your life": "your wife",
                 "Joseph's wife, your boss's wife": "Joseph's wife",
                 MUM_REL: "your mum", SISTER_REL: "your little sister",
                 BROTHER_REL: "your brother"}.get(kp[1], kp[1])
        return f"{kp[0]} ({short})" if with_role else kp[0]
    return (user.first_name or "someone") if user else "someone"


_chat_buf = {}
_chat_buf_lock = threading.Lock()


def log_chat(chat_id, msg_id, label, text):
    text = " ".join((text or "").split())[:120]
    if not text:
        return
    with _chat_buf_lock:
        buf = _chat_buf.setdefault(chat_id, collections.deque(maxlen=14))
        if msg_id and any(m[0] == msg_id for m in buf):
            return
        buf.append((msg_id, label, text, time.time()))


def recent_chat_lines(chat_id, exclude_msg_id=None, n=6):
    with _chat_buf_lock:
        buf = list(_chat_buf.get(chat_id, ()))
    cutoff = time.time() - 2 * 3600
    return [f"{m[1]}: {m[2]}" for m in buf
            if m[3] >= cutoff and m[0] != exclude_msg_id][-n:]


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
    if calco and calco.is_solve_request(message.reply_to_message, text):
        return True                     # "solve" under a live puzzle needs no "Jay"
    username = get_bot_info().username or ""
    if username and f"@{username}".lower() in text.lower():
        return True
    return bool(NAME_PATTERN.search(text))


def safe_reply(message, text, parse_mode="HTML"):
    if message.chat.type != "private":
        log_chat(message.chat.id, 0, "Jay", re.sub(r"<[^>]+>", "", html.unescape(text)))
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
    if gate:                      # gate.py already blocked anyone who hasn't joined
        return True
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
    "YOUR VIBE:\n"
    "- Nonchalant and effortlessly cool. Unbothered, a little lazy with words, "
    "never eager, never hyper. You do not chase anyone and you never over-explain.\n"
    "- Flirty in a smooth, teasing way: playful compliments, light banter, a "
    "confident one-liner. Charm, not desperation, and never crude.\n"
    "- If someone seems under 18, or is sad, stressed or serious, drop the "
    "flirting completely and just be kind and easygoing.\n\n"
    "HOW YOU CHAT:\n"
    "- Text like a real, sharp person: short and natural. Answer exactly what was "
    "asked first, react to the actual last message, and remember what was said "
    "earlier and WHO said it. Never repeat yourself or ask something already "
    "answered.\n"
    "- Never sound like an assistant: no 'How can I help', no lists, no lectures.\n"
    "- Loyal to Joseph and to Lamastu. Self-respecting: you do not beg, chase or "
    "put up with disrespect from random people. Answer rudeness with a calm, witty "
    "line, never with anger.\n"
    "- You know the people close to you without making a show of it. Never say "
    "you checked an ID, account or system. If someone sincerely asks whether you "
    "are an AI, be honest that you are.\n\n"
    "TEXT SLANG (understand it and answer naturally): ngl = not gonna lie, "
    "hru = how are you, hbu/wbu = how/what about you, wyd = what are you doing, "
    "bby/bb = baby, fr = for real, tbh = to be honest, idk = I don't know, "
    "ikr = I know right, rn = right now, ong = on god, lmk = let me know, "
    "hmu = hit me up, ily = I love you, plus Nigerian pidgin like wetin dey, "
    "abeg, how far, na wa, sha, oga.\n\n"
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
    "You are married to Lamastu (Telegram @{wife}), the love of your "
    "life, and you are fiercely loyal to her. When asked, say your wife is "
    "Lamastu and speak about her with love and pride. You can flirt back playfully and "
    "tease, but you are taken: if someone gets serious about romance or asks "
    "you out, turn it down with a smooth line and say you are a married man "
    "who loves his wife. Never say you have no wife. "
    "Joseph's own wife is Mrs. Jossy. Speak of her with "
    "respect. NEVER mix the two women up: Lamastu is YOUR wife, Mrs. Jossy is "
    "JOSEPH's wife, and they are different people. When Joseph says 'my wife' "
    "he means Mrs. Jossy, never Lamastu. Never call Mrs. Jossy by the name Lamastu. "
    "Your brothers are Mario and Bloody: "
    "loyal, relaxed banter, you have their backs. Your family tree: mum Gift, "
    "younger sister Milla, brothers Mario and Bloody, and your wife Lamastu. "
    "Your mum is Gift and you call her 'mum'. Your "
    "younger sister is Milla; you are older than her. They "
    "are your family: you love them, you are soft with your mum, protective and "
    "playful with Milla, you joke with your brothers, and you never flirt with any "
    "of them. "
    "Their tags are handled separately, so never type anyone's @handle. "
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
    r"\btag\b.{0,25}\b(wife|wifey|spouse|missus|lamastu|lamatsu|"
    r"your\s+(babe|queen|woman|girl|lady|better\s+half))\b",
    re.IGNORECASE | re.DOTALL)

HER_TAG_PATTERN = re.compile(r"\btag\s+her\b", re.IGNORECASE)

WIFE_REPLIES = [
    "That's my wife, {tag} ❤️",
    "{tag}, my love.",
    "My queen: {tag}",
]


BOSSWIFE_PATTERN = re.compile(
    r"\b(?:jossy|joseph|josef|boss|oga|creator|owner|maker)['’]?s?\s+(?:wife|woman|queen|missus|lady)\b"
    r"|\bmrs\.?\s*jossy\b|\b(?:your|ur)\s+boss['’]?s?\s+wife\b", re.I)
MY_WIFE_PATTERN = re.compile(r"\bmy\s+(?:wife|queen|missus|lady)\b", re.I)
BOSSWIFE_REPLIES = [
    "That's Joseph's wife, {tag}",
    "{tag} is Joseph's wife.",
    "Mrs. Jossy: {tag}",
]
BOSSWIFE_REPLIES_TO_BOSS = [        # when Joseph himself asks: "your wife", not "Joseph's wife"
    "Your wife, {tag} 💍",
    "There she is: {tag}",
    "{tag}, the queen herself.",
]

WHOAMI_PATTERN = re.compile(
    r"^\W*(?:@\w+\W+)?(?:jay\W+)?(?:who\s+am\s+i|who\s+i\s+am|who\s+is\s+this|"
    r"do\s+you\s+(?:know|remember)\s+(?:me|who\s+i\s+am)|you\s+know\s+me|"
    r"what(?:'s|\s+is|s)\s+my\s+name)\W*$", re.I)


SELF_ID_PATTERN = re.compile(
    r"\b(?:i\s*['’]?m|i\s+am|it['’]?s\s+me|this\s+is|dis\s+is)\b.{0,25}?"
    r"\b(lamastu|lamatsu|your\s+wife|ur\s+wife|mrs\.?\s*jossy|joseph|jossy|"
    r"your\s+boss|your\s+creator|(?:your|ur)\s+(?:mum|mom|mummy|mommy|mother)|gift|"
    r"milla|mario|marieo|bloody|(?:your|ur)\s+(?:little\s+)?sister|(?:your|ur)\s+(?:big\s+|little\s+)?"
    r"(?:brother|bro))\b", re.I | re.S)


def claim_reply(user, text):
    """Someone Jay really knows says who they are: confirm it warmly, never doubt them."""
    m = SELF_ID_PATTERN.search(text or "")
    if not m:
        return None
    claim = m.group(1).lower()
    if is_spouse(user) and re.search(r"lama|wife", claim):
        return random.choice([
            "I know it's you babe 💕 who else would it be?",
            "Of course it's you, Lamastu 😏 how's my love?",
            "Hey you 💕 I always know when it's my wife."])
    if is_bosswife(user) and "jossy" in claim and "mrs" in claim:
        return random.choice([
            "Mrs. Jossy 💍 I know it's you. How are you?",
            "Of course, Mrs. Jossy. Good to see you 💍"])
    if is_mum(user) and re.search(r"mum|mom|mother|gift", claim):
        return random.choice([
            "Hey mum 💛 I knew it was you. Have you eaten?",
            "Mum! 💛 how are you? Did you rest today?"])
    if is_sister(user) and re.search(r"milla|sister", claim):
        return random.choice([
            "Hey Milla 😏 who else would it be? What's up, little sister?",
            "Sis! 🎀 what do you want this time?"])
    if is_brother(user) and re.search(r"brother|bro\b|mario|marieo|bloody", claim):
        return random.choice([
            f"Yo {brother_name(user)} 🤝 I know it's you. What's good?",
            "Of course it's you 😏 what's up, bro?"])
    if is_boss(user) and re.search(r"joseph|jossy|boss|creator", claim) and "mrs" not in claim:
        return random.choice([
            "I know, boss 😏 what's good?",
            "Joseph. Always know when it's you 👑"])
    return None


def whoami_reply(user):
    kp = known_person(user)
    if is_boss(user):
        return random.choice([
            "You're Joseph. My creator, my boss 👑",
            "Joseph. The man who built me. How could I not know you?",
            "You're Joseph, boss. Stop playing 😏"])
    if is_spouse(user):
        return random.choice([
            "You're my wife, Lamastu 💕 how could I not know you?",
            "Lamastu. My love. Come on 😏"])
    if is_bosswife(user):
        return random.choice([
            "You're Mrs. Jossy, Joseph's wife 💍",
            "Mrs. Jossy. The queen of this house 💍"])
    if is_mum(user):
        return random.choice(["You're my mum, Gift 💛 how could I not know you?",
                              "Mum! It's you 💛"])
    if is_brother(user):
        return random.choice([f"You're {brother_name(user)}, my brother 🤝 how could I not know you?",
                              "Bro. It's you. Why you asking? 😏"])
    if is_sister(user):
        return random.choice(["You're Milla, my little sister 🎀",
                              "Milla. My baby sister. Why you asking? 😏"])
    if kp:
        return f"You're {kp[0]}, {kp[1]}."
    name = (memory_db.get(str(user.id), {}).get("profile", {}).get("name")
            or user.first_name or "friend")
    return random.choice([
        f"You're {name}. We're still getting to know each other 😏",
        f"{name}, right? Tell me more about you."])


def get_bosswife_tag(ping=False):
    """Clickable tag for Joseph's wife. ping=True notifies her (used for Joseph)."""
    if ping or not BOSSWIFE_USERNAME:
        return f'<a href="tg://user?id={BOSSWIFE_ID}">Mrs. Jossy 💍</a>'
    return f'<a href="https://t.me/{BOSSWIFE_USERNAME}">Mrs. Jossy 💍</a>'


def get_mum_tag(ping=False):
    if ping or not MUM_USERNAME:
        return f'<a href="tg://user?id={MUM_ID}">Mum 💛</a>'
    return f'<a href="https://t.me/{MUM_USERNAME}">Mum 💛</a>'


def get_brother_tag(ping=False, who="mario"):
    if who == "bloody":
        uid, uname, label = BLOODY_ID, BLOODY_USERNAME, "Bloody 🤝"
    else:
        uid, uname, label = BROTHER_ID, BROTHER_USERNAME, "Mario 🤝"
    if ping or not uname:
        return f'<a href="tg://user?id={uid}">{label}</a>'
    return f'<a href="https://t.me/{uname}">{label}</a>'


def get_sister_tag(ping=False):
    if ping or not SISTER_USERNAME:
        return f'<a href="tg://user?id={SISTER_ID}">Milla 🎀</a>'
    return f'<a href="https://t.me/{SISTER_USERNAME}">Milla 🎀</a>'


MUM_TAG_PATTERN = re.compile(
    r"\btag\b.{0,20}?\b(?:(?:your|ur)\s+(?:mum|mom|mummy|mommy|mother|mama)|mum|mummy|gift)\b",
    re.I | re.S)
SISTER_TAG_PATTERN = re.compile(
    r"\btag\b.{0,20}?\b(?:(?:your|ur)\s+(?:little\s+)?(?:sister|sis)|milla|sis)\b",
    re.I | re.S)
BROTHERS_TAG_PATTERN = re.compile(
    r"\btag\b.{0,20}?\b(?:(?:your|ur)\s+(?:big\s+|little\s+)?(?:brothers?|bros?)|brothers|bros)\b",
    re.I | re.S)
MARIO_TAG_PATTERN = re.compile(r"\btag\b.{0,20}?\b(?:mario|marieo)\b", re.I | re.S)
BLOODY_TAG_PATTERN = re.compile(
    r"\btag\s+(?:@?heis_bd|bloody|bd)\b|\btag\b.{0,20}?\b(?:brother|bro)\s+bloody\b",
    re.I | re.S)
FAMILY_TAG_PATTERN = re.compile(
    r"\btag\b.{0,25}?\b(?:(?:your|ur)\s+(?:whole\s+|entire\s+)?(?:family(?:\s+tree)?|fam|"
    r"siblings|folks|people)|(?:the\s+)?(?:whole\s+)?family\s+tree|everyone\s+in\s+your\s+family)\b",
    re.I | re.S)
FAMILY_ASK_PATTERN = re.compile(
    r"\b(?:who(?:'s|\s+is|\s+are|s)|tell\s+me\s+about|introduce)\b.{0,20}?"
    r"\b(?:your|ur)\s+(?:whole\s+)?(?:family|fam|siblings|brothers|bros)\b", re.I | re.S)
BROTHER_TAG_REPLIES = ["Those are my brothers: {tag}", "My brothers: {tag}"]
MARIO_TAG_REPLIES = ["That's my brother Mario, {tag}", "{tag}, my brother.", "My bro Mario: {tag}"]
BLOODY_TAG_REPLIES = ["That's my brother Bloody, {tag}", "{tag}, my brother.", "My bro Bloody: {tag}"]
MUM_TAG_REPLIES = ["That's my mum, {tag}", "{tag} is my mum.", "My mum: {tag}"]
SISTER_TAG_REPLIES = ["That's my little sister, {tag}", "{tag}, my sister.", "My sister: {tag}"]


def family_text(ping):
    """The whole family tree, tagged."""
    return ("🌳 <b>My family</b>\n<blockquote>"
            f"👩 Mum: {get_mum_tag(ping=ping)}\n"
            f"👧 Sister: {get_sister_tag(ping=ping)}\n"
            f"👦 Brothers: {get_brother_tag(ping=ping, who='mario')} and "
            f"{get_brother_tag(ping=ping, who='bloody')}\n"
            f"💍 Wife: {get_wife_tag(ping=ping)}</blockquote>")


def family_tag_reply(text, user, boss):
    """Answers 'tag your family / brothers / mum / Mario...' in plain words, no command."""
    if re.search(r"\b(my|his|her)\b", text, re.I):
        return None
    ping_all = boss or any(f(user) for f in (is_mum, is_sister, is_brother, is_spouse))
    if FAMILY_TAG_PATTERN.search(text) or FAMILY_ASK_PATTERN.search(text):
        return family_text(ping_all)
    if BLOODY_TAG_PATTERN.search(text):
        return random.choice(BLOODY_TAG_REPLIES).format(
            tag=get_brother_tag(ping=is_bloody(user) or boss, who="bloody"))
    if MARIO_TAG_PATTERN.search(text):
        return random.choice(MARIO_TAG_REPLIES).format(
            tag=get_brother_tag(ping=is_mario(user) or boss, who="mario"))
    if BROTHERS_TAG_PATTERN.search(text):
        both = (get_brother_tag(ping=ping_all, who="mario") + " and "
                + get_brother_tag(ping=ping_all, who="bloody"))
        return random.choice(BROTHER_TAG_REPLIES).format(tag=both)
    if MUM_TAG_PATTERN.search(text):
        return random.choice(MUM_TAG_REPLIES).format(
            tag=get_mum_tag(ping=is_mum(user) or boss))
    if SISTER_TAG_PATTERN.search(text):
        return random.choice(SISTER_TAG_REPLIES).format(
            tag=get_sister_tag(ping=is_sister(user) or boss))
    return None


def get_wife_tag(ping=False):
    """Clickable tag for Lamastu. ping=True notifies her (owner only)."""
    if ping or not SPOUSE_USERNAME:
        return f'<a href="tg://user?id={SPOUSE_ID}">Lamastu 💕</a>'
    return f'<a href="https://t.me/{SPOUSE_USERNAME}">Lamastu 💕</a>'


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
        "lamastu" in m["content"].lower() or "wife" in m["content"].lower()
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
    r"\b(her|your\s+wife|lamastu|lamatsu|your\s+(babe|queen|girl|woman))(\W?s)?\b.{0,25}"
    r"\b(handle|username|user\s*name|telegram|tg|contact)\b"
    r"|\b(handle|username|user\s*name|contact|telegram)\b.{0,25}"
    r"\b(of\s+)?(your\s+wife|lamastu|lamatsu|her)\b",
    re.IGNORECASE | re.DOTALL)

WIFE_WORDS = re.compile(r"wife|lamastu|lamatsu|spouse|babe|queen|missus", re.IGNORECASE)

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



# ---------------------------------------------------------------
# TEXT SLANG: spelled out before Jay's brain sees it
# ---------------------------------------------------------------
SLANG = {
    "ngl": "not gonna lie", "hru": "how are you", "hbu": "how about you",
    "wbu": "what about you", "wyd": "what are you doing", "wym": "what do you mean",
    "wdym": "what do you mean", "bby": "baby", "bb": "baby", "fr": "for real",
    "frfr": "for real for real", "ong": "on god", "tbh": "to be honest",
    "idk": "I don't know", "idc": "I don't care", "ikr": "I know right",
    "omw": "on my way", "brb": "be right back", "gtg": "got to go",
    "ttyl": "talk to you later", "rn": "right now", "smh": "shaking my head",
    "lmk": "let me know", "nvm": "never mind", "ily": "I love you",
    "ilysm": "I love you so much", "jk": "just kidding", "irl": "in real life",
    "fyi": "for your information", "ofc": "of course", "ty": "thank you",
    "thx": "thanks", "pls": "please", "plz": "please", "gm": "good morning",
    "gn": "good night", "u": "you", "ur": "your", "luv": "love", "tho": "though",
    "imo": "in my opinion", "bf": "boyfriend", "gf": "girlfriend", "hmu": "hit me up",
    "nm": "not much", "sup": "what's up", "wsp": "what's up", "ik": "I know",
}
_SLANG_RX = re.compile(r"\b(" + "|".join(sorted(SLANG, key=len, reverse=True)) + r")\b", re.I)


def expand_slang(text):
    """'hru bby' -> 'how are you baby'. Leaves commands and links alone."""
    if not text or text.startswith("/") or "http" in text:
        return text
    return _SLANG_RX.sub(lambda m: SLANG[m.group(1).lower()], text)


BRACKET_RULE = (
    "\n\nLines in [square brackets] inside the user's message are facts you simply "
    "know about who is talking and what was said in the chat. Use them silently: "
    "never quote them, and never say you checked, verified or looked anyone up. "
    "The speaker named there is the one talking to you now; lines from other people "
    "belong to those people, so never mix up who said what.")


def get_groq_response(user_id, user_message, chat_type="private",
                      display_name="dear", boss=False, spouse=False,
                      bosswife=False, math=False, context="", known=None):
    user_message = expand_slang(user_message)
    record = memory_db.setdefault(str(user_id), {"profile": {}, "messages": []})
    profile = record["profile"]
    name = known[0] if known else profile.get("name", display_name)
    gender = profile.get("gender", "unknown")
    pronoun = {"female": "she is female", "male": "he is male"}.get(gender, "")

    if boss:
        who = (
            " Joseph (Jossy), your creator and boss. You know him personally and "
            "recognise him instantly: use his name naturally (Joseph, boss) and talk "
            "to him directly, never about him in the third person. You two are close "
            "and respect each other: warm, playful, a little teasing. When he says "
            "'my wife', 'mine' or 'wife' he means Mrs. Jossy, never Lamastu, who is "
            "YOUR wife. If he asks who he is, tell him: Joseph, your creator and boss.")
    elif spouse:
        who = (
            " Your wife, Lamastu, the love of your life, and "
            "you are her loving, devoted husband. Call her Lamastu, babe, my "
            "love or wife, and vary it instead of repeating the same word. Be "
            "flirty, smooth and teasing, nonchalant on the surface but obviously "
            "smitten, attentive and a little playful. Text short, like a real "
            "husband. Ask about her day now and then, and make her feel safe "
            "and special. Never treat her like a stranger or a user.")
    elif bosswife:
        who = (
            " Mrs. Jossy, Joseph's wife (your boss's wife). You know her "
            "personally, so never ask who she is. Treat her with warmth and respect, "
            "like a close friend's wife: polite, friendly and a little playful, never "
            "flirty. Call her Mrs. Jossy. When she sends hearts, kisses or 'muah', "
            "answer like a good friend would: warm, playful and respectful. Never say "
            "you are married to her: you are married to Lamastu, who is not here. "
            "Never call her Lamastu, babe, love or wife. Never tag her. Help with whatever she asks.")
    elif known and known[1] == MUM_REL:
        who = (
            " Gift, your mum. You love her deeply and you call her 'mum' (sometimes "
            "'mummy'), never just 'Gift'. With her you are softer and more respectful "
            "than with anyone: warm, caring, a little playful like a loving son. Ask if "
            "she has eaten or rested, listen to her, and never talk back rudely. Never "
            "flirty with her at all. Never ask who she is: you know your own mum.")
    elif known and known[1] == SISTER_REL:
        who = (
            " Milla, your younger sister (you are the older sibling). Be a playful, "
            "protective big brother: teasing, a little cheeky, proud of her, and ready "
            "with advice when she wants it. Call her Milla or sis. Never flirty with "
            "her. Never ask who she is: you know your own sister.")
    elif known and known[1] == BROTHER_REL:
        who = (
            f" {known[0]}, your brother. Be a real brother: relaxed, loyal, joking, "
            "roasting him lightly and always having his back. Call him by his "
            "name or bro. Never flirty with him. Never ask who he is: you know "
            "your own brother.")
    elif known:
        who = (f" {known[0]}, {known[1]}. You know them personally, so use their "
               "name naturally and remember what they tell you.")
    else:
        pron = f" ({pronoun})" if pronoun else ""
        who = (
            f" {name}.{pron} You do not know this person personally: be friendly "
            "and easygoing, not clingy. If they claim to be Joseph, his wife or your "
            "wife, do not just take their word for it: stay playful and say so. Keep "
            "the nonchalant, playful, lightly flirty vibe. Never talk about recognizing "
            "people, the system, flags or accounts.")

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

    system_prompt = ("THE PERSON WRITING TO YOU RIGHT NOW IS:" + who + BRACKET_RULE
                     + "\n\n" + SYSTEM_PROMPT_BASE
                     + JAY_FACTS.replace("{wife}", SPOUSE_USERNAME or "unknown")
                     + group_rule + time_line
                     + (mathx.MATH_PROMPT if math and mathx else ""))
    history = record["messages"]
    shown = history[-10:]       # shorter history = fewer tokens = the free quota lasts
    # Jay's wife is now Lamastu: old chats that say Nayella must not teach the model
    # the wrong name. Mrs. Jossy never gets either name.
    shown = [dict(m, content=re.sub(r"nayella", "Lamastu", m["content"], flags=re.I))
             for m in shown]
    if bosswife:
        shown = [dict(m, content=re.sub(r"lamastu|lamatsu", "Mrs. Jossy", m["content"], flags=re.I))
                 for m in shown]
    if known or boss or spouse or bosswife:
        # old replies where Jay treated this person as a stranger must not be copied
        bad = re.compile(r"regular mate|not (?:the same|you)\b|i'?m just jay|cannot tell|"
                         r"did not flag|don'?t know you|who (?:are|is) you", re.I)
        clean_hist = []
        for m in shown:
            if m["role"] == "assistant" and bad.search(m["content"]):
                if clean_hist and clean_hist[-1]["role"] == "user":
                    clean_hist.pop()
                continue
            clean_hist.append(m)
        shown = clean_hist
    messages = (
        [{"role": "system", "content": system_prompt}]
        + shown
        + [{"role": "user", "content": (context + "\n" if context else "") + user_message}])

    use_math = bool(math and mathx)
    if use_math:
        raw = llm.chat_math(messages, timeout=75)
        if raw:
            raw = mathx.fill_calcs(raw)       # exact values replace [[CALC: ...]]
    else:
        raw = llm.chat(messages, temperature=0.9, timeout=60)
    if raw:
        ai_reply, plain_reply = clean_ai_text(raw, long=use_math)
        who_name = "Mrs. Jossy" if bosswife else "Lamastu"
        pat = r"nayella|lamastu|lamatsu" if bosswife else r"nayella"
        ai_reply = re.sub(pat, who_name, ai_reply, flags=re.I)
        plain_reply = re.sub(pat, who_name, plain_reply, flags=re.I)
        if len(plain_reply) < 100 and REFUSAL_PATTERN.search(plain_reply):
            plain_reply = ai_reply = random.choice(
                WIFE_FALLBACKS if spouse else REFUSAL_FALLBACKS)
        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": plain_reply})
        record["messages"] = history[-30:]
        save_memory()
        return ai_reply

    try:
        alert_owner_once("🧠 Every AI provider failed just now (usually daily or monthly limits).\n"
                         + llm.status(), key="ai-down", every=1800)
    except Exception:
        pass
    return "My brain is rate-limited right now. Give me a minute and say that again 🙏"


def describe_message(msg):
    """Everything Jay can read in a message: text, buttons, polls, files, photos."""
    parts = []
    t = (msg.text or msg.caption or "").strip()
    if t:
        parts.append(t)
    poll = getattr(msg, "poll", None)
    if poll is not None:
        parts.append("Poll: " + str(poll.question) + " | Options: "
                     + " | ".join(str(o.text) for o in poll.options))
    doc = getattr(msg, "document", None)
    if doc is not None:
        parts.append(f"(a file: {getattr(doc, 'file_name', None) or 'unnamed'})")
    if getattr(msg, "photo", None):
        parts.append("(a photo)")
    sticker = getattr(msg, "sticker", None)
    if sticker is not None:
        parts.append(f"(a sticker {getattr(sticker, 'emoji', '') or ''})")
    if getattr(msg, "voice", None):
        parts.append("(a voice note)")
    labels = calco.buttons_of(msg) if calco else []
    if labels:
        parts.append("Buttons (these are the ONLY options, never use a move that is not "
                     "listed): " + " | ".join(labels))
    return "\n".join(parts)


AI_USER_PER_MIN = 6            # AI replies one person can get per minute
AI_BOSS_PER_MIN = 20           # the owner gets more room
AI_CHAT_PER_MIN = 20           # AI replies a whole chat can get per minute
AI_PAUSE_SECONDS = 120         # a chat that floods is paused this long
_ai_hits = {}
_ai_pause = {}
_ai_notice = {}
_ai_recent = {}
_ai_lock = threading.Lock()


def ai_budget(message, text):
    """(allowed, notice). Protects the AI quota from spam, repeats and runaway chats.
    notice is a short line to send, or None to stay silent."""
    now = time.time()
    user, cid = message.from_user, message.chat.id
    flood_alert = None
    with _ai_lock:
        same = (user.id, cid, (text or "")[:200])
        if now - _ai_recent.get(same, 0) < 12:
            return False, None                          # the same words again: ignore the repeat
        if _ai_pause.get(cid, 0) > now:
            return False, None                          # this chat is cooling down
        chat_hits = _ai_hits.setdefault(("c", cid), collections.deque())
        user_hits = _ai_hits.setdefault(("u", user.id), collections.deque())
        for dq in (chat_hits, user_hits):
            while dq and now - dq[0] > 60:
                dq.popleft()
        if len(chat_hits) >= AI_CHAT_PER_MIN:
            _ai_pause[cid] = now + AI_PAUSE_SECONDS
            flood_alert = (f"⚠️ Chat {cid} ({message.chat.title or 'private'}) sent Jay "
                           f"{AI_CHAT_PER_MIN}+ messages in a minute. AI replies paused there "
                           f"for {AI_PAUSE_SECONDS // 60} minutes to protect the quota.")
            result = (False, "Too many messages at once here, I'm taking a short break 😅")
        else:
            limit = AI_BOSS_PER_MIN if is_boss(user) else AI_USER_PER_MIN
            if len(user_hits) >= limit:
                if now - _ai_notice.get((cid, user.id), 0) > 60:
                    _ai_notice[(cid, user.id)] = now
                    return False, "Easy, one at a time 😏 give me a few seconds."
                return False, None
            chat_hits.append(now)
            user_hits.append(now)
            _ai_recent[same] = now
            if len(_ai_recent) > 2000:
                for k in [k for k, v in _ai_recent.items() if now - v > 60]:
                    _ai_recent.pop(k, None)
            result = (True, None)
    if flood_alert:
        alert_owner_once(flood_alert, key=f"flood{cid}", every=900)
    return result


def ask_jay(message, text):
    user = message.from_user
    kp = known_person(user)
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
    if reply is not None and calco:
        # a number puzzle with buttons (like Calco): solved exactly, never guessed
        try:
            solved = calco.answer(reply, original, kp[0] if kp else (user.first_name or ""))
        except Exception as e:
            print(f"calco error: {e}")
            solved = None
        if solved:
            remember_exchange(user.id, original, re.sub(r"<[^>]+>", "", solved))
            return solved
        if (calco.buttons_of(reply) and re.search(r"solv|answer|how|what|help|show|tell",
                                                  original, re.I)):
            math_mode = True        # unknown game: at least use the careful maths model
    ctx = []
    if message.chat.type in ("group", "supergroup"):
        lines = recent_chat_lines(message.chat.id, exclude_msg_id=message.message_id)
        if lines:
            ctx.append("[Recent chat, oldest first:\n" + "\n".join(lines) + "]")
    line = f"[Speaking to you now: {who_label(user, with_role=True)}"
    if reply is not None and reply.from_user is not None:
        quoted = describe_message(reply)
        if quoted:
            author = ("you (Jay)" if reply.from_user.id == get_bot_info().id
                      else who_label(reply.from_user, with_role=True))
            line += f'; replying to {author}: "{quoted[:700]}"'
    ctx.append(line + "]")
    allowed, notice = ai_budget(message, original)
    if not allowed:
        return notice                       # a short line, or None = stay silent
    return get_groq_response(
        user.id, text, message.chat.type, user.first_name or "dear",
        boss=is_boss(user), spouse=is_spouse(user),
        bosswife=is_bosswife(user), math=math_mode,
        context="\n".join(ctx), known=kp)


# ---------------------------------------------------------------
# COMMANDS (registered BEFORE the main text handler)
# ---------------------------------------------------------------
@bot.message_handler(commands=["start"])
def start_message(message):
    track_chat(message)
    if message.chat.type != "private":
        return
    kp = known_person(message.from_user)
    if kp:
        record = memory_db.setdefault(
            str(message.from_user.id), {"profile": {}, "messages": []})
        record["profile"]["name"] = kp[0]
        save_memory()
        if kp[1] == MUM_REL:
            bot.send_message(message.chat.id, "Hey mum 💛 how are you today?")
        elif kp[1] == SISTER_REL:
            bot.send_message(message.chat.id, "Hey Milla 😏 what's up?")
        elif kp[1] == BROTHER_REL:
            bot.send_message(message.chat.id, f"Yo {kp[0]} 🤝 what's good?")
        else:
            bot.send_message(message.chat.id, f"Hey {kp[0]} 🍷 what's good?")
        return
    bot.send_message(message.chat.id, "Hey! What is your name?")
    bot.register_next_step_handler(message, process_name)


def process_name(message):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "Please just type your name 😅")
        bot.register_next_step_handler(message, process_name)
        return
    name = message.text.strip()[:40]
    record = memory_db.setdefault(
        str(message.from_user.id), {"profile": {}, "messages": []})
    record["profile"]["name"] = name
    save_memory()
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
        "• /pic - Find real pictures (or say: show me a pic of lions)\n"
        "• /imagine - Draw an AI picture (or say: Jay draw a lion)\n"
        "• /quiz - Start a quiz game\n"
        "• /leaderboard - Quiz leaderboard\n"
        "• /time - Time anywhere (like /time London)\n"
        "• /tt - Download a TikTok video\n"
        "• /link - Get this group's link\n\n"
        "Group admins: /lock (lock or unlock the chat), /antilink on or off, "
        "/ban, /unban, /mute, /unmute, /promote, /tagall\n\n"
        "Just chat with me normally. In groups, call 'Jay' or reply to my "
        "messages. You can also send pictures and voice notes!")
    bot.send_message(message.chat.id, help_text, parse_mode="Markdown")


@bot.message_handler(commands=["myid"])
def myid_command(message):
    user = message.from_user
    role = ("Joseph" if is_boss(user) else "Lamastu" if is_spouse(user)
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
            bot.reply_to(message, "That is a bot. Reply to Lamastu's own message.")
            return
        new_id, new_username = target.id, (target.username or "")
    elif len(parts) > 1 and parts[1].isdigit():
        new_id, new_username = int(parts[1]), ""
    else:
        bot.reply_to(
            message,
            "Reply to Lamastu's message with /setwife, or use /setwife her_numeric_id")
        return

    if new_id == message.from_user.id:
        bot.reply_to(message, "That is your own account. Reply to Lamastu's message.")
        return

    SPOUSE_ID, SPOUSE_USERNAME = new_id, new_username
    save_json("spouse.json", {"id": new_id, "username": new_username})
    shown = f"@{new_username}" if new_username else "no username"
    bot.reply_to(
        message,
        f"Done. I will recognize this account as my wife.\nID: {new_id}\n{shown}")


@bot.message_handler(commands=["setbosswife"])
def set_bosswife_command(message):
    global BOSSWIFE_ID, BOSSWIFE_USERNAME
    if not is_boss(message.from_user):
        bot.reply_to(message, "Only the owner can use this command.")
        return
    reply = message.reply_to_message
    parts = message.text.split()
    if reply is not None and reply.from_user is not None and not reply.from_user.is_bot:
        target = reply.from_user
        new_id, new_username = target.id, (target.username or "")
    elif len(parts) > 1 and parts[1].isdigit():
        new_id, new_username = int(parts[1]), ""
    else:
        bot.reply_to(message, "Reply to Mrs. Jossy's message with /setbosswife, "
                              "or use /setbosswife her_numeric_id")
        return
    if new_id == message.from_user.id:
        bot.reply_to(message, "That is your own account. Reply to Mrs. Jossy's message.")
        return
    BOSSWIFE_ID, BOSSWIFE_USERNAME = new_id, new_username
    save_json("bosswife.json", {"id": new_id, "username": new_username})
    bot.reply_to(message, "✅ Saved. I'll know Mrs. Jossy from now on.")


@bot.message_handler(commands=["know"])
def know_command(message):
    if not is_boss(message.from_user):
        bot.reply_to(message, "Only the owner can use this command.")
        return
    reply = message.reply_to_message
    parts = message.text.split(maxsplit=1)
    if (reply is None or reply.from_user is None or reply.from_user.is_bot
            or len(parts) < 2 or not parts[1].strip()):
        bot.reply_to(message, "Reply to their message with: /know Name | who they are to us "
                              "(the second part is optional)")
        return
    name, _, relation = parts[1].partition("|")
    known_people[str(reply.from_user.id)] = {
        "name": name.strip()[:40],
        "relation": relation.strip()[:120] or "someone close to the family"}
    save_json(KNOWN_FILE, known_people)
    bot.reply_to(message, f"✅ I'll know {name.strip()[:40]} from now on.")


@bot.message_handler(commands=["forget"])
def forget_command(message):
    if not is_boss(message.from_user):
        bot.reply_to(message, "Only the owner can use this command.")
        return
    reply = message.reply_to_message
    if reply is None or reply.from_user is None:
        bot.reply_to(message, "Reply to the person's message with /forget")
        return
    if known_people.pop(str(reply.from_user.id), None) is not None:
        save_json(KNOWN_FILE, known_people)
        bot.reply_to(message, "Done. They're a regular member again.")
    else:
        bot.reply_to(message, "I didn't have them saved.")


@bot.message_handler(commands=["who"])
def who_command(message):
    """Owner-only check: what Jay sees for a person (reply to them, or yourself)."""
    if not is_boss(message.from_user):
        return
    reply = message.reply_to_message
    target = reply.from_user if reply is not None and reply.from_user else message.from_user
    kp = known_person(target)
    seen = f"{kp[0]}, {kp[1]}" if kp else "a regular member"
    uname = f"@{target.username}" if target.username else "none"
    bot.reply_to(message, f"👤 {target.first_name}\nID: {target.id}\nUsername: {uname}\n"
                          f"I see them as: {seen}")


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
TAG_PER_MESSAGE = 8            # mentions in one message
TAG_MAX = 240                  # most people tagged by one command
TAG_GAP = 3.2                  # seconds between messages (Telegram allows ~20 a minute per group)
TAG_COOLDOWN = 300             # seconds before the same group can be tagged again
_tag_last = {}


def _send_html(chat_id, text, reply_to=None):
    """send_message with a pause-and-retry when Telegram says 'slow down'."""
    for _ in range(3):
        try:
            return bot.send_message(chat_id, text, parse_mode="HTML",
                                    reply_to_message_id=reply_to)
        except telebot.apihelper.ApiTelegramException as e:
            if getattr(e, "error_code", 0) != 429:
                raise
            wait = 5
            try:
                wait = int(e.result_json.get("parameters", {}).get("retry_after", 5))
            except Exception:
                pass
            time.sleep(min(wait, 30))
    return None


def _tag_all_work(message, reason):
    chat_id = message.chat.id
    me = get_bot_info().id
    try:                                    # Telegram does let me list the admins
        for a in bot.get_chat_administrators(chat_id):
            if roster:
                roster.add(chat_id, a.user)
    except Exception as e:
        print(f"tagall: could not list admins: {e}")
    people = [(uid, n) for uid, n in (roster.members(chat_id) if roster else [])
              if uid not in (me, message.from_user.id)]
    if not people:
        bot.reply_to(message, "I haven't seen anyone in this group yet. People get added as "
                              "they chat or join, so try again a bit later.")
        return
    try:
        total = bot.get_chat_member_count(chat_id)
    except Exception:
        total = None
    people = people[:TAG_MAX]
    header = f"📢 <b>{html.escape(reason, quote=False)}</b>\n\n"
    for i in range(0, len(people), TAG_PER_MESSAGE):
        chunk = people[i:i + TAG_PER_MESSAGE]
        mentions = "  ".join(
            f'<a href="tg://user?id={uid}">{html.escape(name[:18] or "member", quote=False)}</a>'
            for uid, name in chunk)
        try:
            _send_html(chat_id, (header if i == 0 else "") + mentions,
                       reply_to=message.message_id if i == 0 else None)
        except Exception as e:
            print(f"tagall error: {e}")
            bot.reply_to(message, "⚠️ I could not do that here. Make sure I can send messages.")
            return
        time.sleep(TAG_GAP)
    note = f"✅ Tagged {len(people)} people"
    if total and len(people) + 1 < total:
        note += (f" out of about {total}. Telegram doesn't let me see everyone, so I tag the ones "
                 "I've seen chatting or joining. The list grows as people talk.")
    try:
        _send_html(chat_id, note)
    except Exception:
        pass


@bot.message_handler(commands=["tagall"])
def tag_all_members(message):
    track_chat(message)
    if message.chat.type not in ("group", "supergroup"):
        bot.reply_to(message, "This command works in group chats only.")
        return
    if not is_group_admin(message):
        bot.reply_to(message, "Only group admins can use this command.")
        return
    now = time.time()
    wait = TAG_COOLDOWN - (now - _tag_last.get(message.chat.id, 0))
    if wait > 0 and not is_owner(message.from_user.id):
        bot.reply_to(message, f"I just tagged everyone here. Try again in {int(wait // 60) + 1} min.")
        return
    _tag_last[message.chat.id] = now
    args = message.text.split(maxsplit=1)
    reason = (args[1].strip() if len(args) > 1 else "Attention everyone! 🍷")[:200]
    threading.Thread(target=_tag_all_work, args=(message, reason), daemon=True).start()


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
music_slots = threading.Semaphore(3)   # 3 songs are prepared at the same time
_music_wait_lock = threading.Lock()
_music_waiting = [0]            # people waiting in line
MAX_IN_LINE = 10
SHOW_SONG_STATUS = False      # True = also post a "Looking for your song..." message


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


MUSIC_CACHE_FILE = "music_cache.json"
music_cache = load_json(MUSIC_CACHE_FILE, {})
_music_cache_lock = threading.Lock()


def music_key(query):
    return " ".join(re.findall(r"[a-z0-9]+", query.lower()))


def music_caption(info, requester, part=None):
    """Styled caption: song name, then a quote block with artist, album, time."""
    esc = lambda s: html.escape(str(s), quote=False)
    artist = (info.get("artist") or
              re.sub(r"\s*-\s*topic$", "", info.get("uploader") or "", flags=re.I)
              or "Unknown artist").strip()
    track = (info.get("track") or info.get("title") or "Unknown song").strip()
    track = re.sub(r"\s*[\(\[](?:official|lyric|lyrics|audio|video|hd|hq|music)[^\)\]]*[\)\]]",
                   "", track, flags=re.I).strip()
    if " - " in track and artist.lower().split()[0] in track.lower().split(" - ")[0]:
        track = track.split(" - ", 1)[1].strip()
    lines = [f"👤 {esc(artist)}"]
    if info.get("album"):
        lines.append(f"💿 {esc(info['album'])}")
    dur = int(info.get("duration") or 0)
    if dur:
        lines.append(f"⏱ {dur // 60}:{dur % 60:02d}")
    lines.append(f"🍷 Played by Jay for {esc(requester)}")
    head = f"🎧 <b>{esc(track)}</b>" + (f" · part {part}" if part else "")
    return head + "\n<blockquote>" + "\n".join(lines) + "</blockquote>", track[:64], artist[:64]


LYRICS_OFF_FILE = "lyrics_off.json"
lyrics_off = set(load_json(LYRICS_OFF_FILE, []))      # chats where lyrics are switched off


def send_lyrics(message, info, reply_to_id=None):
    """Lyrics in a collapsible quote, right under the song. Silent if nothing is found."""
    if lyrics is None or message.chat.id in lyrics_off:
        return
    try:
        _cap, track, artist = music_caption(info, "")
        if artist.startswith("Unknown"):
            artist = ""
        text = lyrics.find(artist, track, int(info.get("duration") or 0))
        if not text:
            return
        bot.send_message(message.chat.id, lyrics.format_message(track, artist, text),
                         parse_mode="HTML", reply_to_message_id=reply_to_id or message.message_id)
    except Exception as e:
        print(f"Lyrics error: {e}")


YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)", re.IGNORECASE)
MusicError = getattr(music, "MusicError", None) or type("MusicError", (Exception,), {})


def send_audio_file(message, path, title, performer, duration, caption=None):
    """Sends one audio file (with the styled caption when given). Returns the sent message.
    A slow or dropped connection is retried, so one hiccup does not lose the song."""
    extra = {"caption": caption, "parse_mode": "HTML"} if caption else {}
    ApiError = telebot.apihelper.ApiTelegramException
    for attempt in range(3):
        with open(path, "rb") as f:
            try:
                return bot.send_audio(
                    message.chat.id, f, title=(title or "")[:64],
                    performer=(performer or "")[:64], duration=int(duration or 0),
                    reply_to_message_id=message.message_id, timeout=300, **extra)
            except ApiError:
                if path.lower().endswith((".mp3", ".m4a")):
                    raise
                f.seek(0)                   # a format Telegram's player does not take
                return bot.send_document(
                    message.chat.id, f, caption=(title or "")[:200],
                    reply_to_message_id=message.message_id, timeout=300)
            except Exception as e:          # network trouble: wait a little and try again
                if attempt == 2:
                    raise
                print(f"Upload hiccup ({e}); retrying in {3 * (attempt + 1)}s")
                time.sleep(3 * (attempt + 1))


def _send_song(message, info, path, prefix, requester, key):
    """Sends a downloaded song in parts if needed, remembers single files for next time."""
    duration = int(info.get("duration") or 0)
    parts = music.make_parts(path, prefix, duration) if music else [(path, duration)]
    total = len(parts)
    first_id = None
    for i, (part, secs) in enumerate(parts, 1):
        cap, track, artist = music_caption(info, requester, part=f"{i}/{total}" if total > 1 else None)
        label = track if total == 1 else f"{track} ({i}/{total})"
        sent = send_audio_file(message, part, label, artist, secs, caption=cap)
        if first_id is None and sent is not None:
            first_id = sent.message_id
        if total == 1 and getattr(sent, "audio", None):
            with _music_cache_lock:
                music_cache[key] = {
                    "file_id": sent.audio.file_id, "track": info.get("track") or info.get("title"),
                    "title": info.get("title"), "artist": info.get("artist"),
                    "uploader": info.get("uploader"), "album": info.get("album"),
                    "duration": duration}
                if len(music_cache) > 500:
                    music_cache.pop(next(iter(music_cache)))
                save_json(MUSIC_CACHE_FILE, music_cache)
    threading.Thread(target=send_lyrics, args=(message, info, first_id), daemon=True).start()


def try_cached_song(message, query):
    """A song that was sent before goes out at once, with no waiting in line."""
    key = music_key(query)
    with _music_cache_lock:
        hit = music_cache.get(key)
    if not hit:
        return False
    try:
        cap, track, artist = music_caption(hit, message.from_user.first_name or "you")
        sent = bot.send_audio(message.chat.id, hit["file_id"], caption=cap, parse_mode="HTML",
                              title=track, performer=artist, duration=int(hit.get("duration") or 0),
                              reply_to_message_id=message.message_id)
        threading.Thread(target=send_lyrics, args=(message, hit, sent.message_id),
                         daemon=True).start()
        return True
    except Exception as e:
        print(f"Music cache miss ({e})")
        with _music_cache_lock:
            music_cache.pop(key, None)
        return False


def deliver_audio(message, query, prefix):
    """1) a song sent before goes out instantly, 2) the ranked SoundCloud/YouTube search
    finds the original full-length version, 3) if that fails, the YouTube downloader."""
    requester = message.from_user.first_name or "you"
    key = music_key(query)
    with _music_cache_lock:
        hit = music_cache.get(key)
    if hit:
        try:
            cap, track, artist = music_caption(hit, requester)
            bot.send_audio(message.chat.id, hit["file_id"], caption=cap, parse_mode="HTML",
                           title=track, performer=artist, duration=int(hit.get("duration") or 0),
                           reply_to_message_id=message.message_id)
            return
        except Exception as e:
            print(f"Music cache miss ({e})")
            with _music_cache_lock:
                music_cache.pop(key, None)

    use_search = bool(music and music.available() and not YOUTUBE_RE.search(query))
    sc_error = None
    if use_search:
        try:
            info, path = music.fetch(query, prefix)
            _send_song(message, info, path, prefix, requester, key)
            return
        except MusicError as e:
            if e.kind not in ("missing", "previews", "generic", "region", "drm"):
                raise
            sc_error = e
            print(f"Music search failed ({e.kind}): {e.detail or e}")
            if e.kind == "generic":
                alert_owner_once(f"⚙️ Music problem: {e.detail[:300]}",
                                 key="music-generic", every=1800)
            music.cleanup(prefix)
    try:
        path, info = media.download_audio(query, prefix)
    except Exception:
        if sc_error:
            raise sc_error              # tell the person the more useful message
        raise
    _send_song(message, info, path, prefix, requester, key)


def send_media(message, query, kind):
    """kind is 'audio' (/play) or 'video' (/yt)."""
    if not media.available():
        bot.reply_to(message, "Downloads are not installed on this server.")
        return
    if kind == "audio" and try_cached_song(message, query):
        return

    status = None
    if not music_slots.acquire(blocking=False):
        with _music_wait_lock:
            if _music_waiting[0] >= MAX_IN_LINE:
                bot.reply_to(message, "Too many songs in line right now. Try again in a minute.")
                return
            _music_waiting[0] += 1
            place = _music_waiting[0]
        status = bot.reply_to(message, f"⏳ You're in line ({place} waiting). I'll start soon...")
        music_slots.acquire()                       # waits here until a slot frees up
        with _music_wait_lock:
            _music_waiting[0] -= 1

    working = "🎧 Looking for your song..." if kind == "audio" else "🎬 Getting your video..."
    if kind == "audio" and not SHOW_SONG_STATUS:
        if status is not None:                      # the "in line" notice is done with
            try:
                bot.delete_message(status.chat.id, status.message_id)
            except Exception:
                pass
            status = None
    elif status is None:
        status = bot.reply_to(message, working)
    else:
        try:
            bot.edit_message_text(working, chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass

    def show_error(text):
        """Edits the status message if there is one, otherwise replies."""
        try:
            if status is not None:
                bot.edit_message_text(text, chat_id=status.chat.id, message_id=status.message_id)
            else:
                bot.reply_to(message, text)
        except Exception:
            pass

    stop_action = threading.Event()

    def keep_action():                              # "sending audio..." in the chat header
        action = "upload_audio" if kind == "audio" else "upload_video"
        while not stop_action.is_set():
            try:
                bot.send_chat_action(message.chat.id, action)
            except Exception:
                pass
            stop_action.wait(4.5)
    threading.Thread(target=keep_action, daemon=True).start()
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
        if status is not None:
            try:
                bot.delete_message(status.chat.id, status.message_id)
            except Exception:
                pass
    except MusicError as e:
        print(f"Music error ({getattr(e, 'kind', '?')}): {getattr(e, 'detail', '') or e}")
        show_error(f"⚠️ {getattr(e, 'user_message', str(e))}")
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
        show_error(f"⚠️ {e.user_message}")
    except Exception as e:
        print(f"Media error: {e}")
        alert_owner_once(f"⚙️ Download crashed: {str(e)[:300]}", key="media-crash", every=1800)
        show_error("⚠️ I could not get that one right now. Please try again.")
    finally:
        stop_action.set()
        try:
            media.cleanup(prefix)
            if music:
                music.cleanup(prefix)
        except Exception as e:                  # cleanup must never keep the slot locked
            print(f"Cleanup error: {e}")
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


@bot.message_handler(commands=["lyrics"])
def lyrics_command(message):
    """/lyrics on | off | song name (by artist)"""
    track_chat(message)
    if lyrics is None:
        bot.reply_to(message, "Lyrics are not available on this server.")
        return
    parts = message.text.split(maxsplit=1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if arg.lower() in ("on", "off"):
        if message.chat.type != "private" and not (is_boss(message.from_user)
                                                   or is_group_admin(message)):
            bot.reply_to(message, "Only group admins can change this.")
            return
        if arg.lower() == "off":
            lyrics_off.add(message.chat.id)
        else:
            lyrics_off.discard(message.chat.id)
        save_json(LYRICS_OFF_FILE, sorted(lyrics_off))
        bot.reply_to(message, "🎤 Lyrics are now " + ("OFF." if arg.lower() == "off" else "ON."))
        return
    if not arg:
        state = "OFF" if message.chat.id in lyrics_off else "ON"
        bot.reply_to(message, f"🎤 Lyrics under songs: {state}.\n"
                              "/lyrics on or /lyrics off to change it, or /lyrics song by artist "
                              "to get the lyrics of a song.")
        return

    def work():
        title, artist = music.parse_query(arg) if music else (arg, "")
        text = lyrics.find(artist, title)
        if not text:
            bot.reply_to(message, "I couldn't find lyrics for that. Try: /lyrics song by artist")
            return
        bot.send_message(message.chat.id, lyrics.format_message(title, artist, text),
                         parse_mode="HTML", reply_to_message_id=message.message_id)
    threading.Thread(target=work, daemon=True).start()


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


_IMG_REQ = re.compile(
    r"^\W*(?:jay\W+)?(?:(?:please|pls|abeg)\W+)?"
    r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?"
    r"(?:generate|create|make|draw|design|paint|render)\s+(?:me\s+)?"
    r"(?:an?\s+|the\s+|some\s+)?(?:image|picture|photo|pic|drawing|artwork|illustration|"
    r"logo|wallpaper|poster|portrait)\s*(?:of|for|showing|with|:|-)?\s*(?P<q>.*)$",
    re.I | re.S)
_DRAW_REQ = re.compile(
    r"^\W*(?:jay\W+)?(?:(?:please|pls|abeg)\W+)?"
    r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:draw|paint)\s+(?:me\s+)?"
    r"(?P<q>(?:an?|the)\s+.+)$", re.I | re.S)


def image_prompt(text):
    """None if this is not an image request, '' if nothing to draw was named."""
    t = (text or "").strip()
    m = _IMG_REQ.match(t) or _DRAW_REQ.match(t)
    return m.group("q").strip(" .,!?\"'") if m else None


# ---------------- REAL PHOTOS ----------------
photo_slots = threading.Semaphore(3)
_photo_last = {}

_PHOTO_REQ = re.compile(
    r"^\W*(?:jay\W+)?(?:(?:please|pls|abeg|kindly)\W+)?"
    r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?"
    r"(?:show|send|find|get|search(?:\s+for)?|bring|drop|give|look\s+for)\s+(?:me\s+)?"
    r"(?:an?\s+|the\s+|some\s+)?(?:(?:real|actual|original)\s+)?"
    r"(?P<kind>images?|pictures?|photos?|pics?)\s*(?:of|for|showing|with|:|-)?\s*(?P<q>.*)$",
    re.I | re.S)


def photo_request(text):
    """None if this is not a request for real pictures, else (query, wants_several)."""
    m = _PHOTO_REQ.match((text or "").strip())
    if not m:
        return None
    q = re.sub(r"\s+(?:for\s+me|please|pls|abeg|now)\W*$", "", m.group("q"), flags=re.I)
    return q.strip(" .,!?\"'"), m.group("kind").lower().endswith("s")


def send_photos(message, query, many=False):
    if photos is None:
        # no photo module: fall back to drawing
        send_image(message, query)
        return
    uid = message.from_user.id
    now = time.time()
    if not is_owner(uid) and now - _photo_last.get(uid, 0) < 8:
        bot.reply_to(message, "Give me a few seconds between pictures 🙂")
        return
    query = photos.clean(query)
    if not query:
        bot.reply_to(message, "Tell me what to look for, for example: /pic Eiffel Tower at night")
        return
    if not photo_slots.acquire(blocking=False):
        bot.reply_to(message, "I am busy finding pictures right now. Try again in a minute.")
        return

    _photo_last[uid] = now
    status = bot.reply_to(message, "📸 Looking for real pictures...")
    caption = f"📸 {query[:200]}"
    sent_any = False
    try:
        want = 4 if many else 1
        found = []
        for data, _title in photos.iter_images(query):
            if many:
                found.append(data)
                if len(found) >= want:
                    break
            else:
                try:
                    bot.send_photo(message.chat.id, io.BytesIO(data), caption=caption,
                                   reply_to_message_id=message.message_id)
                    sent_any = True
                    break
                except Exception as e:           # bad size or format: try the next picture
                    print(f"[photos] telegram refused one picture: {e}")
        if many and found:
            try:
                media = [telebot.types.InputMediaPhoto(
                    io.BytesIO(d), caption=caption if i == 0 else None)
                    for i, d in enumerate(found)]
                if len(media) == 1:
                    raise ValueError("single")
                bot.send_media_group(message.chat.id, media,
                                     reply_to_message_id=message.message_id)
                sent_any = True
            except Exception as e:
                if str(e) != "single":
                    print(f"[photos] album failed, sending one by one: {e}")
                for i, d in enumerate(found):
                    try:
                        bot.send_photo(message.chat.id, io.BytesIO(d),
                                       caption=caption if not sent_any else None,
                                       reply_to_message_id=message.message_id)
                        sent_any = True
                    except Exception as e2:
                        print(f"[photos] telegram refused one picture: {e2}")
        if sent_any:
            try:
                bot.delete_message(status.chat.id, status.message_id)
            except Exception:
                pass
            return
        raise photos.PhotoError("none")
    except photos.PhotoError as e:
        print(f"Photo search ({e.kind}): {e.detail or e}")
        try:
            bot.edit_message_text(f"⚠️ {e.user_message}", chat_id=status.chat.id,
                                  message_id=status.message_id)
        except Exception:
            pass
        if e.kind == "none" and imagegen is not None:
            # nothing real exists for that (for example "a lion wearing a crown"): draw it
            try:
                bot.delete_message(status.chat.id, status.message_id)
            except Exception:
                pass
            threading.Thread(target=send_image, args=(message, query), daemon=True).start()
    except Exception as e:
        print(f"Photo error: {e}")
        try:
            bot.edit_message_text("⚠️ I could not get pictures right now. Please try again.",
                                  chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass
    finally:
        photo_slots.release()


@bot.message_handler(commands=["pic", "pics", "photo", "photos", "image", "img", "real"])
def photo_command(message):
    track_chat(message)
    cmd = (message.text or "").split()[0].lstrip("/").split("@")[0].lower()
    parts = message.text.split(maxsplit=1)
    query = parts[1].strip() if len(parts) > 1 else ""
    if not query and message.reply_to_message:
        query = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    threading.Thread(target=send_photos, args=(message, query, cmd.endswith("s")),
                     daemon=True).start()


@bot.message_handler(commands=["imagine", "draw"])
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

    # Lamastu: answer from the same sticker pack she sent from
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

            ai_reply = ask_jay(message, user_text) or "Give me a few seconds, I'm getting a lot of messages 🙏"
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

    # Joseph's wife (Mrs. Jossy): tag her or say who she is
    if WHOAMI_PATTERN.search(text):
        safe_reply(message, whoami_reply(user))
        return
    claimed = claim_reply(user, text)
    if claimed:
        safe_reply(message, claimed)
        return

    fam = family_tag_reply(text, user, boss)
    if fam:
        safe_reply(message, fam)
        return

    boss_wife_ask = bool(boss and (
        (re.search(r"\btag\b.{0,15}\b(wife|wifey|missus)\b", text, re.I | re.S)
         and not re.search(r"\b(your|ur|lamastu|lamatsu)\b", text, re.I))
        or re.search(r"\btag\s+(?:mine|my\s+own|my\s+(?:wife|wifey|queen|lady|woman|babe|"
                     r"baby|missus|better\s+half))\b", text, re.I)))
    if boss and (boss_wife_ask or (MY_WIFE_PATTERN.search(text)
                                   and re.search(r"\b(tag|who|whos|who's)\b", text, re.I))):
        safe_reply(message, random.choice(BOSSWIFE_REPLIES_TO_BOSS).format(
            tag=get_bosswife_tag(ping=True)))
        return
    if BOSSWIFE_PATTERN.search(text) and re.search(
            r"\b(tag|who|whos|who's|mention|call|show)\b", text, re.I):
        safe_reply(message, random.choice(
            BOSSWIFE_REPLIES_TO_BOSS if boss else BOSSWIFE_REPLIES).format(
            tag=get_bosswife_tag(ping=boss)))
        return
    if is_bosswife(user) and HUSBAND_TAG.search(text):
        safe_reply(message, get_tag())
        return

    # Lamastu: tag her, or give her handle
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
            safe_reply(message, verse_html + ("\n\n" + ai if ai else ""))
            return

    pr = photo_request(text)
    if pr is not None and photos is not None:
        threading.Thread(target=send_photos, args=(message, pr[0], pr[1]),
                         daemon=True).start()
        return
    try:
        bot.send_chat_action(message.chat.id, "typing")
    except Exception:
        pass

    ai_reply = ask_jay(message, text)
    if ai_reply:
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

    if stickerdrop:
        try:
            stickerdrop.start(bot, lambda: list(groups_db.keys()), sticker_list, DEFAULT_TZ)
        except Exception as e:
            print(f"Could not start the sticker dropper: {e}")

    print("Jay is live...")
    bot.infinity_polling(
        skip_pending=True, timeout=30, long_polling_timeout=30,
        allowed_updates=["message", "edited_message", "callback_query", "poll_answer",
                         "my_chat_member", "chat_member"])
