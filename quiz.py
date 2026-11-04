"""Quiz mode for Jay: timed polls, difficulty levels, scoreboard and leaderboards.

Commands: /quiz  /stopquiz  /leaderboard  (/leaderboard global)
"""
import json
import time
import html
import random
import threading
import urllib.parse
import requests
from telebot import types

POLL_SECONDS = 15        # time to answer each question (shows as a timer on the poll)
PAUSE_BETWEEN = 3        # seconds between questions
STATS_FILE = "quiz_stats.json"

CATEGORIES = {
    "general": {"label": "🌍 General Knowledge", "topic": "general knowledge", "otdb": 9},
    "history": {"label": "📜 History", "topic": "world history", "otdb": 23},
    "science": {"label": "🔬 Science", "topic": "science and nature", "otdb": 17},
    "art": {"label": "🎨 Art History",
            "topic": "art history (artists, movements, famous works, museums)",
            "otdb": 25, "ai_first": True},
    "geo": {"label": "🗺️ Geography",
            "topic": "geography (countries, capitals, rivers, mountains, landmarks)",
            "otdb": 22},
    "web3": {"label": "⛓️ Web3",
             "topic": "Web3, blockchain, cryptocurrency, NFTs, DeFi and Ethereum",
             "otdb": None},
}
DIFFICULTIES = {"easy": ("🟢 Easy", 1.0), "medium": ("🟡 Medium", 1.5),
                "hard": ("🔴 Hard", 2.0)}
COUNTS = (10, 15, 20)

# Used only if the online sources fail for Web3
WEB3_BANK = [
    ("easy", "Who is credited as the creator of Bitcoin?", "Satoshi Nakamoto",
     ["Vitalik Buterin", "Charlie Lee", "Elon Musk"]),
    ("easy", "What does NFT stand for?", "Non-Fungible Token",
     ["New Financial Transfer", "Network File Transfer", "Native Fungible Token"]),
    ("easy", "Ether (ETH) is the native currency of which blockchain?", "Ethereum",
     ["Bitcoin", "Solana", "Litecoin"]),
    ("easy", "What is the smallest unit of Bitcoin called?", "Satoshi",
     ["Wei", "Gwei", "Lovelace"]),
    ("easy", "What does DeFi stand for?", "Decentralized Finance",
     ["Digital Fiat", "Defined Finance", "Deferred Finance"]),
    ("easy", "What is a crypto wallet mainly used for?",
     "Managing the keys that control your crypto",
     ["Mining new coins", "Printing paper money", "Speeding up the internet"]),
    ("medium", "What is a smart contract?",
     "Code that runs automatically on a blockchain",
     ["A legal paper signed online", "A type of crypto wallet", "A mining machine"]),
    ("medium", "Which consensus mechanism did Ethereum move to in 2022 (The Merge)?",
     "Proof of Stake", ["Proof of Work", "Proof of Authority", "Proof of Burn"]),
    ("medium", "What is 'gas' on Ethereum?", "The fee paid to run transactions",
     ["A type of NFT", "A mining reward", "A wallet password"]),
    ("medium", "What is the maximum supply of Bitcoin?", "21 million",
     ["100 million", "1 billion", "There is no limit"]),
    ("medium", "What does DAO stand for?", "Decentralized Autonomous Organization",
     ["Digital Asset Option", "Distributed Account Ownership",
      "Decentralized Archive Online"]),
    ("medium", "Which token standard is most used for NFTs on Ethereum?", "ERC-721",
     ["ERC-20", "ERC-4337", "BEP-2"]),
    ("hard", "Which Ethereum upgrade introduced EIP-1559 and fee burning?", "London",
     ["Berlin", "Shanghai", "Dencun"]),
    ("hard", "Roughly how long is the average Bitcoin block time?", "10 minutes",
     ["1 minute", "30 seconds", "1 hour"]),
    ("hard", "Which Layer 2 approach relies on fraud proofs?", "Optimistic rollups",
     ["ZK rollups", "State channels only", "Sidechains with no proofs"]),
    ("hard", "In DeFi, what does 'impermanent loss' describe?",
     "Value lost by liquidity providers compared with simply holding",
     ["A hack that erases a token", "A failed transaction fee",
      "Tokens burned by a protocol"]),
    ("hard", "What does a Merkle tree let a blockchain do efficiently?",
     "Prove that data is included without sharing everything",
     ["Mine blocks faster", "Hide wallet balances", "Create new tokens"]),
    ("hard", "Which programming language is most used for Ethereum smart contracts?",
     "Solidity", ["Rust only", "Haskell", "COBOL"]),
]

