"""AI helper for Jay: Groq first, Cohere automatically when Groq fails or runs out.

Keys live in config.py (never in bot.py, so they never reach GitHub):
    GROK_API_KEY   = "gsk_..."
    COHERE_API_KEY = "..."
"""
import time
import requests

try:
    import config
except Exception:
    config = None

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_VISION_MODEL = "qwen/qwen3.8-27b"
GROQ_MATH_MODEL = "openai/gpt-oss-120b"       # bigger model for maths; falls back to the usual one

COHERE_URL = "https://api.cohere.com/v2/chat"
COHERE_MODELS = ["command-a-plus-05-2026", "command-a-03-2025"]   # tried in order
COHERE_VISION_MODELS = ["command-a-vision-07-2025"]

_state = {"groq_until": 0.0, "last": None}


def _key(name):
    return getattr(config, name, "") if config else ""


def _groq_paused():
    """True while Groq is cooling down and Cohere is available to take over."""
    return time.time() < _state["groq_until"] and bool(_key("COHERE_API_KEY"))


def _pause_groq(seconds, reason):
    _state["groq_until"] = time.time() + seconds
    print(f"Groq paused for {int(seconds)}s ({reason}). Using Cohere meanwhile.")


def _try_groq(messages, temperature, timeout, model):
    key = _key("GROK_API_KEY")
    if not key:
        return None
    body = {"model": model, "messages": messages}
    if temperature is not None:
        body["temperature"] = temperature
    try:
        r = requests.post(
            GROQ_URL, headers={"Authorization": f"Bearer {key}",
                               "Content-Type": "application/json"},
            json=body, timeout=timeout)
    except Exception as e:
        print(f"Groq request error: {e}")
        return None

    if r.status_code == 200:
        try:
            text = (r.json()["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            return None
        return text or None

    print(f"Groq error {r.status_code}: {r.text[:150]}")
    if r.status_code == 429:                      # rate limit or daily quota used up
        try:
            wait = float(r.headers.get("retry-after", 60))
        except Exception:
            wait = 60
        _pause_groq(max(30, min(wait, 900)), "limit reached")
    elif r.status_code in (401, 403):             # bad or blocked key
        _pause_groq(900, "key rejected")
    elif r.status_code >= 500:
        _pause_groq(30, "server error")
    return None


def _cohere_text(data):
    content = (data.get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    parts = [c.get("text", "") for c in (content or [])
             if isinstance(c, dict) and c.get("type", "text") == "text"]
    return "".join(parts).strip()


def _try_cohere(messages, temperature, timeout, models):
    key = _key("COHERE_API_KEY")
    if not key:
        return None
    for model in models:
        body = {"model": model, "messages": messages}
        if temperature is not None:
            body["temperature"] = min(max(temperature, 0.0), 1.0)
        try:
            r = requests.post(
                COHERE_URL, headers={"Authorization": f"Bearer {key}",
                                     "Content-Type": "application/json",
                                     "Accept": "application/json"},
                json=body, timeout=timeout)
        except Exception as e:
            print(f"Cohere request error: {e}")
            return None
        if r.status_code == 200:
            try:
                text = _cohere_text(r.json())
            except Exception:
                text = ""
            if text:
                return text
            continue
        print(f"Cohere error {r.status_code} ({model}): {r.text[:150]}")
        if r.status_code in (400, 404):           # model retired or renamed: try the next one
            continue
        return None                                # limit, bad key, server trouble
    return None


def _run(messages, temperature, timeout, groq_model, cohere_models):
    paused = _groq_paused()
    if not paused:
        text = _try_groq(messages, temperature, timeout, groq_model)
        if text:
            _state["last"] = "Groq"
            return text
    text = _try_cohere(messages, temperature, timeout, cohere_models)
    if text:
        _state["last"] = "Cohere"
        return text
    if paused:                                    # last resort: the limit may have reset
        text = _try_groq(messages, temperature, timeout, groq_model)
        if text:
            _state["last"] = "Groq"
            return text
    return None


def chat(messages, temperature=0.9, timeout=60):
    """Return the AI's reply text, or None if every provider failed."""
    return _run(messages, temperature, timeout, GROQ_MODEL, COHERE_MODELS)


def chat_math(messages, timeout=75):
    """Like chat(), but tries the bigger Groq model first and thinks less 'creatively'."""
    if not _groq_paused():
        text = _try_groq(messages, 0.2, timeout, GROQ_MATH_MODEL)
        if text:
            _state["last"] = "Groq"
            return text
    return _run(messages, 0.2, timeout, GROQ_MODEL, COHERE_MODELS)


def vision(prompt, base64_jpeg, timeout=90):
    """Describe an image. Returns text, or None if every provider failed."""
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url",
             "image_url": {"url": f"data:image/jpeg;base64,{base64_jpeg}"}},
        ],
    }]
    return _run(messages, None, timeout, GROQ_VISION_MODEL, COHERE_VISION_MODELS)


def status():
    """Short text for the owner's /stats."""
    wait = _state["groq_until"] - time.time()
    groq = "ready" if wait <= 0 else f"paused for about {int(wait // 60) + 1} min"
    backup = "ready" if _key("COHERE_API_KEY") else "no key set"
    return (f"AI: last reply came from {_state['last'] or 'nobody yet'}\n"
            f"Groq: {groq}\nCohere backup: {backup}")
