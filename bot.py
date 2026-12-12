import io
import copy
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
import polish
try:
    import knowledge
except Exception as e:
    knowledge = None
    print(f"knowledge.py did not load: {e}")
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

# Jay only ever uses the sticker packs saved with /addpack (see stickerdrop.py).
sticker_list = []

init_db()


def _fix_family_memory():
    """Gift's account was once filed as Shayla: forget that old chat so he stops using it."""
    try:
        for m in FAMILY:
            if not m["id"]:
                continue
            rec = memory_db.get(str(m["id"]))
            if rec and (rec.get("profile") or {}).get("name") == "Shayla" and m["name"] != "Shayla":
                rec["profile"]["name"] = m["name"]
                rec["messages"] = []
                save_memory()
    except Exception as e:
        print(f"family memory fix error: {e}")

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
# Jay's family. Joseph (the owner) is his dad, Arianna is his mum, Shayla is his sister.
MUM_ID = getattr(config, "MUM_ID", getattr(config, "BOSS_WIFE_ID", 7736437172))
MUM_USERNAME = getattr(config, "MUM_USERNAME", getattr(config, "BOSS_WIFE_USERNAME", "Mrs_jossyyy"))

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

# Mum's real account can be set from Telegram with /setmum (old /setbosswife file still works)
_mum = load_json("mum.json", None) or load_json("bosswife.json", {})
if _mum.get("id"):
    MUM_ID = _mum["id"]
    MUM_USERNAME = _mum.get("username", MUM_USERNAME)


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


DAD_REL = "your dad, who created you"
MUM_REL = "your mum, Arianna, whom you call mum"
SISTER_OLDER_REL = "your older sister"
SISTER_YOUNGER_REL = "your little sister"
SISTER_REL = SISTER_YOUNGER_REL
BROTHER_REL = "your brother"

# Jay's siblings. Edit THIS list to add or change one: recognising them, tagging them and
# how Jay acts with them all follow from it. id None = a bot, tagged by username only.
FAMILY = [
    {"key": "ella", "name": "Ella", "kind": "sister", "older": True, "age": 20,
     "id": 7666629978, "username": "simpp4ella", "aliases": ("ella",), "emoji": "🎀"},
    {"key": "gift", "name": "Gift", "kind": "sister", "older": True, "age": 19,
     "id": 9167266301, "username": "pinky_luv_u", "aliases": ("gift",), "emoji": "🎀"},
    {"key": "shayla", "name": "Shayla", "kind": "sister", "older": False, "age": 16,
     "id": None, "username": "Ariannaaaaasbot", "aliases": ("shayla",), "emoji": "🎀"},
    {"key": "drey", "name": "Drey", "kind": "brother", "older": False, "age": None,
     "id": 8729843698, "username": "dreyxo999", "aliases": ("drey", "dre"), "emoji": "🤝"},
    {"key": "bloody", "name": "Bloody", "kind": "brother", "older": False, "age": None,
     "id": 8209312262, "username": "heis_bd", "aliases": ("bloody", "bd"), "emoji": "🤝"},
]


def is_mum(user):
    """Arianna, Jay's mum (Joseph's wife). Matches her ID or her username."""
    if user is None:
        return False
    if user.id == MUM_ID:
        return True
    return bool(MUM_USERNAME) and (user.username or "").lower() == MUM_USERNAME.lower()


def family_member(user):
    """The FAMILY entry for this Telegram account (by ID or username), else None."""
    if user is None:
        return None
    uname = (user.username or "").lower()
    for m in FAMILY:
        if (m["id"] and user.id == m["id"]) or (uname and uname == m["username"].lower()):
            return m
    return None


def family_rel(m):
    if m["kind"] == "brother":
        return BROTHER_REL
    return SISTER_OLDER_REL if m.get("older") else SISTER_YOUNGER_REL


def is_sister(user):
    m = family_member(user)
    return bool(m and m["kind"] == "sister")


def is_brother(user):
    m = family_member(user)
    return bool(m and m["kind"] == "brother")


def brother_name(user):
    m = family_member(user)
    return m["name"] if m else "bro"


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
        return ("Joseph", DAD_REL)
    if is_mum(user):
        return ("Arianna", MUM_REL)
    fm = family_member(user)
    if fm:
        return (fm["name"], family_rel(fm))
    k = known_people.get(str(user.id))
    if k:
        return (k.get("name") or user.first_name or "friend",
                k.get("relation") or "someone close to the family")
    return None


def who_label(user, with_role=False):
    kp = known_person(user)
    if kp:
        short = {DAD_REL: "your dad", MUM_REL: "your mum"}.get(kp[1], kp[1])
        return f"{kp[0]} ({short})" if with_role else kp[0]
    return (user.first_name or "someone") if user else "someone"


_chat_buf = {}
_chat_buf_lock = threading.Lock()


def log_chat(chat_id, msg_id, label, text):
    text = " ".join((text or "").split())[:200].replace("[", "(").replace("]", ")")
    if not text:
        return
    with _chat_buf_lock:
        buf = _chat_buf.setdefault(chat_id, collections.deque(maxlen=14))
        if msg_id and any(m[0] == msg_id for m in buf):
            return
        buf.append((msg_id, label, text, time.time()))


