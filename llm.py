"""AI helper for Jay. Tries every provider you set up, in this order, and moves on
to the next one whenever one is out of quota, blocked or down:

    Claude  ->  Groq  ->  Cohere  ->  Gemini (only if you set a key)  ->  your own extra provider

Keys live in config.py (never in bot.py, so they never reach GitHub):

    ANTHROPIC_API_KEY = "sk-ant-..."   # Claude (primary). One key, or several: "key_a,key_b"
    GROK_API_KEY   = "gsk_..."      # Groq. One key, or several: "gsk_a,gsk_b" or ["gsk_a", "gsk_b"]
    COHERE_API_KEY = "..."
    GEMINI_API_KEY = ""             # optional, last resort

    # optional: any other OpenAI-compatible service
    EXTRA_LLM = {"url": "https://example.com/v1/chat/completions",
                 "key": "...", "models": ["model-id"]}

Every key has its own cooldown: a key that hit its limit rests until it should work
again, and the next key or provider answers meanwhile.
"""
import time
import requests

try:
    import config
except Exception:
    config = None

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MODELS = ["claude-haiku-5-5", "claude-sonnet-5-5"]       # quick chat, tried in order
ANTHROPIC_MATH_MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5"]  # bigger model first for maths
ANTHROPIC_VISION_MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5"]

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_MATH_MODEL = "openai/gpt-oss-120b"       # bigger model for maths, tried first
# Groq limits each model separately, so when the main model is used up these still answer.
# A model Groq has retired is skipped automatically.
GROQ_BACKUP_MODELS = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
GROQ_VISION_MODEL = "qwen/qwen3.8-27b"

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]      # tried in order
GEMINI_VISION_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

COHERE_URL = "https://api.cohere.com/v2/chat"
COHERE_MODELS = ["command-a-plus-05-2026", "command-a-03-2025"]   # tried in order
COHERE_VISION_MODELS = ["command-a-vision-07-2025"]

_cool = {}                  # (provider name, key, model) -> time it can be used again (limits are per model)
_state = {"last": None}


# ---------------------------------------------------------------- setup
def _cfg(name, default=""):
    return getattr(config, name, default) if config else default


def _keys(name):
    value = _cfg(name, "")
    if not value and name == "ANTHROPIC_API_KEY":
        value = _cfg("CLAUDE_API_KEY", "")
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = str(value or "").split(",")
    return [str(k).strip() for k in items if str(k).strip()]


def _providers(vision, math=False):
    groq_models = [GROQ_VISION_MODEL] if vision else (
        ([GROQ_MATH_MODEL, GROQ_MODEL] if math else [GROQ_MODEL]) + GROQ_BACKUP_MODELS)
    claude_models = (ANTHROPIC_VISION_MODELS if vision
                     else ANTHROPIC_MATH_MODELS if math else ANTHROPIC_MODELS)
    out = [
        {"name": "Claude", "kind": "anthropic", "url": ANTHROPIC_URL,
         "keys": _keys("ANTHROPIC_API_KEY"), "models": claude_models},
        {"name": "Groq", "kind": "openai", "url": GROQ_URL, "keys": _keys("GROK_API_KEY"),
         "models": groq_models},
        {"name": "Cohere", "kind": "cohere", "url": COHERE_URL, "keys": _keys("COHERE_API_KEY"),
         "models": COHERE_VISION_MODELS if vision else COHERE_MODELS},
        {"name": "Gemini", "kind": "openai", "url": GEMINI_URL, "keys": _keys("GEMINI_API_KEY"),
         "models": GEMINI_VISION_MODELS if vision else GEMINI_MODELS},
    ]
    extra = _cfg("EXTRA_LLM", None)
    if isinstance(extra, dict) and extra.get("url") and extra.get("key") and not vision:
        out.append({"name": "Extra", "kind": "openai", "url": extra["url"],
                    "keys": [str(extra["key"])], "models": list(extra.get("models") or [])})
    return [p for p in out if p["keys"] and p["models"]]


