"""Exact solver for button number puzzles such as "Calco".

The puzzle message says something like
    Current: 22 -> Target: 276        Moves left: 4
and has buttons like  ÷4  ×3  +2  ×4  ÷3  ÷2.
Jay reads the message AND its buttons, searches every possible sequence and answers with
the shortest one, using only buttons that really exist. A language model guesses these
and invents buttons; a search cannot.
"""
import re
import html
from collections import deque

_STATE = re.compile(r"current\s*:?\s*(-?\d+)\D{0,16}?target\s*:?\s*(-?\d+)", re.I | re.S)
_MOVES = re.compile(r"moves?\s*(?:left|remaining)\s*:?\s*(\d+)", re.I)
_ASK = re.compile(r"solv|help|answer|solution|how|what|show|tell|abeg|do it|crack|figure|"
                  r"cook|get it|press|move|next|win|ans", re.I)
_NUMBER_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
_CONTROLS = {"undo", "reset", "hint", "skip", "restart", "new", "newgame", "back", "menu", "help",
             "stop", "quit", "exit", "giveup", "surrender", "cancel", "classic", "broken", "start",
             "play", "again", "playagain", "retry", "next", "share", "stats", "leaderboard"}
LIMIT = 10 ** 9                 # numbers beyond this are never useful in these puzzles
DEFAULT_MOVES = 6


def _clean(label):
    t = (label or "").strip()
    t = t.replace("−", "-").replace("–", "-").replace("—", "-").replace("✕", "×").replace("✖", "×")
    t = re.sub(r"^[xX*]\s*(?=-?\d)", "×", t)
    t = re.sub(r"^/\s*(?=\d)", "÷", t)
    return re.sub(r"\s+", "", t)