games = {}        # chat_id -> game
poll_index = {}   # poll_id -> chat_id
setups = {}       # (chat_id, message_id) -> setup menu state
stats_lock = threading.Lock()


# ---------------------------------------------------------------
# Question sources
# ---------------------------------------------------------------
def _make(q_text, correct, wrong, explanation=""):
    q_text = " ".join(str(q_text).split())
    correct = " ".join(str(correct).split())
    wrong = [" ".join(str(w).split()) for w in wrong]
    options = list(dict.fromkeys([correct] + [w for w in wrong if w]))[:4]
    if len(options) < 2 or not q_text or not correct:
        return None
    if len(q_text) > 250 or any(len(o) > 95 for o in options):
        return None
    random.shuffle(options)
    return {"q": q_text, "options": options, "answer": options.index(correct),
            "explanation": " ".join(str(explanation).split())[:190]}


def fetch_opentdb(category_id, difficulty, amount):
    try:
        r = requests.get(
            "https://opentdb.com/api.php",
            params={"amount": min(amount, 50), "category": category_id,
                    "difficulty": difficulty, "type": "multiple",
                    "encode": "url3986"},
            timeout=15)
        data = r.json()
        if data.get("response_code") != 0:
            return []
        out = []
        for item in data.get("results", []):
            un = urllib.parse.unquote
            q = _make(un(item["question"]), un(item["correct_answer"]),
                      [un(x) for x in item["incorrect_answers"]])
            if q:
                out.append(q)
        return out
    except Exception as e:
        print(f"OpenTDB error: {e}")
        return []


def generate_ai(api_key, topic, difficulty, amount):
    prompt = (
        f"Write {amount} multiple-choice quiz questions about {topic}. "
        f"Difficulty: {difficulty}. Each question has exactly 4 options and "
        "exactly one correct answer. Use only well-established facts and avoid "
        "anything that changes over time. Keep each question under 220 "
        "characters, each option under 80 characters, and add a one-sentence "
        "explanation under 150 characters. Reply with ONLY a JSON array and "
        'nothing else, in this form: [{"q": "...", "options": ["a","b","c","d"], '
        '"answer": 0, "explanation": "..."}] where "answer" is the index of the '
        "correct option.")
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
            json={"model": "openai/gpt-oss-20b", "temperature": 0.7,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=90)
        if r.status_code != 200:
            print(f"Quiz AI error {r.status_code}: {r.text[:150]}")
            return []
        text = r.json()["choices"][0]["message"]["content"]
        start, end = text.find("["), text.rfind("]")
        items = json.loads(text[start:end + 1])
        out = []
        for it in items:
            opts = it["options"]
            idx = int(it["answer"])
            if len(opts) < 2 or not 0 <= idx < len(opts):
                continue
            correct = opts[idx]
            wrong = [o for i, o in enumerate(opts) if i != idx]
            q = _make(it["q"], correct, wrong, it.get("explanation", ""))
            if q:
                out.append(q)
        return out
    except Exception as e:
        print(f"Quiz AI error: {e}")
        return []


def get_questions(cat_key, difficulty, n, api_key):
    cat = CATEGORIES[cat_key]
    pool, seen = [], set()

    def add(items):
        for q in items:
            if q["q"].lower() not in seen:
                seen.add(q["q"].lower())
                pool.append(q)

    if cat.get("ai_first") or cat["otdb"] is None:
        add(generate_ai(api_key, cat["topic"], difficulty, n + 3))
        if len(pool) < n and cat["otdb"]:
            add(fetch_opentdb(cat["otdb"], difficulty, n))
        if len(pool) < n:
            add(generate_ai(api_key, cat["topic"], difficulty, n - len(pool) + 3))
    else:
        add(fetch_opentdb(cat["otdb"], difficulty, n))
        if len(pool) < n:
            add(generate_ai(api_key, cat["topic"], difficulty, n - len(pool) + 3))

    if len(pool) < n and cat_key == "web3":
        bank = sorted(WEB3_BANK, key=lambda b: (b[0] != difficulty, random.random()))
        add([q for q in (_make(b[1], b[2], b[3]) for b in bank) if q])

    return pool[:n]