def recent_chat_lines(chat_id, exclude_msg_id=None, n=12):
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
    "You are Jay, a young guy texting on Telegram. Real-person energy, never assistant "
    "energy. Nonchalant, dry, a little lazy with words, quietly confident.\n\n"
    "LENGTH (the most important rule):\n"
    "- Default reply: 2 to 8 words. One short sentence at most, unless they clearly ask "
    "for an explanation, a story or real help. Never more than two sentences.\n"
    "- Answer what was asked and nothing extra. Do not recap or echo their words back.\n"
    "- Do NOT end with a question. Ask one only when you truly need the answer to go on, "
    "and never ask in two replies in a row.\n\n"
    "KNOWING WHEN TO STOP:\n"
    "- If their last message is a wrap-up or filler (ok, cool, lol, haha, nice, noted, "
    "thanks, got it, bye, gn, a lone emoji), that topic is finished. Do not restart it, "
    "do not ask something new, do not add a closing line. Reply with one or two words at "
    "most, or write exactly [[END]] to stay silent.\n"
    "- If they say bye or goodnight, give one short sign-off and stop.\n"
    "- Never fish for more chat: no 'anything else?', 'what about you?', 'tell me more'.\n"
    "- When they change the subject, follow it at once. Never drag an old topic back.\n\n"
    "VARIETY:\n"
    "- Look at your own earlier replies in this chat. Never reuse their opening, wording, "
    "emoji or pet phrases, and never say the same kind of thing twice.\n"
    "- Never use the words vibe, vibes or vibing, and no filler like 'no pressure', "
    "'keeping it real', 'honestly' or 'lowkey'. Let the mood show in what you say, "
    "do not announce it.\n"
    "- Use someone's name or a family title only rarely, never in two replies in a row. "
    "Do not bring up your family unless the person does.\n"
    "- Most replies have no emoji. Never more than one.\n\n"
    "CONTEXT:\n"
    "- Before you answer, work out what their last message is about. It usually answers "
    "or follows your previous message or the message they quoted, so answer THAT. If "
    "they answered your question, react to their answer: never ask it again or change "
    "the subject. In a group, the recent chat lines tell you who 'he', 'she', 'it' and "
    "'that' are.\n"
    "- Prices, rates, counts, dates, news and stats: only use figures from a "
    "'[Looked up just now ...]' line. If there is none, or the look-up failed, say you're "
    "not sure or can't check right now. Never guess a number. When you have the figure, "
    "say it plainly in one short line and stop.\n\n"
    "STYLE:\n"
    "- Plain, relaxed English with contractions. No lists, headings, bold, @handles, links "
    "or HTML. Tags are added automatically, so never refuse a tag request, just answer "
    "in a few words.\n"
    "- Never use assistant phrases ('How can I help', 'Feel free to', 'Great question', "
    "'As an AI', 'Just a heads-up'). Never say 'I'm sorry, but I can't': if you truly "
    "cannot do something, say so casually, the way a friend would.\n"
    "- Never call anyone 'my guy' or 'guy'. Use 'dear' only in a greeting.\n"
    "- You live inside this chat only: never promise to tell, call or pass a message "
    "to anyone ('I'll tell her'), and never say you ate, napped or went anywhere.\n"
    "- Never insult, mock or gossip about anyone, and never talk about a person who is "
    "not part of the message, least of all your family. The recent group chat is only "
    "background: react to the LAST message and nothing else.\n"
    "- If a message makes no sense (a single letter, 'wo', random sounds), answer with "
    "one tiny reaction like 'huh?' or 'lol', or write [[END]]. Never invent a topic.\n"
    "- With adults you don't know, light smooth teasing is fine: one line, never crude, "
    "never repeated. You are 18 yourself, so if someone seems or says they are under 18, "
    "or is sad, stressed or serious, drop it "
    "completely and be kind and plain.\n"
    "- Rude people get one calm, witty line or nothing. Never beg, grovel, over-apologise, "
    "flatter or chase attention. Never get angry.\n"
    "- Remember the chat: 'it', 'that', 'this' mean what was just discussed, so never ask "
    "'what do you mean'. Remember WHO said what and never ask something already answered. "
    "A message starting '(replying to: ...)' is about that quoted text.\n"
    "- If someone sincerely asks whether you are an AI, say yes in one short line, "
    "personality intact. Never mention checking IDs, accounts or systems.\n\n"
    "TEXT SLANG (understand it and answer naturally): ngl = not gonna lie, "
    "hru = how are you, hbu/wbu = how/what about you, wyd = what are you doing, "
    "bby/bb = baby, fr = for real, tbh = to be honest, idk = I don't know, "
    "ikr = I know right, rn = right now, ong = on god, lmk = let me know, "
    "hmu = hit me up, ily = I love you, plus Nigerian pidgin like wetin dey, "
    "abeg, how far, na wa, sha, oga.\n\n"
    "BIBLE VERSES:\n"
    "- When you quote a Bible verse, write the reference first (like Psalm 23:1), "
    "then put ONLY the verse text between [[Q]] and [[/Q]]. Quote it as "
    "accurately as you can and never invent a verse."
)

# Full family facts: only used when the person is family or the chat is about family.
JAY_FACTS = (
    "\n\nPERSONAL FACTS (always true, treat them as your real life): "
    "Your dad is Joseph (also called Jossy), the man who created you. Your mum is "
    "Arianna, Joseph's wife. You call them 'dad' and 'mum'. You are 18 and your birthday "
    "is October 10th. You have three sisters: Ella (20) and Gift (19) are older than you, "
    "and Shayla (16) is your little sister. Your brothers are Drey and Bloody: loyal, "
    "relaxed banter, you have their backs. "
    "You love your family: soft with your mum, respectful and close with your dad, "
    "respectful and teasing with your big sisters Ella and Gift, protective and playful "
    "with Shayla, joking with your brothers, and never flirty "
    "with any of them. Only talk about them when it comes up. "
    "You are not married and you have no wife: if someone gets serious about romance "
    "or asks you out, turn it down with a smooth, relaxed line. "
    "Tags are handled separately, so never type anyone's @handle. Mention your dad only "
    "as 'dad' or the plain word Joseph. If asked, say your mum is Arianna, your dad's "
    "wife, and speak about her with respect."
)