def _rest(provider, key, model):
    return _cool.get((provider["name"], key, model), 0) - time.time()


def _rest_key(provider, key, model, seconds, reason):
    _cool[(provider["name"], key, model)] = time.time() + seconds
    print(f"{provider['name']} key ...{key[-4:]} / {model} resting for {int(seconds)}s ({reason}).")


# ---------------------------------------------------------------- one request
def _retry_after(r, default=60):
    try:
        return float(r.headers.get("retry-after", default))
    except Exception:
        return default


def _call_openai(provider, key, model, messages, temperature, timeout):
    """(text or None, status). status: 200, an HTTP code, or 0 for a network error."""
    body = {"model": model, "messages": messages}
    if temperature is not None:
        body["temperature"] = temperature
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"       # far fewer hidden tokens, so the quota lasts
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    for attempt in (1, 2):
        try:
            r = requests.post(provider["url"], headers=headers, json=body, timeout=timeout)
        except Exception as e:
            print(f"{provider['name']} request error: {e}")
            return None, 0
        if r.status_code == 400 and "reasoning_effort" in body and attempt == 1:
            body.pop("reasoning_effort")       # this model does not take the setting
            continue
        break
    if r.status_code == 200:
        try:
            return (r.json()["choices"][0]["message"]["content"] or "").strip() or None, 200
        except Exception:
            return None, 200
    print(f"{provider['name']} error {r.status_code} ({model}): {r.text[:150]}")
    if r.status_code == 429:
        _rest_key(provider, key, model, max(20, min(_retry_after(r), 6 * 3600)), "limit reached")
    return None, r.status_code


def _to_anthropic(messages):
    """OpenAI-style messages -> (system text, Claude messages). Claude wants the system
    prompt on its own, a conversation that starts with the user, and images as blocks."""
    system, out = [], []
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "system":
            system.append(content if isinstance(content, str) else "")
            continue
        role = "assistant" if role == "assistant" else "user"
        if isinstance(content, list):
            blocks = []
            for part in content:
                if part.get("type") == "text":
                    blocks.append({"type": "text", "text": part.get("text", "")})
                elif part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    if url.startswith("data:") and "," in url:
                        head, data = url.split(",", 1)
                        media = head[5:].split(";")[0] or "image/jpeg"
                        blocks.append({"type": "image", "source": {
                            "type": "base64", "media_type": media, "data": data}})
        else:
            blocks = [{"type": "text", "text": str(content or "")}]
        blocks = [b for b in blocks if b["type"] != "text" or b["text"].strip()]
        if not blocks:
            continue
        if out and out[-1]["role"] == role:               # no two in a row from the same side
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return "\n\n".join(x for x in system if x), out


def _call_anthropic(provider, key, model, messages, temperature, timeout, max_tokens):
    system, msgs = _to_anthropic(messages)
    if not msgs:
        return None, 400
    body = {"model": model, "max_tokens": max_tokens, "messages": msgs}
    if system:
        body["system"] = system
    if temperature is not None:
        body["temperature"] = min(max(temperature, 0.0), 1.0)
    headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION,
               "content-type": "application/json"}
    for attempt in (1, 2):
        try:
            r = requests.post(provider["url"], headers=headers, json=body, timeout=timeout)
        except Exception as e:
            print(f"Claude request error: {e}")
            return None, 0
        if r.status_code == 400 and "temperature" in body and attempt == 1:
            body.pop("temperature")                       # this model does not take the setting
            continue
        break
    if r.status_code == 200:
        try:
            parts = [b.get("text", "") for b in r.json().get("content", [])
                     if b.get("type") == "text"]
            return "".join(parts).strip() or None, 200
        except Exception:
            return None, 200
    print(f"Claude error {r.status_code} ({model}): {r.text[:150]}")
    if r.status_code == 429:
        _rest_key(provider, key, model, max(20, min(_retry_after(r), 6 * 3600)), "limit reached")
    return None, r.status_code


