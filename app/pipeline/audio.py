"""Bilingual TTS (Gemini TTS with Edge fallback) + captions + FFmpeg muxing.

Engines (config.TTS_ENGINE): "gemini" (more natural, uses your Gemini key/quota)
or "edge" (free, unlimited, more robotic). Gemini is tried first when selected,
and automatically falls back to Edge if it errors or is rate-limited - so audio
generation never fails outright.

- synth_narration(): renders narration to an MP3 for a language.
- write_vtt_from_words(): builds captions timed proportionally to the real audio.
- probe_duration(): media duration via ffprobe.
- mux(): combines the silent animation with one language's audio, ending together.
"""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import subprocess
import urllib.request
from pathlib import Path
from typing import List, Optional

import edge_tts

import config


# ---------------------------------------------------------------------------
# Edge TTS (free, unlimited fallback)
# ---------------------------------------------------------------------------
def _voice_for(kind: str, language: str, choice: Optional[str]) -> str:
    """Resolve the voice name for the given engine ('gemini'/'edge'), language,
    and user choice ('male'/'female'/None)."""
    from .taxonomy import VOICES
    if choice in VOICES:
        return VOICES[choice][kind]
    if kind == "gemini":
        return config.GEMINI_TTS_VOICE_HI if language == "hi" else config.GEMINI_TTS_VOICE_EN
    return config.TTS_VOICE_HI if language == "hi" else config.TTS_VOICE_EN


def _synth_edge(text: str, out_mp3: Path, language: str, voice_choice=None) -> list:
    voice = _voice_for("edge", language, voice_choice)
    words: list = []

    async def _run():
        communicate = edge_tts.Communicate(text, voice)
        with open(out_mp3, "wb") as f:
            async for chunk in communicate.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    f.write(chunk["data"])
                elif ctype in ("WordBoundary", "SentenceBoundary"):
                    words.append({"text": chunk.get("text", ""),
                                  "start": chunk.get("offset", 0) / 1e7})

    asyncio.run(_run())
    if not out_mp3.exists() or out_mp3.stat().st_size == 0:
        raise RuntimeError("Edge TTS produced no audio.")
    return words


# ---------------------------------------------------------------------------
# Gemini TTS (more natural; returns raw PCM we wrap to WAV then encode to MP3)
# ---------------------------------------------------------------------------
def _pcm_to_wav(pcm: bytes, wav_path: Path, rate: int = 24000):
    ch, bits = 1, 16
    byte_rate = rate * ch * bits // 8
    block_align = ch * bits // 8
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, ch, rate, byte_rate, block_align, bits)
    header += b"data" + struct.pack("<I", len(pcm))
    wav_path.write_bytes(header + pcm)


