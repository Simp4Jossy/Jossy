"""Reply polish for Jay: knows when a chat is over, stops repeating himself,
and trims the habits that make him sound like a bot.

Pure functions, no Telegram or AI calls, so they are easy to test.
"""
import difflib
import random
import re

# ---------------------------------------------------------------- when to stop
BYE_RX = re.compile(
    r"^(bye+|goodbye|good\s*night|night|nite|gn|ttyl|talk (to you )?later|later|cya|"
    r"see (you|ya)( later| tomorrow| soon)?|catch you later|sleep well|gtg|got to go|"
    r"i'?m (off|out)|i have to go)\W*$", re.I)
NIGHT_RX = re.compile(r"night|nite|\bgn\b|sleep", re.I)
THANKS_RX = re.compile(
    r"^(thanks?( you| so much| a lot| man)?|thank u|thx|ty|tysm|cheers|"
    r"appreciate it|much appreciated)\W*$", re.I)
ACK_RX = re.compile(
    r"^(ok+a?y?|k+|kk+|alright|aight|cool|nice|noted|got it|gotcha|i see|oh ok(ay)?|"
    r"oh+|ah+|hmm+|lol+|lmao|lmfao|ha(ha)+|he(he)+|ha|bet|word|fair|true|facts|"
    r"yh|yeah|yep|yup|sure|fine|right|makes sense|understood|same|wow|damn|ayt)\W*$", re.I)
EMOJI_ONLY_RX = re.compile(
    r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\u2764\uFE0F\u200d]\s*)+$")

BYE_REPLIES = ["later", "bye", "catch you later", "see ya"]
NIGHT_REPLIES = ["night", "sleep well", "goodnight"]
THANKS_REPLIES = ["anytime", "no wahala", "you're good", "easy", "👍"]


NOISE_OK = {"hi", "hey", "yo", "hm", "no", "ya", "ye", "hy", "ok", "oh", "ah", "so", "go", "me", "us", "we"}
NOISE_REPLIES = ["huh?", "lol", "say what?"]


def is_noise(text):
    """'p', 'wo', 'k', '??', '...': too little to answer. Ignore it."""
    t = " ".join((text or "").split())
    letters = re.sub(r"[^A-Za-z]", "", t)
    if not t or t.startswith("/") or len(t) > 6:
        return False
    if len(letters) <= 2 and letters.lower() not in NOISE_OK:
        return True
    return letters.lower() in {"wo", "wooo", "woo", "eh", "ehh", "uh", "umm", "um", "hmmm"} or not letters


def closer_reply(last_assistant, text):
    """Is this message just a wrap-up (ok, lol, thanks, bye...)?

    Returns (is_closer, reply). reply is a short line to send, or None to stay silent.
    A bare 'yeah/ok/sure' after Jay asked a question is an ANSWER, not a closer.
    """
    t = " ".join((text or "").split())
    if not t or len(t) > 30 or t.startswith("/"):
        return False, None
    if is_noise(t):
        return True, None                    # nothing to answer: stay quiet
    if "?" in t:
        return False, None
    if BYE_RX.match(t):
        return True, random.choice(NIGHT_REPLIES if NIGHT_RX.search(t) else BYE_REPLIES)
    if THANKS_RX.match(t):
        return True, random.choice(THANKS_REPLIES)
    asked = (last_assistant or "").strip().endswith("?")
    if not asked and (ACK_RX.match(t) or EMOJI_ONLY_RX.match(t)):
        return True, None
    return False, None


# ---------------------------------------------------------------- polishing
VIBE_RX = re.compile(r"\bvib(?:e|es|ey|ing)\b", re.I)
ADDRESS = r"(?:mum|mummy|mom|dad|joseph)"
ADDRESS_ANY_RX = re.compile(rf"\b{ADDRESS}\b", re.I)
LEAD_ADDRESS_RX = re.compile(
    rf"^(?:(?:hey|hi|yo|hello|okay|ok|aww+)[,!]?\s+)?{ADDRESS}\b[\s💛👑❤️]*[,!.:\-]*\s*", re.I)
TRAIL_ADDRESS_RX = re.compile(rf"[,\s]+{ADDRESS}\b[\s💛👑❤️]*(?=[.!?]*$)", re.I)
CARE_RX = re.compile(
    r"\b(have|did|had)\s+you\s+(eaten|eat|rested|rest|slept|drunk|drank)\b|"
    r"\b(you|u)\s+(eaten|rested)\s+yet\b|"
    r"\bhow(?:'s| is| was)\s+(?:your|the)\s+(?:day|evening|morning|night)\b", re.I)


def _sentences(text):
    return [p for p in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if p]


def _cap(text):
    return text[:1].upper() + text[1:] if text else text


def too_similar(text, recent, threshold=0.8):
    """True if text is nearly the same as one of Jay's last few replies."""
    t = re.sub(r"\W+", " ", (text or "").lower()).strip()
    if not t:
        return False
    for r in recent[-4:]:
        r = re.sub(r"\W+", " ", (r or "").lower()).strip()
        if r and difflib.SequenceMatcher(None, t, r).ratio() > threshold:
            return True
    return False


FAMILY_WORD_RX = re.compile(
    r"\b(joseph|jossy|arianna|shayla|mario|bloody|mum|mummy|mom|dad|daddy|my (?:sister|brother|family))\b", re.I)


def polish_reply(text, recent, family_ok=True):
    """Clean one raw AI reply. `recent` = Jay's own earlier replies, oldest first.

    - drops 'vibe' talk
    - stops repeating 'mum'/'dad' as a tag-line and the 'have you eaten?' check-in
    - never ends two replies in a row with a question
    """
    if not text or "[[Q]]" in text:          # leave Bible quotes alone
        return text
    parts = _sentences(text)
    if not parts:
        return text
    last3 = " ".join(recent[-3:])
    last10 = " ".join(recent[-10:])

    if not family_ok:                        # nobody brought family up: Jay must not either
        parts = [p for p in parts if not FAMILY_WORD_RX.search(p)]
        if not parts:
            return ""

    keep = [p for p in parts if not VIBE_RX.search(p)]
    if keep:
        parts = keep

    if CARE_RX.search(last10):               # already asked once, do not nag
        keep = [p for p in parts if not CARE_RX.search(p)]
        if keep:
            parts = keep

    if len(parts) > 1 and parts[-1].endswith("?") and recent and recent[-1].strip().endswith("?"):
        parts = parts[:-1]                   # no back-to-back questions

    out = " ".join(parts)
    if ADDRESS_ANY_RX.search(last3):         # said mum/dad lately: drop it this time
        out = TRAIL_ADDRESS_RX.sub("", out)
        out = _cap(LEAD_ADDRESS_RX.sub("", out).strip()) or out
    return out.strip() or text