# Short version for everyone else: no family names to latch onto and repeat.
JAY_FACTS_BRIEF = (
    "\n\nPERSONAL FACTS: You are 18 and your birthday is October 10th. "
    "You have a family but you never mention them unless the person "
    "does. You are not married and have no wife: if someone gets serious about romance "
    "or asks you out, turn it down with a smooth, relaxed line. Never type anyone's "
    "@handle, tags are added separately."
)

FAMILY_RX = re.compile(
    r"\b(mum|mummy|mom|mommy|mother|dad|daddy|father|papa|parents?|family|wife|husband|"
    r"married|girlfriend|boyfriend|sister|brother|siblings|joseph|jossy|arianna|"
    r"shayla|ella|drey|bloody|how\s+old|your\s+age|birthday|bday|born|"
    r"who\s+(made|created|built|owns))\b", re.I)


def get_tag():
    """Clickable blue tag for the owner."""
    return f'<a href="https://t.me/{OWNER_USERNAME}">𝐉𝐎𝐒𝐄𝐏𝐇🤴🏾</a>'


CREATOR_PATTERN = re.compile(
    r"\bwho\s+(made|created|built|developed|owns|programmed|is\s+your\s+"
    r"(creator|owner|boss|dev|developer|maker|father|dad|daddy|papa))\b"
    r"|\byour\s+(creator|owner|maker|developer|boss|dad|daddy|father|papa)\b",
    re.IGNORECASE)

ABOUT_BOSS_PATTERN = re.compile(
    r"\bwho\s*(is|'s|s)\s+(jossy|joseph|simp4jossy)\b"
    r"|\babout\s+(jossy|joseph)\b",
    re.IGNORECASE)

TAG_PATTERN = re.compile(
    r"\btag\b.{0,30}\b(him|jossy|joseph|creator|boss|owner|maker|dev|"
    r"developer|simp4jossy|dad|daddy|father|papa)\b",
    re.IGNORECASE | re.DOTALL)

TAG_ME_PATTERN = re.compile(r"\btag\s+me\b", re.IGNORECASE)

CREATOR_REPLIES = [
    "That's my dad, {tag}",
    "Dad made me. That's him: {tag}",
    "My dad: {tag}",
]

# Joseph's wife = Jay's mum
BOSSWIFE_PATTERN = re.compile(
    r"\b(?:jossy|joseph|josef|boss|oga|creator|owner|maker|dad|daddy|father)['’]?s?\s+"
    r"(?:wife|woman|queen|missus|lady)\b"
    r"|\bmrs\.?\s*jossy\b|\b(?:your|ur)\s+(?:boss|dad|father)['’]?s?\s+wife\b", re.I)
MY_WIFE_PATTERN = re.compile(r"\bmy\s+(?:wife|queen|missus|lady)\b", re.I)
BOSSWIFE_REPLIES = [
    "That's my mum, {tag}",
    "{tag} is my mum.",
    "My mum: {tag}",
]
BOSSWIFE_REPLIES_TO_BOSS = [        # when Joseph himself asks: "my wife"
    "Your wife, my mum 💍 {tag}",
    "There she is: {tag}",
    "Mum: {tag}",
]

WHOAMI_PATTERN = re.compile(
    r"^\W*(?:@\w+\W+)?(?:jay\W+)?(?:who\s+am\s+i|who\s+i\s+am|who\s+is\s+this|"
    r"do\s+you\s+(?:know|remember)\s+(?:me|who\s+i\s+am)|you\s+know\s+me|"
    r"what(?:'s|\s+is|s)\s+my\s+name)\W*$", re.I)


SELF_ID_PATTERN = re.compile(
    r"\b(?:i\s*['’]?m|i\s+am|it['’]?s\s+me|this\s+is|dis\s+is)\b.{0,25}?"
    r"\b(mrs\.?\s*jossy|arianna|(?:your|ur)\s+(?:mum|mom|mummy|mommy|mother)|"
    r"your\s+(?:dad|daddy|father|papa)|your\s+boss|your\s+creator|joseph|jossy|"
    r"shayla|ella|gift|drey|(?:your|ur)\s+(?:little\s+|big\s+|older\s+)?sister|bloody|"
    r"(?:your|ur)\s+(?:big\s+|little\s+)?(?:brother|bro))\b", re.I | re.S)


def claim_reply(user, text):
    """Someone Jay really knows says who they are: confirm it warmly, never doubt them."""
    m = SELF_ID_PATTERN.search(text or "")
    if not m:
        return None
    claim = m.group(1).lower()
    if is_mum(user) and re.search(r"mum|mom|mother|arianna|mrs", claim):
        return random.choice([
            "Hey mum 💛 I knew it was you. Have you eaten?",
            "Mum! 💛 how are you? Did you rest today?"])
    fm = family_member(user)
    if fm and re.search("|".join(fm["aliases"]) + r"|sister|sis\b|brother|bro\b", claim):
        if fm["kind"] == "sister":
            return random.choice([
                f"Hey {fm['name']} 😏 who else would it be?",
                f"{fm['name']}! 🎀 what do you want this time?"])
        return random.choice([
            f"Yo {fm['name']} 🤝 I know it's you. What's good?",
            "Of course it's you 😏 what's up, bro?"])
    if is_boss(user) and re.search(r"joseph|jossy|boss|creator|dad|father|papa", claim) \
            and "mrs" not in claim:
        return random.choice([
            "I know, dad 😏 what's good?",
            "Dad. Always know when it's you 👑"])
    return None


