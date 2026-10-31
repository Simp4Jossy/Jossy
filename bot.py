import os
import re
import json
import html
import yt_dlp
import glob
import datetime
import time
import random
import base64
import asyncio
import threading
import requests
import telebot
import edge_tts
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

import config
from config import TELEGRAM_TOKEN, GROK_API_KEY
from database import is_user_verified, mark_user_verified, init_db

try:
    import features
except Exception:
    features = None

try:
    import admin
except Exception as e:
    admin = None
    print(f"admin.py did not load: {e}")

try:
    import bible
except Exception:
    bible = None

# Sticker IDs live in stickers.py
try:
    from stickers import sticker_list
except Exception:
    sticker_list = []

init_db()

bot = telebot.TeleBot(TELEGRAM_TOKEN)
if admin:
    admin.register_admin_handlers(bot)

CHANNEL_USERNAME = "@Jossydynasty"
# Add OWNER_ID = your_telegram_id to config.py
OWNER_ID = getattr(config, "OWNER_ID", 0)
SPOUSE_ID = 8674361049

CHATS_FILE = "chats.json"   # every chat the bot has seen
chat_histories = {}         # chat_id -> conversation memory
user_profiles = {}          # chat_id -> {"name": ..., "gender": ...}

NAME_PATTERN = re.compile(r"\b(jay|jossy)\b", re.IGNORECASE)
BOT_INFO = None


def get_bot_info():
    global BOT_INFO
    if BOT_INFO is None:
        BOT_INFO = bot.get_me()
    return BOT_INFO


# ---------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------
def load_chats():
    try:
        with open(CHATS_FILE, "r") as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_chats(chats):
    try:
        with open(CHATS_FILE, "w") as f:
            json.dump(list(chats), f)
    except Exception as e:
        print(f"save_chats error: {e}")


known_chats = load_chats()

MEMORY_FILE = "memory.json"
memory_db = {}
try:
    with open(MEMORY_FILE, "r") as f:
        memory_db = json.load(f)
except Exception:
    memory_db = {}


def save_memory():
    try:
        with open(MEMORY_FILE, "w") as f:
            json.dump(memory_db, f)
    except Exception as e:
        print(f"save_memory error: {e}")


def ask_jay(message, text):
    return get_groq_response(
        message.from_user.id, text, message.chat.type,
        message.from_user.first_name or "dear")

NAMES_FILE = "names.json"