def _cohere_text(data):
    content = (data.get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    parts = [c.get("text", "") for c in (content or [])
             if isinstance(c, dict) and c.get("type", "text") == "text"]
    return "".join(parts).strip()


def _call_cohere(provider, key, model, messages, temperature, timeout):
    body = {"model": model, "messages": messages}
    if temperature is not None:
        body["temperature"] = min(max(temperature, 0.0), 1.0)
    try:
        r = requests.post(provider["url"], headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json"}, json=body, timeout=timeout)
    except Exception as e:
        print(f"Cohere request error: {e}")
        return None, 0
    if r.status_code == 200:
        try:
            return _cohere_text(r.json()) or None, 200
        except Exception:
            return None, 200
    print(f"Cohere error {r.status_code} ({model}): {r.text[:150]}")
    if r.status_code == 429:
        _rest_key(provider, key, model, max(20, min(_retry_after(r), 6 * 3600)), "limit reached")
    return None, r.status_code


# ---------------------------------------------------------------- the chain
def _run(messages, temperature, timeout, vision=False, math=False, max_tokens=300):
    combos = [(p, key, model) for p in _providers(vision, math)
              for key in p["keys"] for model in p["models"]]
    ready = [c for c in combos if _rest(*c) <= 0]
    # last resort: whatever is resting, soonest-to-recover first
    resting = sorted((c for c in combos if _rest(*c) > 0), key=lambda c: _rest(*c))
    rejected = set()                                  # keys refused during this request

    for p, key, model in ready + resting:
        if (p["name"], key) in rejected:
            continue
        if p["kind"] == "anthropic":
            text, code = _call_anthropic(p, key, model, messages, temperature, timeout, max_tokens)
        else:
            call = _call_cohere if p["kind"] == "cohere" else _call_openai
            text, code = call(p, key, model, messages, temperature, timeout)
        if text:
            _state["last"] = p["name"]
            return text
        if code in (400, 404):                        # model retired or renamed
            _rest_key(p, key, model, 3600 if code == 404 else 120, f"error {code}")
        elif code in (401, 403):                      # the key itself is refused
            rejected.add((p["name"], key))
            for m in p["models"]:
                _rest_key(p, key, m, 900, "key rejected")
        elif code == 0 or code >= 500:
            _rest_key(p, key, model, 30, "provider trouble")
    return None


def chat(messages, temperature=0.7, timeout=60, max_tokens=200):
    """Return the AI's reply text, or None if every provider failed."""
    return _run(messages, temperature, timeout, max_tokens=max_tokens)


def chat_math(messages, timeout=75):
    """Like chat(), but tries the bigger Groq model first and thinks less 'creatively'."""
    return _run(messages, 0.2, timeout, math=True, max_tokens=1500)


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
    return _run(messages, None, timeout, vision=True, max_tokens=400)


def status():
    """Short text for the owner's /stats."""
    lines = [f"AI: last reply came from {_state['last'] or 'nobody yet'}"]
    for name, setting in (("Claude", "ANTHROPIC_API_KEY"), ("Groq", "GROK_API_KEY"),
                          ("Cohere", "COHERE_API_KEY"), ("Gemini", "GEMINI_API_KEY")):
        keys = _keys(setting)
        if not keys:
            lines.append(f"{name}: no key set")
            continue
        models = next((p["models"] for p in _providers(False, True) if p["name"] == name), [])
        waits = []
        for k in keys:
            ws = [max(0, _cool.get((name, k, m), 0) - time.time()) for m in models] or [0]
            waits.append(min(ws))                     # a key works while any model is free
        ready = sum(1 for w in waits if w <= 0)
        text = f"{name}: {ready}/{len(keys)} key(s) ready"
        if ready == 0:
            text += f", back in about {int(min(waits) // 60) + 1} min"
        lines.append(text)
    return "\n".join(lines)