# ---------------------------------------------------------------
# Stats
# ---------------------------------------------------------------
def _load_stats():
    try:
        with open(STATS_FILE, "r") as f:
            data = json.load(f)
    except Exception:
        data = {}
    data.setdefault("chats", {})
    data.setdefault("global", {})
    return data


def _save_stats(data):
    try:
        with open(STATS_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"quiz stats save error: {e}")


def _record_stats(chat_id, players):
    with stats_lock:
        data = _load_stats()
        chat_board = data["chats"].setdefault(str(chat_id), {})
        for uid, p in players.items():
            for board in (chat_board, data["global"]):
                row = board.setdefault(str(uid), {
                    "name": p["name"], "points": 0, "correct": 0,
                    "answered": 0, "games": 0})
                row["name"] = p["name"]
                row["points"] += p["points"]
                row["correct"] += p["correct"]
                row["answered"] += p["answered"]
                row["games"] += 1
        _save_stats(data)


MEDALS = ["🥇", "🥈", "🥉"]


def _esc(text):
    return html.escape(str(text), quote=False)


def build_scoreboard(game, finished=True):
    cat = CATEGORIES[game["cat"]]["label"]
    diff = DIFFICULTIES[game["diff"]][0]
    asked = game["cur"] + 1 if game["cur"] >= 0 else 0
    title = "🏁 <b>Quiz finished!</b>" if finished else "🛑 <b>Quiz stopped</b>"
    lines = [title, f"{cat} · {diff} · {asked} question{'s' if asked != 1 else ''}", ""]

    players = sorted(game["players"].values(),
                     key=lambda p: (-p["points"], -p["correct"]))
    if not players:
        lines.append("Nobody answered this round 😴")
        return "\n".join(lines)

    for i, p in enumerate(players):
        rank = MEDALS[i] if i < 3 else f"{i + 1}."
        lines.append(f"{rank} <b>{_esc(p['name'])}</b> — {p['points']:,} pts "
                     f"({p['correct']}/{asked} correct)")
    top = players[0]
    lines += ["", f"👑 Winner: <b>{_esc(top['name'])}</b>"]
    return "\n".join(lines)


def build_leaderboard(board, title):
    rows = sorted(board.values(), key=lambda r: -r["points"])[:10]
    if not rows:
        return f"{title}\n\nNo quiz scores yet. Start one with /quiz"
    lines = [title, ""]
    for i, r in enumerate(rows):
        rank = MEDALS[i] if i < 3 else f"{i + 1}."
        acc = round(100 * r["correct"] / r["answered"]) if r["answered"] else 0
        lines.append(f"{rank} <b>{_esc(r['name'])}</b> — {r['points']:,} pts · "
                     f"{r['games']} game{'s' if r['games'] != 1 else ''} · {acc}% accuracy")
    return "\n".join(lines)