def _synth_gemini(text: str, out_mp3: Path, language: str, voice_choice=None) -> list:
    # Use a pooled key so TTS quota scales with the number of Gemini keys too.
    try:
        from .llm import _key_pool
        key = _key_pool.get() or config.GEMINI_API_KEY
    except Exception:
        key = config.GEMINI_API_KEY
    if not key:
        raise RuntimeError("Gemini TTS needs GEMINI_API_KEY.")
    voice = _voice_for("gemini", language, voice_choice)
    # A light style instruction keeps delivery natural and appropriately paced.
    style = ("Narrate warmly and clearly, like an engaging Indian teacher for a "
             "science short: ")
    body = {
        "contents": [{"parts": [{"text": style + text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{config.GEMINI_TTS_MODEL}:generateContent?key={key}")
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    # Pace TTS through the same rate limiter as text calls to avoid 429s.
    try:
        from .llm import _limiter
        _limiter.acquire()
    except Exception:
        pass
    try:
        resp = json.load(urllib.request.urlopen(req, timeout=120))
    except Exception as e:
        # Bench this key on rate-limit so retries/rotation use a different one.
        if "429" in str(e) or "quota" in str(e).lower() or "resource" in str(e).lower():
            try:
                from .llm import _key_pool
                _key_pool.bench(key, 65)
            except Exception:
                pass
        raise
    part = resp["candidates"][0]["content"]["parts"][0]
    inline = part.get("inlineData") or part.get("inline_data")
    pcm = base64.b64decode(inline["data"])
    mime = inline.get("mimeType") or inline.get("mime_type") or ""
    rate = 24000
    if "rate=" in mime:
        try:
            rate = int(mime.split("rate=")[1].split(";")[0])
        except Exception:
            pass
    wav_path = out_mp3.with_suffix(".wav")
    _pcm_to_wav(pcm, wav_path, rate)
    # Encode WAV -> MP3 so downstream muxing is unchanged.
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", str(wav_path), "-codec:a", "libmp3lame",
         "-b:a", "192k", str(out_mp3)],
        capture_output=True, text=True, timeout=120)
    wav_path.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_mp3.exists() or out_mp3.stat().st_size == 0:
        raise RuntimeError(f"Gemini TTS encode failed: {proc.stderr[-300:]}")
    return []  # Gemini TTS gives no word timings; captions use length-proportional timing


def _log(msg: str):
    line = f"[tts] {msg}"
    print(line)
    try:
        from .llm import _log_sink
        if _log_sink:
            _log_sink(line)
    except Exception:
        pass


def synth_narration(text: str, out_mp3: Path, language: str = "en",
                    voice_choice=None) -> list:
    """Render narration to MP3 for a language, using the chosen voice
    ('male'/'female'). Uses the configured engine with automatic fallback to Edge.

    Gemini TTS has a tight free-tier rate limit, so on a 429 we WAIT and retry a
    few times (keeping the good voice) before giving up to Edge."""
    import time
    engine = getattr(config, "TTS_ENGINE", "gemini")
    if engine == "gemini":
        tries = getattr(config, "TTS_GEMINI_RETRIES", 4)
        for attempt in range(tries):
            try:
                return _synth_gemini(text, out_mp3, language, voice_choice)
            except Exception as e:
                msg = str(e).lower()
                is_rate = "429" in msg or "too many requests" in msg or "quota" in msg or "resource" in msg
                if is_rate and attempt < tries - 1:
                    wait = min(60, 20 + 15 * attempt)
                    _log(f"Gemini TTS rate-limited - waiting {wait}s and retrying "
                         f"(attempt {attempt+1}/{tries}) to keep the natural voice")
                    time.sleep(wait)
                    continue
                _log(f"Gemini TTS failed ({str(e)[:100]}); using Edge voice for this track")
                break
    return _synth_edge(text, out_mp3, language, voice_choice)


def _fmt_ts(seconds: float) -> str:
    if seconds < 0:
        seconds = 0
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def _split_sentences(text: str) -> List[str]:
    import re
    parts = re.split(r"(?<=[.!?।])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _caption_segments(narration: str, words: List[dict], total_dur: float):
    """Return [(start, end, text)] timed to the real audio. Speech rate is
    near-constant, so each caption's time is proportional to preceding word count
    across the measured duration; refined with word boundaries when available."""
    sentences = _split_sentences(narration) or ([narration.strip()] if narration.strip() else [])
    if not sentences or total_dur <= 0:
        return []
    sent_wc = [max(1, len(s.split())) for s in sentences]
    total_wc = sum(sent_wc)
    starts, cum = [], 0
    for wc in sent_wc:
        starts.append(total_dur * cum / total_wc)
        cum += wc
    if len(words) >= max(4, int(total_wc * 0.5)):
        wi = 0
        for i in range(len(sentences)):
            if wi < len(words):
                starts[i] = words[wi]["start"]
            wi += sent_wc[i]
    ends = starts[1:] + [total_dur]
    segs = []
    for i, sent in enumerate(sentences):
        start, end = starts[i], ends[i]
        if end <= start:
            end = min(total_dur, start + 2.0)
        segs.append((start, end, sent.strip()))
    return segs


def _fmt_ts_srt(seconds: float) -> str:
    if seconds < 0:
        seconds = 0
    h = int(seconds // 3600); m = int((seconds % 3600) // 60)
    s = int(seconds % 60); ms = int(round((seconds - int(seconds)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_vtt_from_words(narration: str, words: List[dict], total_dur: float,
                         out_vtt: Path) -> Path:
    """Write a WebVTT caption file (used by the in-page player) synced to audio."""
    segs = _caption_segments(narration, words, total_dur)
    if not segs:
        out_vtt.write_text("WEBVTT\n", encoding="utf-8")
        return out_vtt
    lines = ["WEBVTT", ""]
    for start, end, text in segs:
        lines += [f"{_fmt_ts(start)} --> {_fmt_ts(end)}", text, ""]
    out_vtt.write_text("\n".join(lines), encoding="utf-8")
    return out_vtt


def write_srt_from_words(narration: str, words: List[dict], total_dur: float,
                         out_srt: Path) -> Path:
    """Write an .srt subtitle file for uploading to YouTube.

    Uses CRLF line endings and no BOM - YouTube's strict SRT parser rejects
    plain-LF files with "Unable to parse selected file"."""
    segs = _caption_segments(narration, words, total_dur)
    lines = []
    for i, (start, end, text) in enumerate(segs, 1):
        lines += [str(i), f"{_fmt_ts_srt(start)} --> {_fmt_ts_srt(end)}", text, ""]
    content = ("\r\n".join(lines) + "\r\n") if lines else ""
    out_srt.write_bytes(content.encode("utf-8"))  # utf-8, no BOM, CRLF
    return out_srt


def probe_duration(media: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(media),
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Hook sound effect: a short "whoosh -> pop" played at t=0 to catch scrollers
# on the frame-1 question. Synthesized with FFmpeg (no downloads/licensing),
# mixed UNDER the narration so the voice stays clear.
# ---------------------------------------------------------------------------
def make_hook_sfx(out_wav: Path) -> Path:
    """Generate a ~0.5s attention 'whoosh + pop' sound effect."""
    # Whoosh: pink noise, band-limited, quick fade in/out.
    # Pop: a short bright sine blip right after, with fast decay.
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "anoisesrc=d=0.45:c=pink:a=0.25",
        "-f", "lavfi", "-i", "sine=frequency=760:duration=0.18",
        "-filter_complex",
        "[0:a]highpass=f=300,lowpass=f=6000,afade=t=in:st=0:d=0.06,"
        "afade=t=out:st=0.22:d=0.22,volume=1.1[whoosh];"
        "[1:a]adelay=280|280,afade=t=out:st=0.04:d=0.14,volume=1.0[pop];"
        "[whoosh][pop]amix=inputs=2:duration=longest:normalize=0,"
        "aformat=sample_rates=44100:channel_layouts=stereo[sfx]",
        "-map", "[sfx]", str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not out_wav.exists():
        raise RuntimeError(f"SFX synth failed: {proc.stderr[-300:]}")
    return out_wav


def add_hook_sfx(narration_mp3: Path, out_mp3: Path, gain: float = 0.5) -> Path:
    """Mix the hook SFX in at t=0 UNDER the narration; return a new audio file.
    Falls back to copying the narration if anything fails (SFX is non-essential)."""
    try:
        sfx = out_mp3.with_name(out_mp3.stem + "_sfx.wav")
        make_hook_sfx(sfx)
        cmd = [
            "ffmpeg", "-y",
            "-i", str(narration_mp3),
            "-i", str(sfx),
            "-filter_complex",
            # narration at full volume; sfx ducked to `gain`, played at the very start.
            f"[1:a]volume={gain}[s];"
            "[0:a][s]amix=inputs=2:duration=first:normalize=0[a]",
            "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k", str(out_mp3),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        sfx.unlink(missing_ok=True)
        if proc.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 0:
            return out_mp3
    except Exception:
        pass
    # Fallback: no SFX, just use the narration unchanged.
    subprocess.run(["ffmpeg", "-y", "-i", str(narration_mp3), "-c", "copy", str(out_mp3)],
                   capture_output=True, text=True, timeout=60)
    return out_mp3


def mux(video: Path, audio: Path, out_mp4: Path) -> Path:
    """Combine video + audio so the animation stays in step with the narration.

    The model often makes the animation SHORTER than the spoken narration, which
    used to leave a long frozen/dark tail. Instead we TIME-STRETCH the animation to
    match the audio length (setpts) so every beat stays on screen while it's being
    spoken. A large deficit is stretched up to a cap, then any small remainder is
    filled by holding the last frame - so we never get a big dead screen.
    """
    v_dur = probe_duration(video)
    a_dur = probe_duration(audio)

    vfilter = None
    if v_dur > 0 and a_dur > v_dur + 0.3:
        # How much we must slow the video to fill the audio.
        stretch = a_dur / v_dur
        MAX_STRETCH = 3.0   # don't slow beyond 3x (would look unnatural)
        factor = min(stretch, MAX_STRETCH)
        vfilter = f"[0:v]setpts={factor:.4f}*PTS[vs]"
        stretched = v_dur * factor
        # If the cap left a remainder, freeze the last frame for the rest.
        remainder = a_dur - stretched
        if remainder > 0.1:
            vfilter += f";[vs]tpad=stop_mode=clone:stop_duration={remainder:.3f}[v]"
        else:
            vfilter = vfilter.replace("[vs]", "[v]")
        vmap = "[v]"
    elif a_dur > v_dur + 0.05:
        # tiny gap: just hold the last frame
        vfilter = f"[0:v]tpad=stop_mode=clone:stop_duration={a_dur - v_dur:.3f}[v]"
        vmap = "[v]"
    else:
        vmap = "0:v"

    cmd = ["ffmpeg", "-y", "-i", str(video), "-i", str(audio)]
    if vfilter:
        cmd += ["-filter_complex", vfilter, "-map", vmap, "-map", "1:a"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += [
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"FFmpeg mux failed:\n{proc.stderr[-1500:]}")
    return out_mp4
