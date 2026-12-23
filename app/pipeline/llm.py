"""Guarded LLM wrapper: Gemini (free tier) primary, Groq (free tier) fallback.

Built-in guardrails against BOTH failure classes:
  * Rate limits (429): a global token-bucket paces every call, plus exponential
    backoff that honors Retry-After.
  * Payload/context limits (413 / token overflow): every prompt is clamped to a
    safe character budget before sending, and on a 413 we shrink and retry.
  * Runaway usage: an optional per-job call budget caps total LLM calls.

Exposes:
  - generate_text(prompt, system=None, json_mode=False) -> str
  - generate_json(prompt, system=None) -> parsed object
  - generate_with_images(prompt, image_paths) -> str   (Gemini vision)
  - CallBudget(max_calls): context manager to cap calls within a job
"""
from __future__ import annotations

import json
import re
import threading
import time
from contextlib import contextmanager
from typing import List, Optional

import config

# ---- Provider availability + multi-key rotation ---------------------------
_gemini_ready = False
try:
    if config.GEMINI_API_KEYS:
        import google.generativeai as genai
        _gemini_ready = True
except Exception:  # pragma: no cover
    _gemini_ready = False


class _KeyPool:
    """Round-robin over multiple Gemini API keys, temporarily benching any key
    that hits a rate limit so quota scales with the number of keys."""
    def __init__(self, keys):
        self.keys = list(keys)
        self.i = 0
        self.cooldown = {}  # key -> monotonic time when it's usable again
        self.lock = threading.Lock()

    def get(self):
        """Return the next currently-usable key (or the soonest-available one)."""
        with self.lock:
            if not self.keys:
                return None
            now = time.monotonic()
            n = len(self.keys)
            for _ in range(n):
                k = self.keys[self.i % n]
                self.i += 1
                if self.cooldown.get(k, 0) <= now:
                    return k
            # All benched: return the one with the soonest cooldown.
            return min(self.keys, key=lambda k: self.cooldown.get(k, 0))

    def bench(self, key, seconds):
        with self.lock:
            self.cooldown[key] = time.monotonic() + seconds

    def count(self):
        return len(self.keys)


_key_pool = _KeyPool(config.GEMINI_API_KEYS)


# A log sink so the pipeline (and UI) can see WHY things are waiting - rate
# limits, backoffs, retries. The orchestrator registers a callback per job.
_log_sink = None


def set_log_sink(fn):
    global _log_sink
    _log_sink = fn


def _emit_log(msg: str):
    line = f"[llm] {msg}"
    print(line)
    try:
        if _log_sink:
            _log_sink(line)
    except Exception:
        pass


def _self_heal_gemini_model():
    """Verify the configured Gemini model actually responds; if it's been
    retired (Google rotates/retires models), auto-pick a working one so we don't
    silently dump 100% of traffic onto the Groq fallback and hit rate limits.
    Prefers stable '-latest' aliases. Runs once at import; best-effort."""
    if not _gemini_ready:
        return
    def _works(model_name: str) -> bool:
        try:
            genai.configure(api_key=config.GEMINI_API_KEYS[0])
            m = genai.GenerativeModel(model_name)
            r = m.generate_content("ok", generation_config={"max_output_tokens": 5})
            return bool((r.text or "").strip())
        except Exception:
            return False

    if _works(config.GEMINI_MODEL):
        return  # configured model is fine
    # Try robust fallbacks in order.
    candidates = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-pro-latest"]
    try:
        for m in genai.list_models():
            n = m.name.split("/")[-1]
            if "flash" in n and "latest" in n and n not in candidates:
                candidates.append(n)
    except Exception:
        pass
    for cand in candidates:
        if cand != config.GEMINI_MODEL and _works(cand):
            print(f"[llm] Configured Gemini model '{config.GEMINI_MODEL}' isn't "
                  f"responding; switching to '{cand}'.")
            config.GEMINI_MODEL = cand
            if not _works(config.GEMINI_VISION_MODEL):
                config.GEMINI_VISION_MODEL = cand
            return
    print(f"[llm] WARNING: no working Gemini model found; relying on Groq fallback.")


try:
    _self_heal_gemini_model()
except Exception:
    pass


# ---------------------------------------------------------------------------
# Guardrail 1: global rate limiter (token bucket). Paces ALL calls so bursts
# never trip a per-minute quota in the first place.
# ---------------------------------------------------------------------------
class _RateLimiter:
    """Token bucket + a hard minimum interval between consecutive calls, so we
    stay comfortably under free-tier per-minute limits (quality over speed)."""
    def __init__(self, per_minute: int, min_interval: float = 0.0):
        self.capacity = max(1, per_minute)
        self.tokens = self.capacity
        self.refill_rate = self.capacity / 60.0  # tokens/sec
        self.min_interval = max(0.0, min_interval)
        self.updated = time.monotonic()
        self.last_call = 0.0
        self.lock = threading.Lock()

    def acquire(self):
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity,
                                  self.tokens + (now - self.updated) * self.refill_rate)
                self.updated = now
                since_last = now - self.last_call
                if self.tokens >= 1 and since_last >= self.min_interval:
                    self.tokens -= 1
                    self.last_call = now
                    return
                # Wait for whichever constraint is binding.
                wait_tokens = (1 - self.tokens) / self.refill_rate if self.tokens < 1 else 0
                wait_interval = self.min_interval - since_last if since_last < self.min_interval else 0
                need = max(wait_tokens, wait_interval)
            time.sleep(min(max(need, 0.05), 15))