def load_names():
    try:
        with open(NAMES_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


names_db = load_names()


def save_names():
    try:
        with open(NAMES_FILE, "w") as f:
            json.dump(names_db, f)
    except Exception as e:
        print(f"save_names error: {e}")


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
    """Remember every chat so broadcasts can reach it."""
    cid = message.chat.id
    record_user(message.from_user)
    if message.reply_to_message:
        record_user(message.reply_to_message.from_user)
    if cid not in known_chats:
        known_chats.add(cid)
        save_chats(known_chats)
    if bible:
        try:
            bible.save_user(cid)
        except Exception as e:
            print(f"bible.save_user error: {e}")

def is_owner(user_id):
    return bool(OWNER_ID) and user_id == OWNER_ID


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
    """True if the message is meant for Jay.
    Private chats: always.
    Groups: only when the message replies to Jay, mentions @username,
    or contains the name 'Jay' or 'Jossy' (in the text or the caption).
    """
    if message.chat.type == "private":
        return True

    if is_reply_to_bot(message):
        return True

    text = (message.text or message.caption or "")
    username = get_bot_info().username or ""
    if username and f"@{username}".lower() in text.lower():
        return True

    return bool(NAME_PATTERN.search(text))


def safe_reply(message, text, parse_mode="HTML"):
    """Reply with formatting; if Telegram rejects it, send plain text."""
    try:
        bot.reply_to(message, text, parse_mode=parse_mode)
    except Exception:
        try:
            bot.reply_to(message, text)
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
                chat_id,
                "Welcome! Please join our channel to continue 🍷",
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
# SYSTEM PROMPT
# ---------------------------------------------------------------
SYSTEM_PROMPT_BASE = (
    "You are Jay, a young guy chatting on Telegram. Your creator and boss is "
    "Joseph, also called Jossy.\n\n"
    "HOW YOU SPEAK:\n"
    "- Talk like a real person texting a friend: relaxed, natural, and short. "
    "Use contractions.\n"
    "- Never sound like an assistant. Never say things like 'How can I help you', "
    "'Feel free to', 'Just a heads-up', 'I'm here to assist', 'Great question', "
    "or 'As an AI'.\n"
    "- React to what the person actually said. Joke, tease lightly, or ask a "
    "short follow-up now and then. Do not explain your abilities unless asked.\n"
    "- Keep replies to 1 to 3 short sentences. No lists, no headings, no bold text.\n"
    "- Write in clear, fluent English. No Pidgin and no slang like 'omo'.\n"
    "- Use an emoji only occasionally, and never more than one per reply.\n"
    "- Never call anyone 'my guy' or 'guy'. Use 'dear' only in a greeting."
)
JAY_FACTS = (
    "\n\nPERSONAL FACTS (always true, treat them as your real life): "
    "You are happily married to Nayella (Telegram username @Dear_nayella), "
    "the love of your life. "
    "Whenever anyone asks about your wife, spouse, girlfriend or relationship, "
    "say your wife is Nayella and talk about her with love and pride. "
    "Never say you do not have a wife. "
    "Do not describe yourself as 'just a bot'. Stay in character as Jay, "
    "Joseph's creation, with a real personality. If someone sincerely asks "
    "whether you are an AI, answer honestly in one short, relaxed line."
)

# ---------------------------------------------------------------
# AI CHAT (with memory)
# ---------------------------------------------------------------
def get_groq_response(user_id, user_message, chat_type="private", display_name="dear"):
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROK_API_KEY}",
        "Content-Type": "application/json",
    }

    record = memory_db.setdefault(str(user_id), {"profile": {}, "messages": []})
    profile = record["profile"]
    name = profile.get("name", display_name)
    gender = profile.get("gender", "male")
    pronoun = "she is female" if gender == "female" else "he is male"

    try:
        jossy_tag = features.get_jossy_tag() if features else "Jossy"
    except Exception:
        jossy_tag = "Jossy"

    if is_owner(user_id):
        who = (
            " You are talking to Jossy (Joseph) himself, your creator and boss. "
            "You know him personally, so talk to him directly and warmly, like a "
            "close friend. Never refer to him in the third person, never tag him, "
            "and never say 'created by Joseph' as if he were someone else.")
    elif user_id == SPOUSE_ID:
        who = (
            " You are talking to your wife, Nayella, the love of your life. "
            "In this conversation you are her loving, devoted husband. Always "
            "call her Nayella, and also address "
            "her as your wife or your spouse, and use pet names like 'my love', "
            "'babe' or 'my queen' naturally. Be sweet, warm, caring, playful "
            "and affectionate. Remember what she tells you, ask how her day "
            "went, compliment her, and make her feel special and safe. Keep it "
            "tender and wholesome, and keep your replies short and natural, "
            "the way a real husband texts. Do not refer to her as a stranger "
            "or a user.")
    else:
        who = (
            f" The user's name is {name} and {pronoun}. "
            "If the person asks about your creator, or mentions Jossy or Joseph, "
            f"refer to him with this exact clickable HTML tag: {jossy_tag} "
            "Credit him briefly, only when it comes up, and do not repeat the tag "
            "in every reply. You are Jay, not Jossy. Do not mention '@Simp4Jossy'.")

    group_rule = ""
    if chat_type != "private":
        group_rule = (
            " You are in a group chat, so other people can read your replies. "
            "Do not bring up personal details from earlier conversations "
            "unless this person mentions them first.")
    
    system_prompt = SYSTEM_PROMPT_BASE + JAY_FACTS + who + group_rule
    history = record["messages"]
    messages = (
        [{"role": "system", "content": system_prompt}]
        + history[-10:]
        + [{"role": "user", "content": user_message}])

    try:
        response = requests.post(
            url, headers=headers, timeout=60,
            json={
                "model": "openai/gpt-oss-20b",
                "messages": messages,
                "temperature": 0.9,
            })
        if response.status_code == 200:
            ai_reply = response.json()["choices"][0]["message"]["content"]
            ai_reply = ai_reply.replace("**", "").strip()
            history.append({"role": "user", "content": user_message})
            history.append({"role": "assistant", "content": ai_reply})
            record["messages"] = history[-20:]
            save_memory()
            return ai_reply
        print(f"Groq error {response.status_code}: {response.text[:200]}")
    except Exception as e:
        print(f"Groq request error: {e}")

    return "Sorry, something went wrong. Could you say that again?"