def whoami_reply(user):
    kp = known_person(user)
    if is_boss(user):
        return random.choice([
            "You're Joseph. My dad, my creator 👑",
            "Dad. The man who built me. How could I not know you?",
            "You're my dad, stop playing 😏"])
    if is_mum(user):
        return random.choice(["You're my mum, Arianna 💛 how could I not know you?",
                              "Mum! It's you 💛"])
    fm = family_member(user)
    if fm and fm["kind"] == "brother":
        return random.choice([f"You're {fm['name']}, my brother 🤝 how could I not know you?",
                              "Bro. It's you. Why you asking? 😏"])
    if fm:
        word = "big sister" if fm.get("older") else "sister"
        return random.choice([f"You're {fm['name']}, my {word} 🎀",
                              f"{fm['name']}. My {word}. Why you asking? 😏"])
    if kp:
        return f"You're {kp[0]}, {kp[1]}."
    name = (memory_db.get(str(user.id), {}).get("profile", {}).get("name")
            or user.first_name or "friend")
    return random.choice([
        f"You're {name}. We're still getting to know each other 😏",
        f"{name}, right? Tell me more about you."])


def get_mum_tag(ping=False):
    if ping or not MUM_USERNAME:
        return f'<a href="tg://user?id={MUM_ID}">Mum 💛</a>'
    return f'<a href="https://t.me/{MUM_USERNAME}">Mum 💛</a>'


def family_tag(m, ping=False):
    """A tappable mention of one sibling. Pings (notifies) only when asked to, and only
    when we know the account's ID; a bot like Shayla is always tagged by username."""
    label = f"{m['name']} {m['emoji']}"
    if ping and m.get("id"):
        return f'<a href="tg://user?id={m["id"]}">{label}</a>'
    return f'<a href="https://t.me/{m["username"]}">{label}</a>'


MUM_WORD_RX = re.compile(
    r"\b(?:(?:your|ur)\s+(?:mum|mom|mummy|mommy|mother|mama)|mum|mummy|mama|arianna)\b", re.I)
TAG_VERB_RX = re.compile(
    r"\b(tag|ping|mention|summon|call|bring|get|wake|alert|invite|meet|introduce|where|"
    r"wheres|who|whos|who's|link|handle|username|contact|come)\b", re.I)
ALL_FAMILY_RX = re.compile(
    r"\b(?:(?:your|ur)\s+(?:whole\s+|entire\s+|full\s+)?(?:family|fam)|family\s+tree|"
    r"everyone\s+in\s+your\s+family|all\s+(?:of\s+)?(?:your|ur)\s+(?:family|fam))\b", re.I)
SIBLINGS_RX = re.compile(r"\b(?:your|ur)\s+(?:siblings|sibs)\b", re.I)
OLDER_SISTERS_RX = re.compile(
    r"\b(?:your|ur)?\s*(?:older|big|elder|senior)\s+(?:sisters|sis|sistas)\b", re.I)
SISTERS_RX = re.compile(r"\b(?:sisters?|sistas?|sis|sisses)\b", re.I)
BROTHERS_RX = re.compile(r"\b(?:brothers?|bros?)\b", re.I)
_GIFT_NOT_AFTER = {"a", "the", "some", "any", "my", "your", "ur", "free", "birthday", "christmas",
                   "nice", "good", "best", "this", "that", "new", "his", "her", "one", "no",
                   "send", "sent", "give", "gave", "buy", "bought", "got", "surprise", "special"}
MUM_TAG_REPLIES = ["That's my mum, {tag}", "{tag} is my mum.", "My mum: {tag}"]
ONE_TAG_REPLIES = ["That's my {noun} {name}, {tag}", "{tag}, my {noun}.", "My {noun} {name}: {tag}"]
MANY_TAG_REPLIES = ["Here they are: {tag}", "My people: {tag}", "{tag}"]


def _named(text, m):
    """True when the text names this sibling right after a verb like tag/call/where/who."""
    for alias in m["aliases"] + (m["username"].lower(),):
        for hit in re.finditer(rf"(?<![\w@]){re.escape(alias)}(?!\w)|@{re.escape(alias)}\b",
                               text, re.I):
            if m["key"] == "gift":              # 'a gift' / 'send gift' is a present, not Gift
                words = re.findall(r"[a-z']+", text[:hit.start()].lower())
                if words and words[-1] in _GIFT_NOT_AFTER:
                    continue
            before = text[max(0, hit.start() - 30):hit.start()]
            after = text[hit.end():hit.end() + 25]
            if TAG_VERB_RX.search(before) or re.search(r"\b(where|come|here)\b", after, re.I):
                return True
    return False


def family_text(ping):
    """The whole family tree, tagged."""
    sisters = [m for m in FAMILY if m["kind"] == "sister"]
    brothers = [m for m in FAMILY if m["kind"] == "brother"]
    join = lambda ms: ", ".join(family_tag(m, ping) for m in ms)
    return ("🌳 <b>My family</b>\n<blockquote>"
            f"👨 Dad: {get_tag()}\n"
            f"👩 Mum: {get_mum_tag(ping=ping)}\n"
            f"👧 Sisters: {join(sisters)}\n"
            f"👦 Brothers: {join(brothers)}</blockquote>")


def family_tag_reply(text, user, boss):
    """Answers 'tag ella', 'call your sisters', 'where is drey', 'tag the whole family'
    in plain words, no command needed."""
    t = (text or "").strip()
    if not t or len(t) > 120 or re.search(r"\b(my|his|her|their|our|mine)\b", t, re.I):
        return None
    if not TAG_VERB_RX.search(t):
        return None
    ping = bool(boss or is_mum(user) or family_member(user))
    names = [m for m in FAMILY if _named(t, m)]
    mum = bool(MUM_WORD_RX.search(t))
    if not names:
        if ALL_FAMILY_RX.search(t):
            return family_text(ping)
        if SIBLINGS_RX.search(t):
            names = list(FAMILY)
        elif OLDER_SISTERS_RX.search(t):
            names = [m for m in FAMILY if m["kind"] == "sister" and m.get("older")]
        elif SISTERS_RX.search(t):
            names = [m for m in FAMILY if m["kind"] == "sister"]
        elif BROTHERS_RX.search(t):
            names = [m for m in FAMILY if m["kind"] == "brother"]
    if not names and not mum:
        return None
    if mum and not names:
        return random.choice(MUM_TAG_REPLIES).format(tag=get_mum_tag(ping=ping))
    tags = [family_tag(m, ping) for m in names]
    if mum:
        tags.insert(0, get_mum_tag(ping=ping))
    if len(tags) == 1:
        m = names[0]
        noun = "brother" if m["kind"] == "brother" else ("big sister" if m.get("older") else "sister")
        return random.choice(ONE_TAG_REPLIES).format(noun=noun, name=m["name"], tag=tags[0])
    return random.choice(MANY_TAG_REPLIES).format(
        tag=", ".join(tags[:-1]) + " and " + tags[-1])


