"""Central configuration for the Manim Shorts tool.

All secrets come from environment variables so nothing is hardcoded.
Set at minimum GEMINI_API_KEY (free at https://ai.google.dev).
"""
import os
from pathlib import Path

# Ensure common LaTeX / Homebrew locations are on PATH so Manim can find `latex`
# and `dvisvgm` (needed by MathTex) no matter how the app is launched.
for _p in ("/Library/TeX/texbin", "/opt/homebrew/bin", "/usr/local/bin"):
    if os.path.isdir(_p) and _p not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = _p + os.pathsep + os.environ.get("PATH", "")

# ---- Paths ----------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
VIDEO_DIR = DATA_DIR / "videos"          # final rendered shorts land here
WORK_DIR = DATA_DIR / "work"             # per-job scratch (scenes, wavs, logs)
USED_IDEAS_FILE = DATA_DIR / "used_ideas.json"

for _d in (DATA_DIR, VIDEO_DIR, WORK_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---- LLM ------------------------------------------------------------------
# Provider order: "gemini" (free tier) then "groq" (free tier) as fallback.
# MULTIPLE GEMINI KEYS: to multiply your free-tier quota, add several keys
# (from different Google accounts) as a comma-separated list in GEMINI_API_KEYS,
# e.g.  GEMINI_API_KEYS="key1,key2,key3"
# The tool rotates through them and skips any that are rate-limited, so text,
# vision and TTS quota all scale with the number of keys. GEMINI_API_KEY (single)
# still works and is included automatically.
_gemini_keys_raw = os.environ.get("GEMINI_API_KEYS", "") + "," + os.environ.get("GEMINI_API_KEY", "")
GEMINI_API_KEYS = []
for _k in _gemini_keys_raw.split(","):
    _k = _k.strip()
    if _k and _k not in GEMINI_API_KEYS:
        GEMINI_API_KEYS.append(_k)
GEMINI_API_KEY = GEMINI_API_KEYS[0] if GEMINI_API_KEYS else ""  # primary (compat)
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

# Fast, free-tier-friendly models. Use the "-latest" alias so it tracks the
# current stable model and doesn't break when Google retires a versioned one.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
GEMINI_VISION_MODEL = os.environ.get("GEMINI_VISION_MODEL", "gemini-flash-latest")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")

# ---- Rendering ------------------------------------------------------------
# Vertical short format (1080x1920) at a modest quality for fast free renders.
# Manim quality flags: -ql (480p), -qm (720p), -qh (1080p).
MANIM_QUALITY = os.environ.get("MANIM_QUALITY", "-qm")
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

# Max attempts for the render self-repair loop and the quality feedback loop.
MAX_RENDER_REPAIRS = int(os.environ.get("MAX_RENDER_REPAIRS", "3"))
# Rounds of PLAN (storyboard) review before we ever render - catches bad/unclear
# plans cheaply, before spending a render. 4 rounds = near-perfect plans.
MAX_STORYBOARD_ROUNDS = int(os.environ.get("MAX_STORYBOARD_ROUNDS", "4"))
# Rounds of rendered-video review (frame-by-frame) with visual improvements.
MAX_QUALITY_ITERATIONS = int(os.environ.get("MAX_QUALITY_ITERATIONS", "4"))

# ---- LLM guardrails (rate + context limits) -------------------------------
# QUALITY-FIRST pacing: we deliberately go SLOW so we never trip free-tier rate
# limits. Every call is spaced out; a whole short may take several minutes, which
# is fine - reliability and output quality matter more than speed here.
# Global pace across ALL LLM calls (requests/min). Balanced: fast enough to keep
# a whole short to a few minutes, slow enough to stay under free-tier caps.
LLM_MAX_RPM = int(os.environ.get("LLM_MAX_RPM", "12"))
# Small hard floor between consecutive calls so we never fire an instant burst.
LLM_MIN_INTERVAL_S = float(os.environ.get("LLM_MIN_INTERVAL_S", "3"))
# Hard cap on any single prompt's size (chars) before it's sent (~4 chars/token).
LLM_MAX_PROMPT_CHARS = int(os.environ.get("LLM_MAX_PROMPT_CHARS", "16000"))
# Max LLM calls allowed per short, so a bad loop can't drain your free quota.
# High enough to fit ALL validation rounds (plan + video) without cutting quality.
LLM_MAX_CALLS_PER_JOB = int(os.environ.get("LLM_MAX_CALLS_PER_JOB", "50"))

# ---- Languages produced per short -----------------------------------------
# Which language tracks to generate. Currently HINGLISH ONLY.
# To ALSO produce the English version later, just add "en":
#     LANGUAGES = ["hi", "en"]
# (or set env LANGUAGES="hi,en"). Fewer languages = fewer TTS/caption/mux calls.
LANGUAGES = [s.strip() for s in os.environ.get("LANGUAGES", "hi").split(",") if s.strip()]

# ---- Hook sound effect ----------------------------------------------------
# Play a short "whoosh+pop" at t=0 (the frame-1 question) to catch scrollers.
# Mixed UNDER the narration. Set HOOK_SFX=0 to disable; HOOK_SFX_GAIN tunes volume.
HOOK_SFX = os.environ.get("HOOK_SFX", "1") == "1"
HOOK_SFX_GAIN = float(os.environ.get("HOOK_SFX_GAIN", "0.7"))

# ---- Audio / TTS ----------------------------------------------------------
# Engine: "gemini" (more natural; uses your Gemini key/quota) or "edge" (free,
# unlimited, more robotic). Gemini auto-falls back to Edge on any error/limit.
TTS_ENGINE = os.environ.get("TTS_ENGINE", "gemini")

# Gemini TTS voices (prebuilt). Try others: Puck, Charon, Kore, Fenrir, Aoede,
# Leda, Orus, Zephyr. Kore/Puck are warm and clear. Same voice reads Hinglish.
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_TTS_VOICE_EN = os.environ.get("GEMINI_TTS_VOICE_EN", "Kore")
GEMINI_TTS_VOICE_HI = os.environ.get("GEMINI_TTS_VOICE_HI", "Puck")
# Gemini TTS has a tight free-tier limit; wait-and-retry this many times on a 429
# before falling back to Edge, so we keep the natural voice when possible.
TTS_GEMINI_RETRIES = int(os.environ.get("TTS_GEMINI_RETRIES", "4"))

# Edge TTS voices (free fallback). Indian voices.
#   list all with:  edge-tts --list-voices
TTS_VOICE_EN = os.environ.get("TTS_VOICE_EN", "en-IN-NeerjaNeural")
# Hinglish (Roman script) reads most naturally with an Indian-English voice.
TTS_VOICE_HI = os.environ.get("TTS_VOICE_HI", "en-IN-PrabhatNeural")

# ---- Screenshot-by-screenshot vision review ------------------------------
# On by default now (frame-by-frame clarity check). Needs GEMINI_API_KEY; falls
# back to a code+timing review automatically if vision is unavailable.
ENABLE_VISION_CHECK_DEFAULT = os.environ.get("ENABLE_VISION_CHECK", "1") == "1"