_limiter = _RateLimiter(getattr(config, "LLM_MAX_RPM", 5),
                        getattr(config, "LLM_MIN_INTERVAL_S", 10))


# ---------------------------------------------------------------------------
# Guardrail 2: per-job call budget (optional, thread-local).
# ---------------------------------------------------------------------------
_budget = threading.local()


@contextmanager
def CallBudget(max_calls: int):
    _budget.remaining = max_calls
    try:
        yield
    finally:
        _budget.remaining = None


def _consume_budget():
    remaining = getattr(_budget, "remaining", None)
    if remaining is None:
        return
    if remaining <= 0:
        raise RuntimeError(
            "LLM call budget for this short is exhausted - stopping to protect "
            "your free-tier quota."
        )
    _budget.remaining = remaining - 1


# ---------------------------------------------------------------------------
# Guardrail 3: clamp prompt size so we never build an oversized request.
# ~4 chars/token; keep a generous margin under model input limits.
# ---------------------------------------------------------------------------
def _clamp(text: str, max_chars: int) -> str:
    if text is None:
        return ""
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.6)
    tail = max_chars - head - 20
    return text[:head] + "\n...[trimmed]...\n" + text[-tail:]


_MAX_PROMPT_CHARS = getattr(config, "LLM_MAX_PROMPT_CHARS", 24000)


def _error_kind(err: Exception) -> str:
    m = str(err).lower()
    if "413" in m or "payload too large" in m or "request too large" in m \
            or "context" in m or "maximum" in m and "token" in m:
        return "payload"
    if "429" in m or "too many requests" in m or "quota" in m or "rate limit" in m:
        return "rate"
    # Model temporarily overloaded (503). Switch model/key fast, don't long-wait.
    if "503" in m or "overloaded" in m or "unavailable" in m or "500" in m:
        return "overloaded"
    return "other"


# Alternate models to fail over to when the primary is overloaded (503).
_FALLBACK_MODELS = ["gemini-flash-lite-latest", "gemini-flash-latest", "gemini-pro-latest"]
_overloaded_until = {}  # model_name -> monotonic time to avoid for


def _retry_after_seconds(err: Exception) -> Optional[float]:
    m = re.search(r"retry[- ]after[\"'\s:]+(\d+(?:\.\d+)?)", str(err).lower())
    return float(m.group(1)) if m else None


# ---- Provider primitives --------------------------------------------------
# genai configures the key globally, so serialize model construction under a lock
# and bind the current pooled key just before each call.
_genai_lock = threading.Lock()


def _pick_model(preferred: str) -> str:
    """Return a model that isn't currently flagged overloaded; prefer the
    configured one, else the first healthy fallback."""
    now = time.monotonic()
    if _overloaded_until.get(preferred, 0) <= now:
        return preferred
    for m in _FALLBACK_MODELS:
        if _overloaded_until.get(m, 0) <= now:
            return m
    return preferred  # all flagged; try the preferred anyway


def _make_model(model_name: str, system=None):
    key = _key_pool.get()
    with _genai_lock:
        genai.configure(api_key=key)
        model = genai.GenerativeModel(model_name, system_instruction=system or None)
    return model, key


def _gemini_text(prompt: str, system: Optional[str], json_mode: bool) -> str:
    model_name = _pick_model(config.GEMINI_MODEL)
    model, key = _make_model(model_name, system)
    gen_cfg = {"temperature": 0.9, "max_output_tokens": 16384}
    if json_mode:
        gen_cfg["response_mime_type"] = "application/json"
    try:
        resp = model.generate_content(prompt, generation_config=gen_cfg)
    except Exception as e:
        kind = _error_kind(e)
        if kind == "rate":
            _key_pool.bench(key, 65)
        elif kind == "overloaded":
            # Flag this model as overloaded for ~90s so we route around it fast.
            _overloaded_until[model_name] = time.monotonic() + 90
            _emit_log(f"model '{model_name}' overloaded (503); routing to a fallback")
        raise
    return (resp.text or "").strip()


def _gemini_vision(prompt: str, image_paths: List[str]) -> str:
    import PIL.Image
    model, key = _make_model(config.GEMINI_VISION_MODEL)
    parts = [prompt] + [PIL.Image.open(p) for p in image_paths]
    try:
        resp = model.generate_content(parts)
    except Exception as e:
        if _error_kind(e) == "rate":
            _key_pool.bench(key, 65)
        raise
    return (resp.text or "").strip()


def _groq_text(prompt: str, system: Optional[str], json_mode: bool) -> str:
    import requests
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    body = {"model": config.GROQ_MODEL, "messages": messages,
            "temperature": 0.9, "max_tokens": 8192}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
        json=body, timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