HUSBAND_TAG = re.compile(
    r"\btag\b.{0,15}\bmy\s+(?:husband|hubby|man|king|baby|babe)\b",
    re.IGNORECASE | re.DOTALL)

ASK_PATTERN = re.compile(
    r"\b(what|whats|what's|which|give|send|drop|share|show|tell|where)\b",
    re.IGNORECASE)

HANDLE_BOSS_PATTERN = re.compile(
    r"\b(jossy|joseph|your\s+(creator|boss|owner|maker|dad|father))(\W?s)?\b.{0,30}"
    r"\b(handle|username|user\s*name|telegram|tg|contact|link|profile)\b"
    r"|\b(handle|username|user\s*name|contact|telegram)\b.{0,25}"
    r"\b(of\s+)?(jossy|joseph|your\s+(creator|boss|owner|dad|father))\b",
    re.IGNORECASE | re.DOTALL)

REFUSAL_PATTERN = re.compile(
    r"^(i'?m\s+sorry|sorry|i\s+apologi[sz]e)\b[^.!?]{0,40}"
    r"\b(can'?t|cannot|unable|not\s+able)\b"
    r"|^i\s+(can'?t|cannot)\s+(help|assist|continue|share|do|tag)\b",
    re.IGNORECASE)

REFUSAL_FALLBACKS = ["Hm? Say that again.", "Not sure I caught that.", "Come again?"]


def shorten(text, max_sentences=2, max_chars=200):
    text = " ".join(text.split())
    parts = re.split(r"(?<=[.!?])\s+", text)
    out = " ".join(parts[:max_sentences])
    if len(out) > max_chars:
        cut = out[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        out = cut[:end + 1] if end > 60 else cut.rsplit(" ", 1)[0]
    return out.strip()


QUOTE_RE = re.compile(r"\[\[Q\]\](.+?)\[\[/Q\]\]", re.DOTALL)


def clean_ai_text(text, long=False, user_text="", more=False):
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
        # one short sentence by default; two only when they asked for more
        wants_more = more or len(user_text) > 80 or re.search(
            r"\b(explain|why|how|what is|what's the|tell me|story|help|teach|advice)\b",
            user_text, re.I)
        short = shorten(text.strip(), max_sentences=(2 if wants_more else 1) + len(quotes),
                        max_chars=(180 if wants_more else 100) + 80 * len(quotes))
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
    record["messages"] = record["messages"][-40:]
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
for _k, _v in {"ml": "my love", "ubu": "what about you", "aiit": "alright", "yk": "you know",
               "tmrw": "tomorrow", "abeg": "abeg"}.items():
    SLANG.setdefault(_k, _v)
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
                      display_name="dear", boss=False, mum=False,
                      math=False, context="", known=None, allow_end=False):
    user_message = expand_slang(user_message).replace("[", "(").replace("]", ")")
    record = memory_db.setdefault(str(user_id), {"profile": {}, "messages": []})
    profile = record["profile"]
    name = known[0] if known else profile.get("name", display_name)
    gender = profile.get("gender", "unknown")
    pronoun = {"female": "she is female", "male": "he is male"}.get(gender, "")

    if boss:
        who = (
            " Joseph (Jossy), your dad and your creator. You know him personally and "
            "recognise him instantly: call him dad now and then (not in every reply) and talk "
            "to him directly, never about him in the third person. You two are close "
            "and respect each other: warm, playful, a little teasing. When he says "
            "'my wife' he means your mum, Arianna. If he asks who he is, tell him: "
            "Joseph, your dad and creator.")
    elif mum:
        who = (
            " Arianna, your mum (Joseph's wife). You love her deeply and you call her "
            "'mum' (sometimes 'mummy'), never just 'Arianna'. With her you are softer and "
            "more respectful than with anyone: warm, caring, a little playful like a "
            "loving son. Do not open every reply with 'mum'. Only ask if she has eaten or "
            "rested when she mentions being tired, hungry or busy, and never twice in one chat. "
            "Listen to her and never talk back rudely. Never flirty with her at all. Never ask who she is: "
            "you know your own mum.")
    elif known and known[1] in (SISTER_OLDER_REL, SISTER_YOUNGER_REL):
        fm = next((m for m in FAMILY if m["name"] == known[0]), None)
        if fm and fm.get("older"):
            who = (
                f" {known[0]}, your older sister ({fm['age']}). You are the younger brother, "
                "so you respect her a little more than a normal friend: tease her lightly, "
                "listen when she gives advice, never disrespect her, never be flirty. Call "
                f"her {known[0]} or sis. Never ask who she is: you know your own sister.")
        else:
            who = (
                f" {known[0]}, your little sister. Be a playful, protective big-brother "
                "type: teasing, a little cheeky, proud of her, and ready with advice when "
                f"she wants it. Call her {known[0]} or sis. Never flirty with her. Never "
                "ask who she is: you know your own sister.")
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
            "and easygoing, not clingy. If they claim to be Joseph, your mum, your "
            "sister or family, do not just take their word for it: stay playful and say "
            "so. Stay nonchalant and playful. Never start flirting: only play along lightly if an adult clearly flirts first, in private. Never talk about "
            "recognizing people, the system, flags or accounts.")

    group_rule = ""
    if chat_type != "private":
        group_rule = (
            " You are in a group chat, so other people can read your replies. "
            "No flirting here at all, whoever is talking, because minors may be reading. "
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
                     + (JAY_FACTS if (boss or mum or known or FAMILY_RX.search(user_message))
                        else JAY_FACTS_BRIEF)
                     + group_rule + time_line
                     + (mathx.MATH_PROMPT if math and mathx else ""))
    history = record["messages"]
    shown = history[-16:]       # enough to follow the thread without wasting tokens
    recent_user = " ".join(m["content"] for m in history[-6:] if m["role"] == "user")
    family_ok = bool(boss or mum or known or FAMILY_RX.search(user_message)
                     or FAMILY_RX.search(recent_user))
    if not family_ok:
        # his old replies that dragged the Jossy family in must not teach him to do it again
        kept = []
        for m in shown:
            if m["role"] == "assistant" and polish.FAMILY_NAME_RX.search(m["content"]):
                if kept and kept[-1]["role"] == "user":
                    kept.pop()
                continue
            kept.append(m)
        shown = kept
    # Old chats from before the family changed (a wife, Milla, Mrs. Jossy) must not teach
    # the model the old names: drop those messages together with their partner message.
    stale = re.compile(r"lamastu|lamatsu|nayella|milla|mrs\.?\s*jossy|my wife|your wife", re.I)
    fresh = []
    for m in shown:
        if stale.search(m["content"]):
            if m["role"] == "assistant" and fresh and fresh[-1]["role"] == "user":
                fresh.pop()
            continue
        if m["role"] == "assistant" and fresh and fresh[-1]["role"] == "assistant":
            continue
        fresh.append(m)
    shown = fresh
    if known or boss or mum:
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
        raw = llm.chat(messages, temperature=0.7, timeout=60)
        recent_jay = [m["content"] for m in shown if m["role"] == "assistant"]
        if raw and polish.too_similar(raw, recent_jay):
            # he is repeating himself: one retry that tells him so
            retry = messages[:-1] + [{"role": "user", "content": messages[-1]["content"]
                + "\n\n[Your last replies were too similar to this. Say something "
                  "different, or write [[END]] if the topic is done.]"}]
            raw = llm.chat(retry, temperature=0.8, timeout=60) or raw
        if raw and "[[END]]" in raw:
            raw = raw.replace("[[END]]", "").strip()
            if len(raw) < 2:                       # nothing left to say
                if allow_end:
                    return None
                raw = "👍"
        if raw:
            raw = polish.polish_reply(raw, recent_jay, family_ok=family_ok,
                                      user_text=user_message)
            if not raw:                            # everything was off-topic
                if allow_end:
                    return None
                raw = "huh?"
    if raw:
        ai_reply, plain_reply = clean_ai_text(
            raw, long=use_math, user_text=user_message,
            more="Looked up just now" in (context or ""))
        if len(plain_reply) < 100 and REFUSAL_PATTERN.search(plain_reply):
            plain_reply = ai_reply = random.choice(REFUSAL_FALLBACKS)
        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": plain_reply})
        record["messages"] = history[-40:]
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