def parse_button(label):
    """A function number -> number (or None if the move is not allowed), or None if the
    button is not a calculation (Undo, Reset, Hint...)."""
    t = _clean(label)
    m = re.fullmatch(r"\+(\d+)", t)
    if m:
        k = int(m.group(1)); return lambda n: n + k
    m = re.fullmatch(r"-(\d+)", t)
    if m:
        k = int(m.group(1)); return lambda n: n - k
    m = re.fullmatch(r"×(-?\d+)", t)
    if m:
        k = int(m.group(1)); return lambda n: n * k
    m = re.fullmatch(r"÷(-?\d+)", t)
    if m:
        k = int(m.group(1))
        return (lambda n: n // k if n % k == 0 else None) if k else None
    if re.fullmatch(r"(?:x²|x\^2|\^2|²|sq|square)", t, re.I):
        return lambda n: n * n
    if re.fullmatch(r"(?:\+/-|±|\+-|neg)", t, re.I):
        return lambda n: -n
    if re.fullmatch(r"(?:<<|⌫|⬅️?|del|delete)", t, re.I):
        return lambda n: int(str(abs(n))[:-1] or 0) * (-1 if n < 0 else 1)
    if re.fullmatch(r"(?:rev|reverse)", t, re.I):
        return lambda n: int(str(abs(n))[::-1]) * (-1 if n < 0 else 1)
    if re.fullmatch(r"\d+", t):
        return lambda n: int(str(n) + t) if n >= 0 else None
    return _named(t)


def _named(t):
    """Buttons written as words ("Broken" mode): they work on the DIGITS of the number."""
    w = re.sub(r"[^a-z0-9]", "", t.lower())
    m = re.fullmatch(r"add(\d+)", w)
    if m:                                           # Add 0: put a digit on the end
        return lambda n: int(str(n) + m.group(1)) if n >= 0 else None
    pos = lambda f: (lambda n: f(str(n)) if n >= 0 else None)       # only for 0 and up
    if w in ("flip", "reverse", "rev"):
        return pos(lambda s: int(s[::-1]))
    if w in ("removelast", "droplast", "deletelast", "dellast", "removelastdigit", "backspace"):
        return pos(lambda s: int(s[:-1] or 0))
    if w in ("removefirst", "dropfirst", "deletefirst", "removefirstdigit"):
        return pos(lambda s: int(s[1:] or 0))
    if w in ("remove0s", "remove0", "removezeros", "removezero", "nozeros", "dropzeros"):
        return pos(lambda s: int(s.replace("0", "") or 0))
    if w in ("swapends", "swapfirstlast", "swapfirstandlast"):
        return pos(lambda s: int(s[-1] + s[1:-1] + s[0]) if len(s) > 1 else int(s))
    if w == "doublelast":                           # the last digit is doubled: 48 -> 4 and 16 -> 416
        return pos(lambda s: int(s[:-1] + str(int(s[-1]) * 2)))
    if w == "doublefirst":
        return pos(lambda s: int(str(int(s[0]) * 2) + s[1:]))
    if w in ("rotateleft", "rotl", "shiftleft"):
        return pos(lambda s: int(s[1:] + s[0]))
    if w in ("rotateright", "rotr", "shiftright"):
        return pos(lambda s: int(s[-1] + s[:-1]))
    return None


def buttons_of(msg):
    """Text of every inline button on a message."""
    kb = getattr(msg, "reply_markup", None)
    rows = getattr(kb, "keyboard", None) or []
    return [b.text for row in rows for b in row if getattr(b, "text", None)]


def solve(start, target, moves, labels):
    """Shortest list of (label, value) from start to target within `moves`, or None."""
    ops = [(lab, parse_button(lab)) for lab in labels]
    ops = [(lab, f) for lab, f in ops if f]
    if not ops:
        return None
    if start == target:
        return []
    queue = deque([(start, [])])
    seen = {start: 0}
    while queue:
        n, path = queue.popleft()
        if len(path) >= moves:
            continue
        for lab, f in ops:
            try:
                r = f(n)
            except Exception:
                continue
            if r is None or abs(r) > LIMIT:
                continue
            step = path + [(lab, r)]
            if r == target:
                return step
            if r not in seen or seen[r] > len(step):
                seen[r] = len(step)
                queue.append((r, step))
    return None


def _finished(text, labels, name):
    """A round that is already over ("time up", "solved"): say so, never invent moves."""
    target = re.search(r"target\s*:?\s*(-?\d+)", text, re.I)
    over = re.search(r"time\s*up|time'?s\s*up|game\s*over|solved|you\s*(?:won|lost)|final\s*:", text, re.I)
    if not target or not over:
        return None
    final = re.search(r"final\s*:?\s*(-?\d+)", text, re.I)
    modes = " or ".join(lab for lab in labels if not parse_button(lab)) or "the new game button"
    who = f", {html.escape(name, quote=False)}" if name else ""
    if re.search(r"time\s*up|time'?s\s*up|you\s*lost", text, re.I) and final:
        return (f"That round is over{who}: time ran out on {final.group(1)} and the target was "
                f"{target.group(1)}. Tap {modes} for a new one, then reply to the new puzzle with "
                "\"jay solve\" and I'll crack it.")
    if re.search(r"solved|you\s*won", text, re.I):
        return (f"That one's already solved ✅. Tap {modes} for a new round and reply to it with "
                "\"jay solve\".")
    return (f"That round is finished{who}, so there's nothing left to solve. Tap {modes} for a "
            "new one and reply to it with \"jay solve\".")


def answer(reply, user_text, name=""):
    """HTML answer if `reply` is a number puzzle and the person asked for help, else None."""
    text = (getattr(reply, "text", None) or getattr(reply, "caption", None) or "")
    state = _STATE.search(text)
    labels = buttons_of(reply)
    if len((user_text or "").split()) > 4 and not _ASK.search(user_text or ""):
        return None
    if not state:
        return _finished(text, labels, name)
    start, target = int(state.group(1)), int(state.group(2))
    left = _MOVES.search(text)
    moves = int(left.group(1)) if left else DEFAULT_MOVES
    who = f", {html.escape(name, quote=False)}" if name else ""
    known = [lab for lab in labels if parse_button(lab)]
    unknown = [lab for lab in labels if not parse_button(lab) and _clean(lab).lower() not in _CONTROLS
               and re.sub(r"[^a-z]", "", lab.lower()) not in _CONTROLS]
    if len(known) < 2:
        if not labels:
            return (f"I can see the puzzle ({start} → {target}, {moves} moves) but not its buttons, "
                    f"so I won't guess{who}. Reply to the message that has the buttons under it.")
        return (f"I can see the puzzle ({start} → {target}, {moves} moves) but I don't know what "
                f"these buttons do: {html.escape(', '.join(unknown or labels), quote=False)}. "
                "Tell me what each one does and I'll solve it. I won't guess.")
    if start == target:
        return f"You're already on {target}{who}. Nothing left to press 😏"
    path = solve(start, target, moves, labels)
    if path is None and unknown:
        return (f"I can't get from {start} to {target} in {moves} with the buttons I understand, "
                f"but I don't know what {html.escape(', '.join(unknown), quote=False)} "
                f"{'does' if len(unknown) == 1 else 'do'}. Tell me and I'll try again.")
    if path is None:
        return (f"I checked every combination of those buttons{who}: you can't get from "
                f"{start} to {target} in {moves} move{'s' if moves != 1 else ''}. "
                "It may need a different button or more moves.")
    lines = [f"{_NUMBER_EMOJI[i] if i < 10 else str(i + 1) + '.'} "
             f"{html.escape(lab, quote=False)} → {val}" for i, (lab, val) in enumerate(path)]
    n = len(path)
    reply = (f"Easy{who}. Press these {n} in order:\n\n" + "\n".join(lines)
             + f"\n\nThat lands exactly on {target} ✅")
    if any(not re.fullmatch(r"[+\-×÷]\d+", _clean(lab)) for lab, _ in path):
        reply += "\n(If a button acts differently on your side, tell me what it did and I'll fix it.)"
    return reply


_SOLVE_WORD = re.compile(r"^\W*(?:please\s+|pls\s+|abeg\s+)?(?:solve(?:\s+it)?|solution|answer|ans|"
                         r"help(?:\s+me)?|how|what\s+(?:do\s+i\s+)?press)\W*$", re.I)


def is_solve_request(reply, text):
    """Someone replies 'solve' to a live puzzle without saying Jay's name."""
    if reply is None or not _SOLVE_WORD.match(text or ""):
        return False
    body = (getattr(reply, "text", None) or getattr(reply, "caption", None) or "")
    return bool(_STATE.search(body) or _finished(body, [], ""))
