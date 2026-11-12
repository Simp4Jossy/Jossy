"""Quiz mode for Jay: timed polls, difficulty levels, scoreboard and leaderboards.

Commands: /quiz  /stopquiz  /leaderboard  (/leaderboard global)
"""
import re
import json
import time
import html
import random
import threading
import urllib.parse
import requests
from telebot import types
import llm

TIME_CHOICES = (15, 30, 45, 60)   # seconds per question the host can choose from
PAUSE_BETWEEN = 3                 # seconds between questions
STATS_FILE = "quiz_stats.json"
SEEN_FILE = "quiz_seen.json"   # remembers recent questions so games do not repeat

CATEGORIES = {
    "general": {"label": "🌍 General Knowledge", "topic": "general knowledge", "otdb": 9,
                "focus": ["pop culture", "food and drink", "sports", "technology",
                          "animals", "famous people", "inventions", "words and language"]},
    "history": {"label": "📜 History", "topic": "world history", "otdb": 23,
                "focus": ["ancient civilizations", "the world wars", "African history",
                          "medieval Europe", "famous leaders", "revolutions",
                          "exploration", "the Cold War"]},
    "science": {"label": "🔬 Science", "topic": "science and nature", "otdb": 17,
                "focus": ["space", "the human body", "chemistry", "physics",
                          "animals and plants", "earth and weather", "inventions",
                          "computers"]},
    "art": {"label": "🎨 Art History",
            "topic": "art history (artists, movements, famous works, museums)",
            "otdb": 25, "ai_first": True,
            "focus": ["the Renaissance", "Baroque", "Impressionism", "modern art",
                      "Surrealism", "famous painters", "sculpture",
                      "museums and galleries", "ancient and classical art"]},
    "geo": {"label": "🗺️ Geography",
            "topic": "geography (countries, capitals, rivers, mountains, landmarks)",
            "otdb": 22,
            "focus": ["capitals", "rivers and lakes", "mountains", "African countries",
                      "islands", "flags", "deserts and oceans", "landmarks"]},
    "web3": {"label": "⛓️ Web3",
             "topic": "Web3, blockchain, cryptocurrency, NFTs, DeFi and Ethereum",
             "otdb": None,
             "focus": ["Bitcoin basics and history", "Ethereum and smart contracts",
                       "wallets and security", "NFTs and digital ownership",
                       "DeFi and stablecoins", "DAOs and governance",
                       "Layer 2 and scaling", "consensus mechanisms",
                       "famous crypto events", "tokenomics"]},
    "music": {"label": "🎵 Music", "topic": "music (artists, songs, albums, genres, instruments)",
              "otdb": 12,
              "focus": ["hip hop and rap", "Afrobeats", "rock and pop legends",
                        "classical music and composers", "famous albums and songs",
                        "instruments", "music history", "Grammy winners"]},
    "movies": {"label": "🎬 Movies", "topic": "movies (films, actors, directors, franchises)",
               "otdb": 11,
               "focus": ["classic films", "Marvel and superheroes",
                         "Nollywood and African cinema", "animation",
                         "directors and actors", "Oscar winners",
                         "sci-fi and fantasy", "famous movie quotes"]},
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
    # ----- more easy -----
    ("easy", "Which cryptocurrency was created first?", "Bitcoin",
     ["Ethereum", "Dogecoin", "Litecoin"]),
    ("easy", "What is a blockchain?", "A shared digital ledger of linked blocks of records",
     ["A type of crypto wallet", "A mining computer", "A paper contract"]),
    ("easy", "What is the process of creating new Bitcoin called?", "Mining",
     ["Staking", "Swapping", "Bridging"]),
    ("easy", "Which of these is a popular crypto wallet app?", "MetaMask",
     ["Photoshop", "Spotify", "WhatsApp"]),
    ("easy", "What does 'HODL' commonly mean in crypto?", "Holding your crypto long term",
     ["Selling everything quickly", "Hacking a blockchain", "A type of token"]),
    ("easy", "What is a private key used for?",
     "Proving ownership and signing transactions",
     ["Mining blocks", "Buying NFTs at a discount", "Creating new coins"]),
    ("easy", "SOL is the native coin of which blockchain?", "Solana",
     ["Cardano", "Polkadot", "Avalanche"]),
    ("easy", "What is a stablecoin?", "A token designed to hold a steady value, like $1",
     ["A coin that only goes up", "A coin that cannot be traded", "A coin mined with a GPU"]),
    ("easy", "What does DEX stand for?", "Decentralized Exchange",
     ["Digital Express", "Direct Exchange", "Dynamic Escrow"]),
    ("easy", "What does 'Web3' mainly refer to?",
     "A decentralized version of the internet built on blockchains",
     ["The third version of Wi-Fi", "A faster 5G network", "A new web browser"]),
    ("easy", "What is Dogecoin's mascot?", "A Shiba Inu dog",
     ["A cat", "A panda", "A frog"]),
    ("easy", "What is an NFT mostly used to represent?",
     "Ownership of a unique digital item",
     ["A bank loan", "A mining license", "A stock dividend"]),
    # ----- more medium -----
    ("medium", "What does 'staking' mean?",
     "Locking up coins to help secure a network and earn rewards",
     ["Selling coins at a fixed price", "Mining with a GPU", "Copying a wallet"]),
    ("medium", "What is a seed phrase used for?", "Recovering a crypto wallet",
     ["Sending faster transactions", "Mining blocks", "Minting NFTs"]),
    ("medium", "What is the Ethereum Virtual Machine (EVM)?",
     "The environment that runs smart contracts",
     ["A hardware wallet", "A mining pool", "A stablecoin"]),
    ("medium", "What is Bitcoin 'halving'?",
     "A cut in the block reward roughly every four years",
     ["Splitting Bitcoin into two coins", "Halving the number of miners",
      "Cutting all fees in half forever"]),
    ("medium", "What is a '51% attack'?",
     "One party controlling most of a network's mining or validating power",
     ["Losing 51% of your coins", "A fee equal to 51% of a transaction",
      "Hacking 51 wallets at once"]),
    ("medium", "Who published the original Ethereum whitepaper?", "Vitalik Buterin",
     ["Satoshi Nakamoto", "Charles Hoskinson", "Brian Armstrong"]),
    ("medium", "What is an 'airdrop' in crypto?",
     "Free tokens sent to wallets, often as a reward or promotion",
     ["A hardware wallet delivery", "A type of hack", "A sudden drop in price"]),
    ("medium", "What is a 'rug pull'?",
     "Developers abandoning a project and taking investors' money",
     ["A sudden rise in price", "A wallet backup method", "A free NFT giveaway"]),
    ("medium", "What is a crypto 'bridge' used for?",
     "Moving tokens between different blockchains",
     ["Connecting a wallet to Wi-Fi", "Mining two coins at once",
      "Cashing out at a bank"]),
    ("medium", "What does TVL measure in DeFi?", "Total Value Locked in a protocol",
     ["Token Value Limit", "Transaction Volume Level", "Total Validator List"]),
    ("medium", "Which of these is a Layer 2 network on Ethereum?", "Arbitrum",
     ["Bitcoin Cash", "Litecoin", "Dogecoin"]),
    ("medium", "What is the role of an 'oracle' in blockchain?",
     "Feeding real-world data to smart contracts",
     ["Mining new blocks", "Storing private keys", "Burning tokens"]),
    # ----- more hard -----
    ("hard", "Which hashing algorithm does Bitcoin's proof of work use?", "SHA-256",
     ["Scrypt", "Ethash", "Blake3"]),
    ("hard", "What is 'sharding' meant to do on a blockchain?",
     "Split the network's work to increase capacity",
     ["Encrypt wallet backups", "Merge two chains", "Burn unused tokens"]),
    ("hard", "In Bitcoin, what is the 'mempool'?",
     "A waiting area for unconfirmed transactions",
     ["A place where miners store hardware", "A wallet backup file",
      "A list of banned addresses"]),
    ("hard", "What does the 'blockchain trilemma' describe?",
     "Balancing decentralization, security and scalability",
     ["Choosing between three wallets", "Mining, staking and trading costs",
      "Privacy, speed and price of tokens"]),
    ("hard", "What is a 'flash loan' in DeFi?",
     "A loan borrowed and repaid within a single transaction",
     ["A loan approved instantly by a bank", "A loan secured by an NFT",
      "A loan that never charges interest"]),
    ("hard", "Which 2024 Ethereum upgrade introduced blobs (EIP-4844)?", "Dencun",
     ["London", "Shapella", "Berlin"]),
    ("hard", "What does MEV stand for in Ethereum?", "Maximal Extractable Value",
     ["Minimum Ethereum Value", "Multi-Exchange Volume", "Mined Ether Variance"]),
    ("hard", "What does EIP stand for?", "Ethereum Improvement Proposal",
     ["Ethereum Internal Protocol", "Enhanced Interchain Payment",
      "Encrypted Identity Proof"]),
    ("hard", "Which technique proves something is true without revealing the data?",
     "Zero-knowledge proof",
     ["Proof of work", "Merkle hashing", "Symmetric encryption"]),
    ("hard", "What is the block height of Bitcoin's genesis block?", "0",
     ["1", "21", "1,000"]),
    ("hard", "What is the 'nonce' in Bitcoin mining?",
     "A number miners change to find a valid block hash",
     ["The block reward", "A wallet password", "The transaction fee"]),
    ("hard", "1 ETH equals how many wei?", "10^18",
     ["10^8", "10^12", "10^6"]),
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
            params={"amount": min(amount * 2, 50), "category": category_id,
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


def generate_ai(api_key, topic, difficulty, amount, focus=None):
    extra = ""
    if focus:
        areas = ", ".join(random.sample(focus, min(3, len(focus))))
        extra = f" Spread the questions across these areas: {areas}."
    prompt = (
        f"Write {amount} multiple-choice quiz questions about {topic}. "
        f"Difficulty: {difficulty}. Each question has exactly 4 options and "
        "exactly one correct answer. Use only well-established facts and avoid "
        "anything that changes over time. Keep each question under 220 "
        "characters, each option under 80 characters, and add a one-sentence "
        "explanation under 150 characters. Reply with ONLY a JSON array and "
        'nothing else, in this form: [{"q": "...", "options": ["a","b","c","d"], '
        '"answer": 0, "explanation": "..."}] where "answer" is the index of the '
        "correct option." + extra +
        " Double-check that the wording is precise and that exactly one "
        "option is correct.")
    try:
        text = llm.chat([{"role": "user", "content": prompt}],
                        temperature=0.7, timeout=90)
        if not text:
            return []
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


def fill_explanations(questions):
    """Give every question an explanation, so the 💡 always appears on the poll."""
    missing = [q for q in questions if not q["explanation"]]
    if not missing:
        return
    listing = "\n".join(
        f"{i}. {q['q']} Correct answer: {q['options'][q['answer']]}"
        for i, q in enumerate(missing, 1))
    prompt = (
        "For each numbered quiz question below, write ONE short, factual sentence "
        "(under 150 characters) explaining why the correct answer is right. Do not "
        "repeat the question and do not say 'the correct answer is'. Reply with ONLY "
        f"a JSON array of {len(missing)} strings, in the same order.\n\n{listing}")
    try:
        text = llm.chat([{"role": "user", "content": prompt}],
                        temperature=0.3, timeout=60)
        items = json.loads(text[text.find("["):text.rfind("]") + 1])
        for q, e in zip(missing, items):
            if isinstance(e, str) and e.strip():
                q["explanation"] = " ".join(e.split())[:190]
    except Exception as e:
        print(f"Explanation error: {e}")
    for q in missing:                      # never leave a poll without its 💡
        if not q["explanation"]:
            q["explanation"] = f"The correct answer is {q['options'][q['answer']]}."[:190]


def _load_seen():
    try:
        with open(SEEN_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_seen(data):
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"quiz seen save error: {e}")


def get_questions(cat_key, difficulty, n, api_key):
    cat = CATEGORIES[cat_key]
    focus = cat.get("focus")
    pool, seen_now = [], set()

    def add(items):
        for q in items:
            if q["q"].lower() not in seen_now:
                seen_now.add(q["q"].lower())
                pool.append(q)

    if cat.get("ai_first") or cat["otdb"] is None:
        add(generate_ai(api_key, cat["topic"], difficulty, n + 3, focus))
        if len(pool) < n and cat["otdb"]:
            add(fetch_opentdb(cat["otdb"], difficulty, n))
        if len(pool) < n:
            add(generate_ai(api_key, cat["topic"], difficulty, n - len(pool) + 3, focus))
    else:
        add(fetch_opentdb(cat["otdb"], difficulty, n))
        if len(pool) < n:
            add(generate_ai(api_key, cat["topic"], difficulty,
                            n - len(pool) + 3, focus))

    if len(pool) < n and cat_key == "web3":
        bank = sorted(WEB3_BANK, key=lambda b: (b[0] != difficulty, random.random()))
        add([q for q in (_make(b[1], b[2], b[3]) for b in bank) if q])

    # prefer questions this category has not shown recently
    key = f"{cat_key}|{difficulty}"
    with stats_lock:
        old = set(_load_seen().get(key, []))
    fresh = [q for q in pool if q["q"].lower() not in old]
    stale = [q for q in pool if q["q"].lower() in old]
    chosen = (fresh + stale)[:n]
    with stats_lock:
        seen = _load_seen()
        seen[key] = (seen.get(key, []) + [q["q"].lower() for q in chosen])[-400:]
        _save_seen(seen)
    return chosen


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


def _tag(user_id, name):
    """A clickable tag: tapping the name opens the person (and mentions them)."""
    return f'<b><a href="tg://user?id={user_id}">{_esc(name)}</a></b>'


def _plain(text):
    """The same message without links, used if Telegram refuses the tags."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def build_scoreboard(game, finished=True):
    cat = CATEGORIES[game["cat"]]["label"]
    diff = DIFFICULTIES[game["diff"]][0]
    asked = game["cur"] + 1 if game["cur"] >= 0 else 0
    title = "🏁 <b>Quiz finished!</b>" if finished else "🛑 <b>Quiz stopped</b>"
    lines = [title, f"{cat} · {diff} · {asked} question{'s' if asked != 1 else ''}", ""]

    # ranked by correct answers; speed only breaks ties
    players = sorted(game["players"].items(),
                     key=lambda kv: (-kv[1]["correct"], -kv[1]["points"]))
    if not players:
        lines.append("Nobody answered this round 😴")
        return "\n".join(lines)

    for i, (uid, p) in enumerate(players):
        rank = MEDALS[i] if i < 3 else f"{i + 1}."
        lines.append(f"{rank} {_tag(uid, p['name'])} — {p['correct']}/{asked} correct")
    top_id, top = players[0]
    lines += ["", f"👑 Winner: {_tag(top_id, top['name'])}"]
    return "\n".join(lines)


def build_leaderboard(board, title):
    rows = sorted(board.items(), key=lambda kv: (-kv[1]["correct"], -kv[1]["points"]))[:10]
    if not rows:
        return f"{title}\n\nNo quiz scores yet. Start one with /quiz"
    lines = [title, ""]
    for i, (uid, r) in enumerate(rows):
        rank = MEDALS[i] if i < 3 else f"{i + 1}."
        acc = round(100 * r["correct"] / r["answered"]) if r["answered"] else 0
        lines.append(f"{rank} {_tag(uid, r['name'])} — {r['correct']} correct · "
                     f"{r['games']} game{'s' if r['games'] != 1 else ''} · {acc}% accuracy")
    return "\n".join(lines)


def _api_send_poll(token, chat_id, question, options, answer, explanation, secs):
    """Timed quiz poll with the answer hidden until the timer ends (Bot API 9.6).

    Falls back to older parameter names if Telegram rejects the newest ones.
    """
    base = {
        "chat_id": chat_id, "question": question,
        "options": [{"text": o} for o in options],
        "type": "quiz", "is_anonymous": False, "open_period": secs,
    }
    if explanation:
        base["explanation"] = explanation
    attempts = [
        {**base, "correct_option_ids": [answer], "hide_results_until_closes": True},
        {**base, "correct_option_id": answer, "hide_results_until_closes": True},
        {**base, "correct_option_id": answer},
    ]
    url = f"https://api.telegram.org/bot{token}/sendPoll"
    last = "unknown error"
    for payload in attempts:
        for _ in range(2):
            r = requests.post(url, json=payload, timeout=20)
            data = r.json()
            if data.get("ok"):
                return data["result"]
            last = data.get("description", "unknown error")
            wait = (data.get("parameters") or {}).get("retry_after")
            if wait and wait <= 15:
                time.sleep(wait + 0.5)
                continue
            break
    raise RuntimeError(f"sendPoll failed: {last}")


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

    def send_html(chat_id, text):
        try:
            bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception as e:
            print(f"quiz tag send failed, using plain names: {e}")
            bot.send_message(chat_id, _plain(text))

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

    def time_markup():
        m = types.InlineKeyboardMarkup(row_width=4)
        m.add(*[types.InlineKeyboardButton(f"⏱ {s}s", callback_data=f"qz:t:{s}")
                for s in TIME_CHOICES])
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
            setup["n"] = int(value)
            safe_edit(f"{CATEGORIES[setup['cat']]['label']} · "
                      f"{DIFFICULTIES[setup['diff']][0]} · {value} questions"
                      "\n\nHow long for each question?",
                      chat_id, call.message.message_id, time_markup())
        elif kind == "t" and value.isdigit() and int(value) in TIME_CHOICES and "n" in setup:
            if chat_id in games:
                bot.answer_callback_query(call.id, "A quiz is already running here.")
                return
            setups.pop(key, None)
            game = {
                "chat_id": chat_id, "host": setup["host"],
                "cat": setup["cat"], "diff": setup["diff"], "n": setup["n"],
                "secs": int(value), "mult": DIFFICULTIES[setup["diff"]][1],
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
            secs = game["secs"]
            safe_edit(f"<blockquote>🎯 <b>Preparing your quiz…</b>\n"
                      f"{cat} · {diff} · {game['n']} questions · "
                      f"{secs}s each</blockquote>", chat_id, game["menu_id"])

            questions = get_questions(game["cat"], game["diff"], game["n"], api_key)
            if len(questions) < 5:
                bot.send_message(chat_id, "⚠️ I could not get enough questions right "
                                          "now. Please try again in a minute.")
                return
            fill_explanations(questions)
            game["questions"] = questions
            total = len(questions)

            bot.send_message(
                chat_id,
                "<blockquote>🔥 <b>Quiz started!</b>\n"
                f"{cat} · {diff} · {total} questions · {secs}s each\n\n"
                "Anyone can vote. The right answer is revealed when the timer ends, "
                "and your first answer is the one that counts. Ties are broken by speed. "
                "Tap the 💡 on a question to see why the answer is right.</blockquote>"
                "\n\nFirst question in 5 seconds…",
                parse_mode="HTML")
            time.sleep(5)

            for i, q in enumerate(questions):
                if game["stop"]:
                    break
                ask_question(game, i, q, total)
                if i < total - 1 and not game["stop"]:
                    time.sleep(PAUSE_BETWEEN)

            finished = not game["stop"]
            send_html(chat_id, build_scoreboard(game, finished))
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
        secs = game["secs"]
        res = _api_send_poll(
            bot.token, chat_id, f"Q{i + 1}/{total} · {q['q']}"[:300], q["options"],
            q["answer"], q["explanation"], secs)
        with game["lock"]:
            game["cur"] = i
            game["poll_id"] = res["poll"]["id"]
            game["msg_id"] = res["message_id"]
            game["sent_at"] = time.time()
            game["answers"][i] = {}
        poll_index[game["poll_id"]] = chat_id

        deadline = game["sent_at"] + secs + 1.5
        while time.time() < deadline and not game["stop"]:
            time.sleep(0.4)
        poll_index.pop(game["poll_id"], None)

        if game["stop"]:
            return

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
                secs = game["secs"]
                left = max(0.0, secs - (time.time() - game["sent_at"]))
                points = int(round((100 + 100 * left / secs) * game["mult"]))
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
        send_html(message.chat.id, text)