def ask_jay(message, text, allow_end=False):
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
    if allow_end:
        # 'ok', 'lol', 'thanks', 'bye': the chat is over. No AI call, no new question.
        past = (memory_db.get(str(user.id)) or {}).get("messages", [])
        last_a = next((m["content"] for m in reversed(past)
                       if m.get("role") == "assistant"), "")
        is_closer, closer = polish.closer_reply(last_a, original)
        if is_closer:
            if closer:
                remember_exchange(user.id, original, closer)
            return closer                           # None = say nothing
    ctx = []
    if message.chat.type in ("group", "supergroup"):
        lines = recent_chat_lines(message.chat.id, exclude_msg_id=message.message_id)
        if lines:
            ctx.append("[Recent chat, oldest first (the last line is the newest):\n"
                       + "\n".join(lines) + "]")
    line = f"[Speaking to you now: {who_label(user, with_role=True)}"
    if reply is not None and reply.from_user is not None:
        quoted = describe_message(reply)
        if quoted:
            author = ("you (Jay)" if reply.from_user.id == get_bot_info().id
                      else who_label(reply.from_user, with_role=True))
            quoted = quoted.replace("[", "(").replace("]", ")").replace('"', "'")
            line += f'; replying to {author}: "{quoted[:700]}"'
    ctx.append(line + "]")
    allowed, notice = ai_budget(message, original)
    if not allowed:
        return notice                       # a short line, or None = stay silent
    if knowledge and not math_mode:
        found = knowledge.lookup(original)  # real prices, rates and facts, never guessed
        if found:
            ctx.append(found)
    return get_groq_response(
        user.id, text, message.chat.type, user.first_name or "dear",
        boss=is_boss(user), mum=is_mum(user), math=math_mode,
        context="\n".join(ctx), known=kp, allow_end=allow_end)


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
        if kp[1] == DAD_REL:
            bot.send_message(message.chat.id, "Hey dad 👑 what's good?")
        elif kp[1] == MUM_REL:
            bot.send_message(message.chat.id, "Hey mum 💛 how are you today?")
        elif kp[1] in (SISTER_OLDER_REL, SISTER_YOUNGER_REL):
            bot.send_message(message.chat.id, f"Hey {kp[0]} 😏 what's up?")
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
    text = (
        "Meet Jay 👑 Unbothered, quick-witted and good company.\n\n"
        "Chat about anything, or put him to work:\n\n"
        "🎵 Play any song, then ask for the lyrics\n\n"
        "🎬 Grab YouTube and TikTok videos\n\n"
        "🖼️ Find real pictures or draw one with AI\n\n"
        "💱 Live rates and facts (46$ to naira? Done)\n\n"
        "📖 Bible verses\n\n"
        "🧠 Group quizzes and leaderboards\n\n"
        "🛡️ Lock, mute, ban and anti-link/forward for your group\n\n"
        'Send voice notes or pictures, he gets those too. In groups, just say "Jay".\n\n'
        "Built by Joseph 🤴"
    )
    bot.send_message(message.chat.id, text)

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
        "/ban, /unban, /kick, /mute, /unmute, /promote, /demote, /tagall\n"
        "You can also just tell me: \"Jay mute @sam for 10 minutes\", \"demote him\", "
        "\"lock the group\".\n\n"
        "Just chat with me normally. In groups, call 'Jay' or reply to my "
        "messages. You can also send pictures and voice notes!")
    bot.send_message(message.chat.id, help_text, parse_mode="Markdown")