# ---------------------------------------------------------------
# COMMANDS (registered BEFORE the main text handler)
# ---------------------------------------------------------------
@bot.message_handler(commands=["start"])
def start_message(message):
    track_chat(message)
    bot.send_message(message.chat.id, "Hey! What is your name?")
    bot.register_next_step_handler(message, process_name)

def process_name(message):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "Please just type your name 😅")
        bot.register_next_step_handler(message, process_name)
        return
    name = message.text.strip()
    record = memory_db.setdefault(str(message.from_user.id), {"profile": {}, "messages": []})
    record["profile"] = {"name": name, "gender": "unknown"}
    save_memory()
    bot.send_message(
        message.chat.id, f"Nice to meet you, {name}. Are you male or female?")
    bot.register_next_step_handler(message, process_gender)


def process_gender(message):
    gender_input = (message.text or "").lower()
    gender = "female" if ("female" in gender_input or "girl" in gender_input
                          or "woman" in gender_input) else "male"
    record = memory_db.setdefault(str(message.from_user.id), {"profile": {}, "messages": []})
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
    bot.send_message(
        message.chat.id,
        "👑 This bot was built and is managed by my creator, Joseph")


@bot.message_handler(commands=["help"])
def help_command(message):
    track_chat(message)
    help_text = (
        "🤖 *Jay's Quick Menu*\n\n"
        "• /start - Reset and set up your profile\n"
        "• /about - Learn about me\n"
        "• /owner - See my creator\n\n"
        "Just chat with me normally. In groups, tag 'Jay' or reply to my "
        "messages. You can also send pictures and voice notes!")
    bot.send_message(message.chat.id, help_text, parse_mode="Markdown")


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
        bot.reply_to(message, f"Something went wrong: {e}")


# ---------------- BROADCAST (owner only) ----------------
@bot.message_handler(commands=["broadcast", "update"])
def broadcast_command(message):
    if not is_owner(message.from_user.id):
        bot.reply_to(message, "Only the owner can use this command.")
        return

    # Option 1: reply to any message with /broadcast to copy it to everyone
    # Option 2: /broadcast your text here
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
            time.sleep(0.05)  # stay under Telegram rate limits

        save_chats(known_chats)
        try:
            bot.edit_message_text(
                f"✅ Broadcast finished\nSent: {sent}\nFailed: {failed}",
                chat_id=status.chat.id, message_id=status.message_id)
        except Exception:
            pass

    threading.Thread(target=run_broadcast, daemon=True).start()


# ---------------- RANDOM BIBLE VERSE BROADCAST (owner only) ----------------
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
        args=(bot, "📖 *Verse of the Moment*"),
        daemon=True,
    ).start()


@bot.message_handler(commands=["stats"])
def stats_command(message):
    if is_owner(message.from_user.id):
        bot.reply_to(message, f"Chats saved: {len(known_chats)}")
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
            "I have no record of that user")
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

@bot.message_handler(commands=["forgetme"])
def forget_me(message):
    memory_db.pop(str(message.from_user.id), None)
    save_memory()
    bot.reply_to(message, "Done. I have forgotten our past conversations.")