# ---- Guarded entry point --------------------------------------------------
def generate_text(prompt: str, system: Optional[str] = None,
                  json_mode: bool = False, retries: int = 8) -> str:
    _consume_budget()
    prompt = _clamp(prompt, _MAX_PROMPT_CHARS)
    system = _clamp(system, 4000) if system else system
    last_err = None

    for attempt in range(retries + 1):
        _limiter.acquire()  # pace every attempt
        for provider in ("gemini", "groq"):
            if provider == "gemini" and not _gemini_ready:
                continue
            if provider == "groq" and not config.GROQ_API_KEY:
                continue
            try:
                if provider == "gemini":
                    return _gemini_text(prompt, system, json_mode)
                return _groq_text(prompt, system, json_mode)
            except Exception as e:
                last_err = e
                kind = _error_kind(e)
                if kind == "payload":
                    # Shrink the prompt hard and try the other provider / next round.
                    prompt = _clamp(prompt, max(4000, len(prompt) // 2))

        kind = _error_kind(last_err) if last_err else "other"
        if kind == "rate":
            # Honor Retry-After if given; else escalate 20 -> 35 -> 50 -> 60s.
            wait = _retry_after_seconds(last_err) or min(60, 20 + 15 * attempt)
            _emit_log(f"rate limit hit - waiting {wait:.0f}s before retry (attempt {attempt+1})")
        elif kind == "overloaded":
            # Model is temporarily overloaded; _pick_model already routes to a
            # fallback. Retry almost immediately - no long wait.
            wait = 1
            _emit_log("model overloaded (503) - switching model and retrying")
        elif kind == "payload":
            wait = 1  # already shrank; retry quickly
            _emit_log("payload too large - shrinking prompt and retrying")
        else:
            wait = min(20, 2 * (2 ** attempt))
            _emit_log(f"provider error - retrying in {wait:.0f}s: {str(last_err)[:80]}")
        time.sleep(wait)

    raise RuntimeError(f"All LLM providers failed: {last_err}")


def _repair_truncated_json(text: str):
    """Best-effort recovery of JSON that was cut off mid-output: trim to the last
    complete element, then close any still-open brackets/braces."""
    s = text.strip()
    start = s.find("{")
    if start == -1:
        start = s.find("[")
    if start == -1:
        return None
    s = s[start:]
    # Trim a trailing incomplete token: cut back to the last clean boundary.
    for cut in (s.rfind("}"), s.rfind("]"), s.rfind('"')):
        if cut > 0:
            candidate = s[:cut + 1]
            # Balance brackets/braces on the candidate.
            for attempt in (candidate, candidate.rstrip(",")):
                fixed = _balance(attempt)
                try:
                    return json.loads(fixed)
                except Exception:
                    continue
    return None


def _balance(s: str) -> str:
    """Append the closing brackets/braces needed to balance the string, ignoring
    those inside strings."""
    stack, in_str, esc = [], False, False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack:
                stack.pop()
    closing = "".join("}" if c == "{" else "]" for c in reversed(stack))
    return (s + ('"' if in_str else "") + closing)


def _extract_json(text: str):
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except Exception:
                continue
    # Last resort: repair a truncated response.
    repaired = _repair_truncated_json(text)
    if repaired is not None:
        return repaired
    raise ValueError(f"Could not parse JSON from model output:\n{text[:500]}")


def generate_json(prompt: str, system: Optional[str] = None, tries: int = 3):
    """Generate JSON, retrying on parse failure (a truncated/garbled response
    gets a fresh attempt, and we ask for compactness to avoid truncation)."""
    last_err = None
    for i in range(tries):
        p = prompt if i == 0 else (
            prompt + "\n\nIMPORTANT: return ONLY valid, COMPLETE, compact JSON "
            "(no trailing prose, keep it short enough to finish).")
        try:
            return _extract_json(generate_text(p, system=system, json_mode=True))
        except Exception as e:
            last_err = e
            _emit_log(f"JSON parse failed (attempt {i+1}/{tries}) - retrying")
    raise last_err


def generate_with_images(prompt: str, image_paths: List[str]) -> str:
    if not _gemini_ready:
        raise RuntimeError("Vision check requires a configured GEMINI_API_KEY.")
    _consume_budget()
    prompt = _clamp(prompt, _MAX_PROMPT_CHARS)
    last_err = None
    for attempt in range(6):
        _limiter.acquire()
        try:
            return _gemini_vision(prompt, image_paths)
        except Exception as e:
            last_err = e
            kind = _error_kind(e)
            if kind == "rate":
                time.sleep(_retry_after_seconds(e) or min(60, 20 + 15 * attempt))
            else:
                time.sleep(min(20, 2 * (2 ** attempt)))
    raise RuntimeError(f"Vision review failed: {last_err}")


def provider_status() -> dict:
    return {"gemini": _gemini_ready, "groq": bool(config.GROQ_API_KEY),
            "gemini_keys": _key_pool.count()}