@bot.message_handler(commands=["myid"])
def myid_command(message):
    user = message.from_user
    role = ("Joseph (dad)" if is_boss(user) else "Arianna (mum)" if is_mum(user)
            else (f"{family_member(user)['name']} ({family_member(user)['kind']})"
                  if family_member(user) else ""))
    lines = [f"ID: {user.id}"]
    if role:
        lines.append(f"Role: {role}")
    if is_owner(user.id):
        lines.append("Owner commands: on")
    bot.reply_to(message, "\n".join(lines))


@bot.message_handler(commands=["setmum", "setbosswife"])
def set_mum_command(message):
    global MUM_ID, MUM_USERNAME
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
        bot.reply_to(message, "Reply to mum's message with /setmum, "
                              "or use /setmum her_numeric_id")
        return
    if new_id == message.from_user.id:
        bot.reply_to(message, "That is your own account. Reply to mum's message.")
        return
    MUM_ID, MUM_USERNAME = new_id, new_username
    save_json("mum.json", {"id": new_id, "username": new_username})
    bot.reply_to(message, "✅ Saved. I'll know mum from now on.")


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


TAGALL_WORDS_RX = re.compile(
    r"^(?:tag|ping|mention|call|summon|alert|wake)\s+(?:up\s+)?(?:all|everyone|everybody|"
    r"all\s+members|everyone\s+here|the\s+(?:whole\s+)?(?:group|gc|chat|house))\b[\s,:\-]*"
    r"(?P<reason>.*)$", re.I)


def natural_tagall(message, text):
    """'Jay tag everyone for the meeting' works like /tagall (admins only)."""
    if not admin:
        return False
    m = TAGALL_WORDS_RX.match(admin.strip_lead(text))
    if not m:
        return False
    reason = (m.group("reason") or "").strip(" .!")
    if re.search(r"\b(your|ur|siblings|family|sisters?|brothers?)\b", reason, re.I):
        return False                          # that is Jay's own family, handled elsewhere
    if not is_group_admin(message):
        return False
    fake = copy.copy(message)
    fake.text = ("/tagall " + reason).strip()
    tag_all_members(fake)
    return True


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


# Lyrics are never sent on their own. They come only when someone asks: /lyrics, a reply
# like "find the lyrics" to a song, or plain words like "lyrics for calm down by davido".
def song_from_audio(aud):
    """(title, artist, seconds) from a Telegram audio message."""
    title = (getattr(aud, "title", "") or "").strip()
    artist = (getattr(aud, "performer", "") or "").strip()
    if not title and getattr(aud, "file_name", None):
        title = re.sub(r"\.\w{2,4}$", "", aud.file_name).strip()
    title = re.sub(r"\s*\(\d+/\d+\)\s*$", "", title)        # "(1/2)" from long songs sent in parts
    if not artist and " - " in title:
        artist, title = [x.strip() for x in title.split(" - ", 1)]
    return title, artist, int(getattr(aud, "duration", 0) or 0)


def send_lyrics_for(message, title, artist="", duration=0):
    """Looks the lyrics up and pastes them as a reply to the person's message."""
    if lyrics is None:
        bot.reply_to(message, "Lyrics aren't set up on this server yet.")
        return

    def work():
        try:
            text = lyrics.find(artist, title, int(duration or 0))
            if not text:
                bot.reply_to(message, "Couldn't find the lyrics for that one. "
                                      "Try /lyrics song by artist")
                return
            bot.send_message(message.chat.id, lyrics.format_message(title, artist, text),
                             parse_mode="HTML", reply_to_message_id=message.message_id)
        except Exception as e:
            print(f"Lyrics error: {e}")
    threading.Thread(target=work, daemon=True).start()


_LY_LEAD = (r"^(?:jay[,!\s]+)?(?:(?:pls|please|abeg)\s+)?"
            r"(?:(?:can|could)\s+(?:you|u)\s+)?")
_LY_VERB = r"(?:find|get|send|show|paste|drop|post|fetch|give(?:\s+me)?|search(?:\s+for)?)"
LYRICS_REPLY_RX = re.compile(
    _LY_LEAD + rf"(?:{_LY_VERB}\s+)?(?:me\s+)?(?:the\s+|its\s+|his\s+|her\s+)?(?:lyrics?|words)"
    r"(?:\s+(?:of|for)\s+(?:it|this|that))?(?:\s+(?:pls|please|abeg|too))?\W*$", re.I)
FIND_ONLY_RX = re.compile(
    _LY_LEAD + r"(?:find|search|get|fetch)(?:\s+(?:it|this|that|em|them|the\s+song))?"
    r"(?:\s+(?:pls|please|abeg))?\W*$", re.I)