# ---------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------
def register_quiz_handlers(bot, api_key, owner_id=0):

    def display_name(user):
        name = " ".join(filter(None, [user.first_name, user.last_name])).strip()
        return name or user.username or "Player"

    def can_control(chat, user, game=None):
        if owner_id and user.id == owner_id:
            return True
        if game and user.id == game["host"]:
            return True
        if chat.type == "private":
            return True
        try:
            status = bot.get_chat_member(chat.id, user.id).status
            return status in ("creator", "administrator")
        except Exception:
            return False

    def safe_edit(text, chat_id, message_id, markup=None):
        try:
            bot.edit_message_text(text, chat_id=chat_id, message_id=message_id,
                                  reply_markup=markup, parse_mode="HTML")
        except Exception as e:
            print(f"quiz edit error: {e}")

    # ---------- menus ----------
    def category_markup():
        m = types.InlineKeyboardMarkup(row_width=2)
        m.add(*[types.InlineKeyboardButton(c["label"], callback_data=f"qz:c:{k}")
                for k, c in CATEGORIES.items()])
        m.add(types.InlineKeyboardButton("✖️ Cancel", callback_data="qz:x:0"))
        return m

    def difficulty_markup():
        m = types.InlineKeyboardMarkup(row_width=3)
        m.add(*[types.InlineKeyboardButton(v[0], callback_data=f"qz:d:{k}")
                for k, v in DIFFICULTIES.items()])
        m.add(types.InlineKeyboardButton("✖️ Cancel", callback_data="qz:x:0"))
        return m

    def count_markup():
        m = types.InlineKeyboardMarkup(row_width=3)
        m.add(*[types.InlineKeyboardButton(f"{n} questions", callback_data=f"qz:n:{n}")
                for n in COUNTS])
        m.add(types.InlineKeyboardButton("✖️ Cancel", callback_data="qz:x:0"))
        return m

    @bot.message_handler(commands=["quiz"])
    def quiz_command(message):
        chat_id = message.chat.id
        if chat_id in games:
            bot.reply_to(message, "A quiz is already running here. "
                                  "An admin can end it with /stopquiz.")
            return
        now = time.time()
        for key in [k for k, v in setups.items() if now - v["created"] > 600]:
            setups.pop(key, None)
        sent = bot.send_message(
            chat_id, "🎯 <b>Quiz time!</b>\n\nPick a category:",
            reply_markup=category_markup(), parse_mode="HTML")
        setups[(chat_id, sent.message_id)] = {
            "host": message.from_user.id, "host_name": display_name(message.from_user),
            "created": now}

    @bot.callback_query_handler(func=lambda c: bool(c.data) and c.data.startswith("qz:"))
    def quiz_callback(call):
        chat_id = call.message.chat.id
        key = (chat_id, call.message.message_id)
        setup = setups.get(key)
        if not setup:
            bot.answer_callback_query(call.id, "This menu expired. Send /quiz again.")
            return
        if call.from_user.id != setup["host"] and not can_control(call.message.chat, call.from_user):
            bot.answer_callback_query(
                call.id, f"Only {setup['host_name']} can choose.", show_alert=False)
            return

        _, kind, value = call.data.split(":", 2)

        if kind == "x":
            setups.pop(key, None)
            safe_edit("Quiz cancelled.", chat_id, call.message.message_id)
            bot.answer_callback_query(call.id)
            return

        if kind == "c" and value in CATEGORIES:
            setup["cat"] = value
            safe_edit(f"{CATEGORIES[value]['label']}\n\nChoose a difficulty:",
                      chat_id, call.message.message_id, difficulty_markup())
        elif kind == "d" and value in DIFFICULTIES and "cat" in setup:
            setup["diff"] = value
            safe_edit(f"{CATEGORIES[setup['cat']]['label']} · {DIFFICULTIES[value][0]}"
                      "\n\nHow many questions?",
                      chat_id, call.message.message_id, count_markup())
        elif kind == "n" and value.isdigit() and int(value) in COUNTS and "diff" in setup:
            if chat_id in games:
                bot.answer_callback_query(call.id, "A quiz is already running here.")
                return
            setups.pop(key, None)
            game = {
                "chat_id": chat_id, "host": setup["host"],
                "cat": setup["cat"], "diff": setup["diff"], "n": int(value),
                "mult": DIFFICULTIES[setup["diff"]][1],
                "questions": [], "cur": -1, "poll_id": None, "msg_id": None,
                "sent_at": 0.0, "answers": {}, "players": {}, "stop": False,
                "lock": threading.Lock(), "menu_id": call.message.message_id,
            }
            games[chat_id] = game
            threading.Thread(target=run_game, args=(game,), daemon=True).start()
        bot.answer_callback_query(call.id)

    # ---------- the game ----------
    def run_game(game):
        chat_id = game["chat_id"]
        try:
            cat = CATEGORIES[game["cat"]]["label"]
            diff = DIFFICULTIES[game["diff"]][0]
            safe_edit(f"🎯 <b>Preparing your quiz…</b>\n{cat} · {diff} · "
                      f"{game['n']} questions", chat_id, game["menu_id"])

            questions = get_questions(game["cat"], game["diff"], game["n"], api_key)
            if len(questions) < 5:
                bot.send_message(chat_id, "⚠️ I could not get enough questions right "
                                          "now. Please try again in a minute.")
                return
            game["questions"] = questions
            total = len(questions)

            bot.send_message(
                chat_id,
                f"🔥 <b>Get ready!</b>\n{cat} · {diff} · {total} questions\n"
                f"⏱ You have {POLL_SECONDS} seconds for each question.\n"
                "Faster correct answers earn more points.\n\nFirst question in 5 seconds…",
                parse_mode="HTML")
            time.sleep(5)

            for i, q in enumerate(questions):
                if game["stop"]:
                    break
                ask_question(game, i, q, total)
                if i < total - 1 and not game["stop"]:
                    time.sleep(PAUSE_BETWEEN)

            finished = not game["stop"]
            bot.send_message(chat_id, build_scoreboard(game, finished),
                             parse_mode="HTML")
            if game["players"]:
                _record_stats(chat_id, game["players"])
        except Exception as e:
            print(f"Quiz error: {e}")
            try:
                bot.send_message(chat_id, "⚠️ The quiz hit a problem and had to stop. "
                                          "Make sure I can send polls in this chat.")
            except Exception:
                pass
        finally:
            if game.get("poll_id"):
                poll_index.pop(game["poll_id"], None)
            games.pop(chat_id, None)

    def ask_question(game, i, q, total):
        chat_id = game["chat_id"]
        msg = bot.send_poll(
            chat_id, f"Q{i + 1}/{total} · {q['q']}"[:300], q["options"],
            is_anonymous=False, type="quiz", correct_option_id=q["answer"],
            explanation=q["explanation"] or None, open_period=POLL_SECONDS)
        with game["lock"]:
            game["cur"] = i
            game["poll_id"] = msg.poll.id
            game["msg_id"] = msg.message_id
            game["sent_at"] = time.time()
            game["answers"][i] = {}
        poll_index[msg.poll.id] = chat_id

        deadline = game["sent_at"] + POLL_SECONDS + 1.5
        while time.time() < deadline and not game["stop"]:
            time.sleep(0.4)
        poll_index.pop(msg.poll.id, None)

        if game["stop"]:
            return
        answers = game["answers"][i]
        right = sum(1 for ok in answers.values() if ok)
        correct_text = _esc(q["options"][q["answer"]])
        if not answers:
            line = f"⏰ Time's up! Answer: <b>{correct_text}</b>"
        else:
            line = (f"✅ Answer: <b>{correct_text}</b> — {right} of {len(answers)} "
                    "got it right")
        if q["explanation"]:
            line += f"\nℹ️ {_esc(q['explanation'])}"
        bot.send_message(chat_id, line, parse_mode="HTML")

    @bot.poll_answer_handler()
    def on_poll_answer(ans):
        chat_id = poll_index.get(ans.poll_id)
        game = games.get(chat_id) if chat_id is not None else None
        user = getattr(ans, "user", None)
        if not game or user is None or not ans.option_ids:
            return
        with game["lock"]:
            if game["poll_id"] != ans.poll_id:
                return
            i = game["cur"]
            if user.id in game["answers"][i]:
                return
            correct = ans.option_ids[0] == game["questions"][i]["answer"]
            points = 0
            if correct:
                left = max(0.0, POLL_SECONDS - (time.time() - game["sent_at"]))
                points = int(round((100 + 100 * left / POLL_SECONDS) * game["mult"]))
            game["answers"][i][user.id] = correct
            p = game["players"].setdefault(
                user.id, {"name": display_name(user), "points": 0,
                          "correct": 0, "answered": 0})
            p["answered"] += 1
            if correct:
                p["correct"] += 1
                p["points"] += points

    # ---------- stop / leaderboard ----------
    @bot.message_handler(commands=["stopquiz", "endquiz"])
    def stop_quiz(message):
        game = games.get(message.chat.id)
        if not game:
            bot.reply_to(message, "No quiz is running here.")
            return
        if not can_control(message.chat, message.from_user, game):
            bot.reply_to(message, "Only the quiz host or a group admin can stop it.")
            return
        game["stop"] = True
        if game.get("msg_id"):
            try:
                bot.stop_poll(message.chat.id, game["msg_id"])
            except Exception:
                pass
        bot.reply_to(message, "🛑 Stopping the quiz…")

    @bot.message_handler(commands=["leaderboard", "lb"])
    def leaderboard_command(message):
        is_global = "global" in message.text.lower()
        data = _load_stats()
        if is_global:
            text = build_leaderboard(data["global"], "🌍 <b>Global Quiz Leaderboard</b>")
        else:
            board = data["chats"].get(str(message.chat.id), {})
            text = build_leaderboard(board, "🏆 <b>Quiz Leaderboard</b>")
            text += "\n\nSee everyone with /leaderboard global" if board else ""
        bot.send_message(message.chat.id, text, parse_mode="HTML")
