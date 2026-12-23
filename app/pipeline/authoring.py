"""Turn a chosen idea into: a bilingual narration script (Indian English + Indian
Hindi sharing one beat timeline), a Manim build-prompt, and the Manim Python code.

Design principle for switchable languages: the VIDEO is language-neutral (big,
clear diagrams; minimal/no long text baked in). Spoken narration and on-screen
captions are delivered per-language as separate audio + caption (VTT) tracks that
the player swaps live. So we generate ONE beat timeline with both EN and HI text.
"""
from __future__ import annotations

import re
from typing import Optional

import config
from .llm import generate_json, generate_text

SCENE_NAME = "Short"

# ---------------------------------------------------------------------------
# Shared design principles - referenced by the storyboard, code, and validators
# so the whole pipeline optimises for the same thing: a clear, teachable short.
# ---------------------------------------------------------------------------
DESIGN_PRINCIPLES = """DESIGN PRINCIPLES (non-negotiable):
1. Canvas is 1080x1920 (9:16 vertical). Design and size everything for a TALL
   phone screen held in the hand - never design for 16:9 and crop. Manim's frame
   here is ~14.2 units tall, ~8 wide. Use the vertical space; keep content within
   x in [-3.3, 3.3] and y in [-6.0, 6.0] with padding.
2. Low visual complexity: at most 2-3 objects on screen at any moment. Shorts are
   watched small and fast - dense diagrams fail. Fade/replace before adding more.
3. GO BIG - fill the frame. The main diagram must occupy roughly the MIDDLE 70-80%
   of the tall frame's height (y from about -4.5 to +4.5), not a small cluster in
   the centre. Primary shapes: radius >= 3.0, squares/diagrams >= 5 units wide.
   Diagrams made of multiple parts (axes, lens, arrows) should span most of the
   width (x from about -3.2 to +3.2) and a big vertical range. After building a
   diagram group, scale it up to fill the space (e.g. group.scale_to_fit_height(9)
   or scale_to_fit_width(7)) and center it.
   TEXT MUST BE LARGE (phone-readable): body labels font_size >= 78, titles
   font_size >= 96, small annotations never below 60. Err bigger.
   BUT TEXT MUST NEVER RUN OFF THE SIDES. The usable width is ~7 units
   (x in [-3.3, 3.3]). After creating ANY Text/MathTex, immediately clamp its width:
       if label.width > 6.4: label.set(width=6.4)
   (a title may use up to 7.0). Prefer SHORT labels (1-3 words); if a phrase is long,
   split it into two lines with a line break "\\n" in the Text, then clamp. A single
   word that is still too wide must be shrunk with set(width=...). Every piece of
   text must sit fully inside the frame with margin - check each one.
   Never leave the top and bottom thirds empty with a tiny drawing.
4. Purposeful color & motion: every animation must ILLUSTRATE the concept, not
   decorate. If explaining scattering, literally show blue scattering more than
   red; if forces, show arrows pushing. No motion for its own sake.
5. Consistent visual language: once a color/shape means something (yellow =
   sunlight, blue circle = electron...), keep that mapping for the WHOLE video.
6. Every beat's animation maps to a narration beat. No animation plays that isn't
   explaining the thing being said at that moment.
7. Never use a bare '?' or placeholder as the main visual - always draw the real
   concept.
8. TEXT & MATH QUALITY: render ALL math, formulae, numbers, variables, units and
   symbols with MathTex/LaTeX - e.g. MathTex(r"d = s\\sqrt{2}"),
   MathTex(r"\\approx 7.07\\,\\text{cm}"). Never build a formula by placing several
   separate Text pieces side by side, and never put math symbols (√, ×, ≈, ², etc.)
   inside a Text(). Use Text() only for a short plain-language label or title, and
   keep the font consistent. Numbers with units go in MathTex too.
9. Connect labels to the diagram: if the formula uses a variable (e.g. s for a
   side), also label that variable ON the shape (a small MathTex next to the side)
   so the student sees what it refers to."""