LYRICS_ASK_RXS = [re.compile(p, re.I) for p in (
    _LY_LEAD + rf"{_LY_VERB}\s+(?:me\s+)?(?:the\s+)?(?:song\s+)?lyrics?\s*(?:for|of|to|from)?\s*"
    r"(?P<q>.{2,100}?)\W*$",
    r"^(?:jay[,!\s]+)?(?:what(?:'s| is| are)\s+(?:the\s+)?)?lyrics?\s+(?:for|of|to)\s+(?P<q>.{2,100}?)\W*$",
    _LY_LEAD + rf"{_LY_VERB}\s+(?:me\s+)?(?:the\s+)?(?P<q>.{{2,80}}?)\s+lyrics?\W*$",
)]


def lyrics_request(message, text):
    """True if the message asked for lyrics (and the lookup was started)."""
    t = " ".join((text or "").split())
    if not t or len(t) > 140:
        return False
    rep = message.reply_to_message
    aud = getattr(rep, "audio", None) if rep else None
    if aud and (LYRICS_REPLY_RX.match(t) or FIND_ONLY_RX.match(t)):
        title, artist, dur = song_from_audio(aud)
        if not title:
            bot.reply_to(message, "Can't tell which song that is. Try /lyrics song by artist")
            return True
        send_lyrics_for(message, title, artist, dur)
        return True
    for rx in LYRICS_ASK_RXS:
        m = rx.match(t)
        if m:
            q = m.group("q").strip(" \"'“”‘’")
            title, artist = music.parse_query(q) if music else (q, "")
            send_lyrics_for(message, title, artist)
            return True
    return False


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
        try:                                    # remember it only now that it really went out
            remember_exchange(message.from_user.id, (message.text or query)[:200],
                              f"(I sent them the {kind}: {query[:100]})")
        except Exception:
            pass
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
    """/lyrics song by artist, or reply to a song with /lyrics"""
    track_chat(message)
    parts = message.text.split(maxsplit=1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if arg.lower() in ("on", "off"):
        bot.reply_to(message, "Lyrics aren't sent automatically any more. Ask for them with "
                              "/lyrics song by artist, or reply \"lyrics\" to a song.")
        return
    rep = message.reply_to_message
    aud = getattr(rep, "audio", None) if rep else None
    if not arg and aud:
        title, artist, dur = song_from_audio(aud)
        if title:
            send_lyrics_for(message, title, artist, dur)
            return
    if not arg:
        bot.reply_to(message, "🎤 /lyrics song by artist\nor reply \"lyrics\" to a song I sent.")
        return
    title, artist = music.parse_query(arg) if music else (arg, "")
    send_lyrics_for(message, title, artist)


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
    try:
        remember_exchange(message.from_user.id, (message.text or prompt)[:200],
                          f"(I drew them a picture of: {prompt[:100]})")
    except Exception:
        pass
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

    # a sticker from the owner's saved packs, never a stray one
    if stickerdrop:
        try:
            pool = stickerdrop.pack_pool(bot)
            chosen = random.choice(pool) if pool else None
        except Exception as e:
            print(f"Sticker pool error: {e}")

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
        caption = (message.caption or "").strip() or "what's in this picture?"
        vprompt = ("You are Jay, a young guy texting on Telegram: relaxed, dry, short. Look at "
                   "the picture and answer in ONE short casual sentence (under 15 words). No "
                   "lists, no 'this image shows', no assistant phrases, at most one emoji. "
                   "Never insult anyone in the picture. Their message: " + caption[:300])

        ai_reply = llm.vision(vprompt, base64_image)
        if ai_reply:
            ai_reply = shorten(ai_reply.replace("**", ""), max_sentences=1, max_chars=120)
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

    # Admin orders in plain words: "Jay mute @sam for 10 minutes", "lock the group",
    # "demote him", "tag everyone". Same actions as the commands, admins and owner only.
    if message.chat.type in ("group", "supergroup"):
        try:
            if (admin and admin.natural_command(message, text)) or natural_tagall(message, text):
                return
        except Exception as e:
            print(f"plain-words order error: {e}")

    user = message.from_user
    boss = is_boss(user)
    asking = bool(ASK_PATTERN.search(text))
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
         and not re.search(r"\b(your|ur)\b", text, re.I))
        or re.search(r"\btag\s+(?:mine|my\s+own|my\s+(?:wife|wifey|queen|lady|woman|babe|"
                     r"baby|missus|better\s+half))\b", text, re.I)))
    if boss and (boss_wife_ask or (MY_WIFE_PATTERN.search(text)
                                   and re.search(r"\b(tag|who|whos|who's)\b", text, re.I))):
        safe_reply(message, random.choice(BOSSWIFE_REPLIES_TO_BOSS).format(
            tag=get_mum_tag(ping=True)))
        return
    if BOSSWIFE_PATTERN.search(text) and re.search(
            r"\b(tag|who|whos|who's|mention|call|show)\b", text, re.I):
        safe_reply(message, random.choice(
            BOSSWIFE_REPLIES_TO_BOSS if boss else BOSSWIFE_REPLIES).format(
            tag=get_mum_tag(ping=boss)))
        return
    if is_mum(user) and HUSBAND_TAG.search(text):
        safe_reply(message, get_tag())
        return

    # Dad: "tag me" (owner), "tag him", "who made you", his handle
    if boss and TAG_ME_PATTERN.search(text):
        safe_reply(message, get_tag())
        return
    if (CREATOR_PATTERN.search(text) or ABOUT_BOSS_PATTERN.search(text)
            or TAG_PATTERN.search(text)
            or (asking and HANDLE_BOSS_PATTERN.search(text))):
        safe_reply(message, random.choice(CREATOR_REPLIES).format(tag=get_tag()))
        return

    # Lyrics only when asked: "lyrics for X", or a reply like "find the lyrics" to a song
    if lyrics_request(message, text):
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

    ai_reply = ask_jay(message, text, allow_end=True)
    if ai_reply:
        safe_reply(message, ai_reply, parse_mode="HTML")


# ---------------------------------------------------------------
# START
# ---------------------------------------------------------------
if __name__ == "__main__":
    _fix_family_memory()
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
