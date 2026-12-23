"""Independent quality verifier with screenshot-by-screenshot review.

The verifier extracts a sequence of frames from the rendered video and sends
them (in order) to the vision model, which judges each frame the way a viewer
would - is it clear, are elements big enough, anything overlapping / cut off /
too small / crowded - then returns overall scores + specific, actionable
feedback for the next revision.

If the vision model is unavailable, it falls back to a code+timing review so the
pipeline still works.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List

import config
from .audio import probe_duration
from .llm import generate_json, generate_with_images, provider_status

_SYSTEM = (
    "You are a strict QA reviewer for Pi Lens educational shorts aimed at Indian "
    "JEE/NEET/board students watching on a phone. You review the actual frames of "
    "the video and demand clear, LARGE, uncluttered visuals. Small text, tiny "
    "shapes, overlapping or off-screen elements, or a near-empty screen are all "
    "failures. You return honest scores and concrete fixes."
)


def _extract_keyframes(video: Path, job_dir: Path, count: int = 8) -> List[str]:
    dur = probe_duration(video) or 18.0
    paths = []
    for i in range(count):
        t = max(0.15, dur * (i + 0.5) / count)
        out = job_dir / f"frame_{i:02d}.jpg"
        cmd = ["ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", str(video),
               "-frames:v", "1", "-q:v", "3", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and out.exists():
            paths.append(str(out))
    return paths


def verify(idea_title: str, narration: str, manim_code: str,
           video: Path, audio: Path, final_video: Path, job_dir: Path,
           enable_vision: bool = True) -> dict:
    """Return {approved, scores{sense,comprehension,sync,clarity}, feedback, metrics}."""
    v_dur = probe_duration(video)
    a_dur = probe_duration(audio)
    f_dur = probe_duration(final_video)
    sync_gap = abs(v_dur - a_dur)

    has_vision = provider_status().get("gemini", False)

    # ---- Screenshot-by-screenshot visual review (preferred) ----------------
    if has_vision:
        try:
            frames = _extract_keyframes(video, job_dir, count=8)
            if frames:
                prompt = f"""These are {len(frames)} frames, IN ORDER (start to end), from a
15-20s vertical educational short titled "{idea_title}" for Indian exam students.
Spoken narration: "{narration}"

Go frame by frame. For EACH frame check against these rules:
- OVERLAP (most important): look SPECIFICALLY at the title/header text at the top -
  is it sitting ON TOP of the diagram (touching or crossing any shape, circle,
  arrow)? The title MUST be clearly ABOVE the diagram with empty space between them.
  Also check: any text over a shape, two texts overlapping, or leftover symbols from
  an earlier step piled onto current content. ANY of these = automatic clarity
  FAIL (score 1-2), and say exactly which text overlaps which element.
- CUT-OFF TEXT: is any text or label running off the LEFT or RIGHT edge of the
  frame (letters clipped at the sides)? If yes, automatic clarity FAIL - tell the
  animator to shrink that text to fit the width or split it onto two lines.
- Is the MAIN element big - filling a large part of the width - or a small shape
  lost in empty space? (small/lonely = FAIL)
- Are there at most 2-3 distinct things, cleanly separated with space between them?
- Is the screen nearly empty or is there a placeholder like a bare "?" ? (FAIL)
- Does what's on screen actually EXPLAIN the concept for a student?

Then score the whole short 1-5 on:
- clarity: are visuals large, clean, uncluttered, phone-readable? (be HARSH - a
  tiny circle with a small symbol is a 1 or 2)
- sense: coherent sequence?
- comprehension: would a JEE/NEET/board student truly understand the concept?
- sync: do visuals plausibly match ~{v_dur:.0f}s of narration?

Return STRICT JSON:
{{
  "frame_notes": ["frame 1: ...", "frame 2: ...", ...],
  "scores": {{"clarity": n, "sense": n, "comprehension": n, "sync": n}},
  "approved": true/false,
  "feedback": "specific fixes for the Manim animation - especially exact things to
  enlarge, reposition, space out, or remove. Be concrete."
}}
Approve ONLY if clarity >= 4 AND every other score >= 4. Return only JSON."""
                verdict = generate_json_from_images(prompt, frames)
                verdict = _finalize(verdict, v_dur, a_dur, f_dur, sync_gap)
                verdict["review_mode"] = "vision"
                return verdict
        except Exception as e:
            # fall through to text review
            fallback_note = f"(vision review failed: {e})"
        else:
            fallback_note = ""
    else:
        fallback_note = "(vision model unavailable; text-only review)"

    # ---- Fallback: code + timing review ------------------------------------
    prompt = f"""Review this animated short from a first-time viewer's standpoint.
{fallback_note}

Title: {idea_title}
Narration: "{narration}"
Timing: video {v_dur:.1f}s, audio {a_dur:.1f}s, gap {sync_gap:.1f}s.

Manim code (judge whether elements are large and uncluttered):
{manim_code[:4000]}

Score 1-5 on clarity, sense, comprehension, sync. Return STRICT JSON:
{{"scores": {{"clarity": n, "sense": n, "comprehension": n, "sync": n}},
  "approved": true/false, "feedback": "concrete fixes, especially size/layout"}}
Approve only if clarity >= 4 and every score >= 4. Return only JSON."""
    verdict = generate_json(prompt, system=_SYSTEM)
    verdict = _finalize(verdict, v_dur, a_dur, f_dur, sync_gap)
    verdict["review_mode"] = "text"
    return verdict


def generate_json_from_images(prompt: str, image_paths: List[str]):
    """Vision call that returns parsed JSON."""
    from .llm import _extract_json
    raw = generate_with_images(prompt, image_paths)
    return _extract_json(raw)


def _finalize(verdict: dict, v_dur, a_dur, f_dur, sync_gap) -> dict:
    verdict.setdefault("scores", {})
    verdict.setdefault("approved", False)
    verdict.setdefault("feedback", "")
    verdict["metrics"] = {
        "video_s": round(v_dur, 2),
        "audio_s": round(a_dur, 2),
        "final_s": round(f_dur, 2),
        "sync_gap_s": round(sync_gap, 2),
    }
    return verdict