# ---------------------------------------------------------------------------
# 1) Narration script - English + Hinglish, shared beat timeline
# ---------------------------------------------------------------------------
# NOTE: internally the two tracks are keyed "en" (English) and "hi" (Hinglish -
# conversational Hindi written in Roman/Latin script, mixed with common English
# terms, the way Indian students actually speak). Keys stay _en / _hi to avoid
# churn elsewhere; "_hi" now carries Hinglish text.
_SCRIPT_SYSTEM = (
    "You are a scriptwriter for Pi Lens, a YouTube channel for Indian students "
    "preparing for JEE, NEET and UPSC. Your ONE job: explain an exam concept so "
    "simply that a nervous student instantly gets it. Use plain, everyday words - "
    "short sentences, no jargon unless you immediately explain it, no showing off. "
    "Imagine a friendly senior explaining to a stressed junior the night before an "
    "exam. Hook in the first 2 seconds and end with a line that makes it stick. "
    "You write natural Indian English AND natural HINGLISH - conversational Hindi in "
    "Roman/Latin script mixed with everyday English words, exactly how these students "
    "actually talk (e.g. 'Chalo simple tarike se samajhte hain, tension mat lo')."
)


def build_script(idea_title: str, duration_band=(45, 60), tone_opener="") -> dict:
    """Return the script with a shared beat timeline:
    {
      "narration_en": English, "narration_hi": Hinglish (Roman script),
      "beats": [{"time", "visual", "caption_en", "caption_hi"}]
    }
    duration_band: (min_s, max_s) target length.
    tone_opener: a Hinglish opener style to start the hook with (or "" for auto).
    """
    lo, hi = int(duration_band[0]), int(duration_band[1])
    mid = (lo + hi) // 2
    # ~2.6 spoken words/sec; scale beats + words to the target length.
    words_lo, words_hi = int(mid * 2.3), int(mid * 2.9)
    beats_lo = max(5, mid // 7)
    beats_hi = max(beats_lo + 2, mid // 5)
    opener_line = (
        f'Open the Hinglish hook using this style/opener: "{tone_opener}" '
        f'(adapt it naturally to the topic). '
        if tone_opener else
        "Open with the strongest possible hook for the topic. "
    )

    prompt = f"""Topic: "{idea_title}"

Write a script for a {lo}-{hi} SECOND vertical animated short for Pi Lens.
Audience: Indian students preparing for JEE, NEET and UPSC. Many find these topics
hard, so SIMPLICITY IS THE #1 RULE:
- Use simple, everyday language a class-11 student easily understands.
- Short sentences. One idea at a time. Explain any technical term the moment you
  use it (in plain words or a quick everyday analogy).
- No dense jargon, no showing off. If a 15-year-old wouldn't follow it, rewrite it.

Tone: warm and encouraging. {opener_line}

RETENTION IS CRITICAL - these exact tactics made our 500+ view winners:
- PAIN-POINT HOOK in the first 3 seconds: open by naming a specific student
  FRUSTRATION, not a neutral fact. e.g. "Aufbau chart ratna band karo..." or
  "Single bond todna mushkil, par double bond kaise toot jaata hai?". Name the pain,
  then promise the easy fix.
- FRAME 1 ON-SCREEN QUESTION: the FIRST beat (time 0) must put a big, bold on-screen
  text QUESTION matching the hook (e.g. "Struggling with Aufbau?" / "Sigma vs Pi in
  30s?") so a scrolling viewer instantly sees the value. Put this exact short
  question in beat 0's caption_en/caption_hi and visual.
- USE A MNEMONIC OR ANALOGY: give one memorable shortcut or everyday analogy (our
  winners used "head-on hug vs side hug" for sigma/pi, and "S,S,PS,PS,DPS,DPS" for
  Aufbau). This is the payoff students screenshot and remember.
- FRONT-LOAD the answer in the first third; a viewer who leaves at 15s should still
  have gotten the trick. Cut all setup fat - brisk pace, every beat earns its place.
- End with a one-line takeaway they'll use in the exam. Clear over clever.

Produce ONE beat timeline of {beats_lo}-{beats_hi} beats used for BOTH language
tracks, so audio and captions swap without changing the animation. For each beat:
- time: approximate start second (spread across ~{lo}-{hi}s)
- visual: the on-screen VISUAL to animate. LANGUAGE-NEUTRAL and BIG: concrete
  shapes/arrows/diagrams and math via LaTeX-style formulae (e.g. d = s√2, H2O).
  Beat 0's visual is the bold on-screen question.
- caption_en: a short Indian-English caption (<= 6 words)
- caption_hi: the SAME caption in Hinglish (Roman script, <= 6 words)

Also write the full spoken narration in BOTH tracks (each ~{words_lo}-{words_hi}
words to fill {lo}-{hi}s, matching the beats):
- narration_en: natural Indian English
- narration_hi: natural HINGLISH in Roman/Latin script (NOT Devanagari) - mix Hindi
  and English the way students speak

Return STRICT JSON:
{{
  "narration_en": "...",
  "narration_hi": "...",
  "beats": [
    {{"time": 0, "visual": "...", "caption_en": "...", "caption_hi": "..."}}
  ]
}}
Return only JSON."""
    data = generate_json(prompt, system=_SCRIPT_SYSTEM)
    if "narration_en" not in data or "narration_hi" not in data:
        raise ValueError("Script generation missing narration.")
    data.setdefault("beats", [])
    return data


# ---------------------------------------------------------------------------
# 2) Storyboard - a structured, per-beat visual plan (validated before render)
# ---------------------------------------------------------------------------
_STORYBOARD_SYSTEM = (
    "You are an expert explainer-animator (think 3Blue1Brown) planning a vertical "
    "educational short. You design visuals that TEACH - concrete, big, and mapped "
    "to the narration - never decorative or placeholder."
)


import json as _json

# Size caps so storyboard prompts stay well under provider request limits even
# for long 45-60s multi-beat shorts.
_MAX_STORYBOARD_CHARS = 6000
_MAX_NARRATION_CHARS = 1200


def _compact(obj, limit: int) -> str:
    """Serialize a dict/list to compact JSON, capped to `limit` chars."""
    try:
        s = _json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        s = str(obj)
    return s if len(s) <= limit else s[:limit] + "...[trimmed]"


def build_storyboard(idea_title: str, script: dict, feedback: str = "") -> dict:
    beats_txt = "\n".join(
        f"- t={b.get('time', 0)}s | says: {b.get('caption_en','')} | idea: {b.get('visual','')}"
        for b in script.get("beats", [])
    )
    revise = f"\nA reviewer rejected the previous storyboard. Fix ALL of this:\n{(feedback or '')[:2500]}\n" if feedback else ""
    prompt = f"""Plan the visual storyboard for a 35-45s vertical short titled "{idea_title}"
for JEE/NEET/board students.

Narration (English): \"\"\"{script.get('narration_en','')[:_MAX_NARRATION_CHARS]}\"\"\"
Beats:
{beats_txt}
{revise}
{DESIGN_PRINCIPLES}

For EACH beat, specify concretely how to TEACH that exact idea on screen. Be
CONCISE - short phrases, not sentences - so the whole JSON stays compact and is
never cut off:
- objects: 1-3 Manim Mobjects, each a short phrase with size + position
  (e.g. "Circle r=2 at (0,1)=Sun").
- action: brief - the animation + which narration idea it shows.
- color_map: what each color means (consistent across beats).

Return STRICT, COMPLETE, COMPACT JSON (keep it short enough to finish fully):
{{
  "color_map": {{"yellow": "sunlight"}},
  "beats": [
    {{"time": 0, "objects": ["Circle r=2 at (0,1)=Sun"], "action": "fade in Sun"}}
  ]
}}
Return only JSON."""
    # Retry until we get a storyboard with real beats (guard against a truncated
    # response that parses to an empty plan).
    data = {}
    for _ in range(2):
        data = generate_json(prompt, system=_STORYBOARD_SYSTEM)
        if isinstance(data, dict) and data.get("beats"):
            return data
    data.setdefault("beats", [])
    return data


_SB_REVIEW_SYSTEM = (
    "You are a strict pre-production reviewer for Pi Lens shorts. You reject plans "
    "that would confuse a student, use tiny or placeholder visuals, put too much on "
    "screen, or animate things that don't explain the narration. You are hard to please."
)


def review_storyboard(idea_title: str, script: dict, storyboard: dict) -> dict:
    """Validate the PLAN before rendering. Returns {approved, feedback}."""
    prompt = f"""Review this storyboard BEFORE we spend a render on it.

Topic: "{idea_title}"
Narration (English): "{script.get('narration_en','')[:_MAX_NARRATION_CHARS]}"

Storyboard JSON:
{_compact(storyboard, _MAX_STORYBOARD_CHARS)}

{DESIGN_PRINCIPLES}

Judge honestly:
- Will a student actually UNDERSTAND the concept from these visuals? (not just see shapes)
- Is every object BIG enough for a phone, and are there <= 3 on screen per beat?
- Does every animation map to what the narration says at that beat?
- Is the color/shape language consistent and meaningful?
- Any placeholder/"?" visuals or empty screens? (must be none)

Return STRICT JSON:
{{"approved": true/false,
  "feedback": "specific, concrete changes to the storyboard if not approved"}}
Approve ONLY if a student would clearly understand it. Return only JSON."""
    v = generate_json(prompt, system=_SB_REVIEW_SYSTEM)
    v.setdefault("approved", False)
    v.setdefault("feedback", "")
    return v


# ---------------------------------------------------------------------------
# 3) Manim code
# ---------------------------------------------------------------------------
_CODE_SYSTEM = (
    "You are a senior Manim Community engineer (target the installed version). "
    "You output ONLY valid, self-contained Python that renders on the first try. "
    "No markdown, no prose."
)

_CODE_RULES = f"""{DESIGN_PRINCIPLES}

*** NO OVERLAP - THE #1 RULE (follow this exact structure) ***
Overlapping text/leftover shapes are the most common failure. Prevent them
mechanically, not by hoping:

1) CLEAR BETWEEN BEATS. Each beat's visuals must be removed before the next beat
   begins. Structure construct() as one beat per block, and between blocks fade
   EVERYTHING out:
       self.play(*[FadeOut(m) for m in self.mobjects], run_time=0.4)
   Do this at the end of every beat except the last. Never let a previous beat's
   objects remain on screen while the next beat draws.

2) FIXED TITLE ZONE - titles/labels MUST NEVER touch the diagram. The frame has
   two hard bands:
     - TITLE BAND: the top, y from +7 down to +4.5. Any beat title/header goes here.
     - DIAGRAM BAND: y from +4 down to -6. The diagram lives ENTIRELY here.
   Recipe (use exactly this pattern for a beat with a title):
       title = Text("...", font_size=90).to_edge(UP, buff=0.6)   # sits in title band
       diagram = VGroup(...)                     # build all diagram pieces
       diagram.scale_to_fit_height(8)            # big
       diagram.next_to(title, DOWN, buff=0.8)    # PLACED BELOW the title, never over it
   Because you use next_to(title, DOWN), the diagram can NEVER overlap the title.
   NEVER move a diagram to ORIGIN/center when there is a title - always next_to the
   title. If a beat has NO title, center the diagram at ORIGIN.
   A caption/label describing part of a shape goes BESIDE or BELOW that shape
   (label.next_to(shape, DOWN, buff=0.4)), never on top of it.

3) GROUP + ARRANGE, don't hand-place overlapping pieces. Build related items in a
   VGroup and arrange with spacing so nothing collides:
       grp = VGroup(a, b, c).arrange(DOWN, buff=0.6)
   For a labeled shape, use VGroup(shape, label).arrange(DOWN, buff=0.5).

4) Scale the focal diagram to fill the diagram band (scale_to_fit_height(8)), then
   place it: next_to(title, DOWN, buff=0.8) if there's a title, else move_to(ORIGIN).
   Double-check nothing you draw ends up between y=+4.5 and +7 except the title.

TECHNICAL requirements:
- Manim Community (recent, v0.18+) API only. `from manim import *` at top.
- Define exactly one Scene subclass (any clear name) with a `construct(self)` method.
- The render uses -r {config.VIDEO_WIDTH},{config.VIDEO_HEIGHT}.
- Faithfully implement the approved storyboard beat by beat, keeping the planned
  sizes and the color_map - but ALWAYS obey the no-overlap structure above.
- Keep visuals language-neutral (symbols, arrows, numbers, MathTex formulae). The
  spoken narration and captions are added separately - don't bake sentences in.
- Match the TOTAL runtime given in the timing instruction above. Control pacing with run_time and self.wait().
- Only built-in Mobjects/animations. NO external images/SVG/files/network, NO
  ImageMobject. Math via MathTex, short words via Text.
- USE ONLY THESE SAFE 2D MOBJECTS: Circle, Dot, Ellipse, Square, Rectangle,
  RoundedRectangle, Triangle, Polygon, Line, Arrow, DoubleArrow, Arc, Annulus,
  Text, MathTex, Axes, NumberPlane, Brace, VGroup. This is a 2D Scene - do NOT use
  any 3D object (Cone, Sphere, Cube, Cylinder, Prism, Surface) or ThreeDScene.
  Represent 3D-ish things in 2D (a flame = a Triangle/Polygon, a ball = a Circle).
- Pass only valid constructor args: `radius=` is ONLY for Circle/Dot/Arc/Annulus;
  use `side_length=` for Square, `width=`/`height=` for Rectangle. Never pass
  `radius=` to anything else. When unsure, build the shape with its documented args.
- NEVER call point methods (.get_start/.get_end/.get_center is OK) or point-based
  animations on a VGroup or an EMPTY mobject:
    * GrowArrow / GrowFromCenter take a SINGLE Arrow/shape, NOT a VGroup. To animate
      a group of arrows, use self.play(*[GrowArrow(a) for a in arrows]) or
      self.play(Create(arrows)).
    * Don't call .get_start()/.get_end() on a VGroup() or any mobject you haven't
      given geometry. Build each Line/Arrow from explicit points or from .get_center()
      of real shapes, e.g. Arrow(a.get_right(), b.get_left()).
    * Animate a VGroup with Create/FadeIn/Write/Transform - not GrowArrow.
- Dark background (self.camera.background_color = "#0d0d0d").
- Headless, no assets, no `if __name__ == "__main__"`.
"""


def build_manim_code(idea_title: str, script: dict, storyboard: dict,
                     target_dur: float = 40.0) -> str:
    target = max(10.0, min(95.0, float(target_dur)))
    n_beats = max(1, len(storyboard.get("beats", [])) or len(script.get("beats", [])))
    per_beat = target / n_beats
    timing = (
        f"CRITICAL TIMING - THE ANIMATION MUST LAST ~{target:.0f} SECONDS TOTAL.\n"
        f"There are about {n_beats} beats, so each beat must stay on screen for "
        f"roughly {per_beat:.1f} seconds while its narration is spoken. This is the "
        f"#1 cause of bad output: animations that finish in 10-25s leave the rest of "
        f"the video as a dead frozen screen while narration continues. DO NOT let "
        f"that happen.\n"
        f"For EACH beat: after the draw animation, hold it with an explicit "
        f"self.wait(...) so the beat's total time (run_time + wait) is about "
        f"{per_beat:.1f}s. Sum of ALL run_time + self.wait across the whole scene "
        f"must be {target:.0f}s (never less than {target*0.85:.0f}s, never over {target+3:.0f}s). "
        f"Use generous self.wait() values - a beat that draws in 1.5s should then "
        f"wait ~{max(1.0, per_beat-1.5):.1f}s before moving on."
    )
    prompt = f"""Build the Manim scene for "{idea_title}" implementing this APPROVED storyboard.

Storyboard JSON:
{_compact(storyboard, _MAX_STORYBOARD_CHARS)}

{timing}

{_CODE_RULES}

Output ONLY the complete Python file content. Keep the scene compact enough to
fit in one response - do not get cut off. End with the scene fully closed."""
    for _ in range(2):
        code = _clean_code(generate_text(prompt, system=_CODE_SYSTEM))
        if not _looks_truncated(code):
            return code
    return code


def _looks_truncated(code: str) -> bool:
    if "class " not in code or "def construct" not in code:
        return True
    n_plays = code.count("self.play(") + code.count("self.wait(") + code.count("self.add(")
    if n_plays < 2:
        return True
    stripped = code.rstrip()
    if re.search(r"(\bself|[\(\[\{,+\-=]|self\.)$", stripped):
        return True
    return False


# Size caps so repair/improve prompts never blow past request/context limits.
_MAX_CODE_CHARS = 14000   # room for a full 45-60s multi-beat scene
_MAX_ERR_CHARS = 1200
_MAX_FEEDBACK_CHARS = 2500


def _essential_error(error_log: str) -> str:
    """Pull the meaningful error lines out of a noisy Manim stderr dump."""
    if not error_log:
        return ""
    lines = error_log.strip().splitlines()
    keep = [ln for ln in lines
            if re.search(r"(Error|Exception|Traceback|line \d+|invalid|not defined|"
                         r"unexpected|no attribute|takes|missing)", ln, re.I)]
    text = "\n".join(keep[-25:]) if keep else "\n".join(lines[-25:])
    return text[-_MAX_ERR_CHARS:]


def repair_manim_code(bad_code: str, error_log: str, idea_title: str) -> str:
    err = _essential_error(error_log)
    hint = ""
    low = err.lower()
    if "unexpected keyword argument" in low or "got an unexpected" in low or "positional argument" in low:
        hint = ("\nThis is a WRONG-ARGUMENT error: a Mobject was created with an arg it "
                "doesn't accept. Replace it with a valid 2D mobject and correct args "
                "(radius= only for Circle/Dot/Arc; side_length= for Square; width/height "
                "for Rectangle). Do NOT use any 3D object (Cone/Sphere/Cube/Cylinder) - "
                "represent it in 2D instead.\n")
    elif "no points" in low or "get_start" in low or "get_end" in low:
        hint = ("\nThis is a NO-POINTS error: a point method/animation was called on a "
                "VGroup or an empty mobject. Fixes: GrowArrow takes a SINGLE Arrow (for a "
                "group use self.play(*[GrowArrow(a) for a in grp]) or Create(grp)); never "
                "call .get_start()/.get_end() on a VGroup() or empty mobject - build "
                "Lines/Arrows from explicit points or .get_center()/.get_edge of real "
                "shapes; animate groups with Create/FadeIn/Write, not GrowArrow.\n")
    prompt = f"""The following Manim scene for "{idea_title}" FAILED to render.

--- CODE ---
{bad_code[:_MAX_CODE_CHARS]}

--- ERROR (key lines) ---
{err}
{hint}
Fix the code so it renders cleanly. {_CODE_RULES}
Output ONLY the corrected full Python file."""
    code = generate_text(prompt, system=_CODE_SYSTEM)
    return _clean_code(code)


def improve_manim_code(code: str, feedback: str, idea_title: str) -> str:
    """Apply reviewer feedback (esp. clarity/size/layout) to the scene."""
    prompt = f"""Improve this Manim scene for "{idea_title}" based on reviewer feedback
from someone who watched it frame by frame.

Reviewer feedback:
{(feedback or '')[:_MAX_FEEDBACK_CHARS]}

--- CURRENT CODE ---
{code[:_MAX_CODE_CHARS]}

Apply EVERY point of the feedback, especially anything about elements being too
small, overlapping, off-screen, cluttered, or unclear. {_CODE_RULES}
Output ONLY the corrected full Python file."""
    return _clean_code(generate_text(prompt, system=_CODE_SYSTEM))


# Injected safety net: auto-clamp every Text/MathTex so it can NEVER run off the
# sides of the 9:16 frame, regardless of what the model wrote. Runs at import time
# inside the generated scene, wrapping the constructors to shrink oversize text.
_WIDTH_GUARD = '''
# --- auto-injected: keep all text inside the vertical frame (no side cut-off) ---
try:
    _MAX_TEXT_W = 7.0   # usable width ~7 units for a 9:16 frame
    def _clamp_width(mob, maxw=_MAX_TEXT_W):
        try:
            if mob.width > maxw:
                mob.scale_to_fit_width(maxw)
        except Exception:
            pass
        return mob
    for _cls in (Text, MathTex, Tex, MarkupText):
        _orig_init = _cls.__init__
        def _make(orig):
            def _init(self, *a, **k):
                orig(self, *a, **k)
                _clamp_width(self)
            return _init
        _cls.__init__ = _make(_orig_init)
except Exception:
    pass
# --- end auto-injected ---
'''


def _clean_code(text: str) -> str:
    text = text.strip()
    fence = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    if "from manim import" not in text:
        text = "from manim import *\n\n" + text
    # Insert the width guard right after the manim import line.
    lines = text.split("\n")
    out, inserted = [], False
    for ln in lines:
        out.append(ln)
        if not inserted and ln.strip().startswith("from manim import"):
            out.append(_WIDTH_GUARD)
            inserted = True
    if not inserted:
        out.insert(0, _WIDTH_GUARD)
    return "\n".join(out)