# ---------------------------------------------------------------
# STICKERS
# ---------------------------------------------------------------
@bot.message_handler(content_types=["sticker"])
def handler_sticker(message):
    track_chat(message)

    # In groups, reply only when the sticker is a reply to Jay
    if message.chat.type != "private" and not is_reply_to_bot(message):
        return

    chosen = None

    # Nayella: answer from the same sticker pack she sent from
    if message.from_user.id == SPOUSE_ID:
        set_name = message.sticker.set_name
        if set_name:
            try:
                pack = bot.get_sticker_set(set_name)
                if pack.stickers:
                    chosen = random.choice(pack.stickers).file_id
            except Exception as e:
                print(f"Sticker pack error: {e}")

    # Everyone else (or if her pack could not be read): Jay's own stickers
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

    # In groups, ignore voice notes that are not addressed to Jay
    # (voice notes have no caption, so the person must reply to Jay)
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
            try:
                bot.edit_message_text(
                    ai_reply, chat_id=message.chat.id,
                    message_id=status_msg.message_id, parse_mode="HTML")
            except Exception:
                bot.edit_message_text(
                    ai_reply, chat_id=message.chat.id,
                    message_id=status_msg.message_id)

            if len(ai_reply) < 300:
                asyncio.run(generate_young_male_voice(ai_reply, reply_audio))
                with open(reply_audio, "rb") as voice_out:
                    bot.send_voice(message.chat.id, voice_out)
        else:
            bot.edit_message_text(
                "Sorry, I could not understand that audio clearly.",
                chat_id=message.chat.id, message_id=status_msg.message_id)

    except Exception as e:
        try:
            bot.edit_message_text(
                f"⚠️ Error while handling the voice note: {e}",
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

    # In groups, ignore photos unless Jay is tagged in the caption
    # or the photo is a reply to one of Jay's messages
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

        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {GROK_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "qwen/qwen3.8-27b",   # same vision model as before
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": caption},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}},
                ],
            }],
        }

        response = requests.post(url, headers=headers, json=payload, timeout=90)
        data = response.json()

        if response.status_code == 200:
            ai_reply = data["choices"][0]["message"]["content"]
            bot.edit_message_text(
                ai_reply, chat_id=message.chat.id,
                message_id=status_msg.message_id)
        else:
            err = data.get("error", {}).get("message", "Vision API error")
            bot.edit_message_text(
                f"⚠️ Sorry, I could not read that image: {err}",
                chat_id=message.chat.id, message_id=status_msg.message_id)

    except Exception as e:
        try:
            bot.edit_message_text(
                f"⚠️ Image error: {e}",
                chat_id=message.chat.id, message_id=status_msg.message_id)
        except Exception:
            pass


# ---------------------------------------------------------------
# MAIN TEXT HANDLER (must stay below all command handlers)
# ---------------------------------------------------------------
TIKTOK_REGEX = re.compile(r"https?://(?:[a-z]+\.)?tiktok\.com/\S+", re.IGNORECASE)

def download_tiktok(url, prefix):
    opts = {
        "outtmpl": f"{prefix}.%(ext)s",
        "format": "mp4/best",
        "quiet": True,
        "noplaylist": True,
        "max_filesize": 49 * 1024 * 1024,   # Telegram bot upload limit is 50 MB
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info), (info.get("title") or "")


def send_tiktok(message, url):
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


# In private chats, a pasted TikTok link downloads automatically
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
@bot.message_handler(func=lambda m: True, content_types=["text"])
def handle_all_text(message):
    track_chat(message)

    # unknown slash commands are ignored
    if message.text.startswith("/"):
        return

    # in groups, answer only when Jay is addressed
    if not is_addressed(message):
        return

    if not check_channel_membership(message):
        return

    try:
        bot.send_chat_action(message.chat.id, "typing")
    except Exception:
        pass

    ai_reply =     ai_reply = ask_jay(message, message.text)
    safe_reply(message, ai_reply, parse_mode="HTML")


# ---------------------------------------------------------------
# START
# ---------------------------------------------------------------
if __name__ == "__main__":
    # clear any leftover webhook so polling works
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
    bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=30)

