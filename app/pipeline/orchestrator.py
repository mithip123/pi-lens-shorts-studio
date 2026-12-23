"""End-to-end job runner. Streams progress and writes a bilingual short package
into data/videos/: one animation rendered once, then delivered in BOTH Indian
English and Hinglish (each its own audio + captions), switchable in the player.

Flow:
  bilingual script -> manim brief -> manim code -> render(+repair)
  -> screenshot-by-screenshot quality review -> (improve & re-render if needed)
  -> for each language: TTS audio + VTT captions + mux -> deliver both.
"""
from __future__ import annotations

import shutil
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import config
from . import ideas as ideas_mod
from .audio import (add_hook_sfx, mux, probe_duration, synth_narration,
                    write_srt_from_words, write_vtt_from_words)
from .authoring import (build_manim_code, build_script, build_storyboard,
                        improve_manim_code, review_storyboard)
from .llm import CallBudget
from .outro import append_outro
from .promo import build_metadata, build_thumbnail
from .render import render_with_repair
from .verify import verify


@dataclass
class JobState:
    job_id: str
    title: str
    enable_vision: bool = True
    # Per-short parameters (from the UI).
    duration_band: tuple = (45, 60)   # (min_s, max_s)
    voice_choice: str = "male"        # "male" | "female"
    tone_opener: str = ""             # Hinglish opener text, "" = auto
    status: str = "queued"        # queued|running|done|error
    steps: list = field(default_factory=list)     # [{msg, t}] with elapsed seconds
    logs: list = field(default_factory=list)      # detailed log lines [{line, t}]
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    # Delivered assets, per language.
    outputs: dict = field(default_factory=dict)  # {"en": {video, captions}, "hi": {...}}
    verdict: Optional[dict] = None
    error: Optional[str] = None

    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        end = self.finished_at or time.time()
        return round(end - self.started_at, 1)


def run_job(state: JobState, log_cb: Callable[[str], None]) -> None:
    state.started_at = time.time()

    def _elapsed():
        return round(time.time() - state.started_at, 1)

    def step(msg: str):
        state.steps.append({"msg": msg, "t": _elapsed()})
        state.logs.append({"line": f"[step] {msg}", "t": _elapsed()})
        log_cb(msg)

    def log(line: str):
        state.logs.append({"line": line, "t": _elapsed()})

    # Surface LLM rate-limit/backoff waits in the live logs so slowness is visible.
    from .llm import set_log_sink
    set_log_sink(log)

    try:
      with CallBudget(config.LLM_MAX_CALLS_PER_JOB):
        state.status = "running"
        job_dir = config.WORK_DIR / state.job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        step("Writing the script...")
        script = build_script(state.title, state.duration_band, state.tone_opener)
        (job_dir / "script.json").write_text(str(script), encoding="utf-8")
        narration_en = script.get("narration_en", "")
        narration_hi = script.get("narration_hi", "")
        beats = script.get("beats", [])

        # ---- Storyboard: plan the visuals, then validate the PLAN before render
        step("Storyboarding the visuals...")
        storyboard = build_storyboard(state.title, script)
        for sb_round in range(1, config.MAX_STORYBOARD_ROUNDS + 1):
            step(f"Reviewing the plan for clarity (round {sb_round})...")
            sb_review = review_storyboard(state.title, script, storyboard)
            if sb_review.get("approved"):
                step("Storyboard approved.")
                break
            if sb_round == config.MAX_STORYBOARD_ROUNDS:
                step("Proceeding with best storyboard so far.")
                break
            step("Revising the storyboard from reviewer feedback...")
            storyboard = build_storyboard(state.title, script, sb_review.get("feedback", ""))
        (job_dir / "storyboard.json").write_text(str(storyboard), encoding="utf-8")

        # ---- Synthesize narration FIRST so audio drives all timing ------------
        # Only the enabled languages (config.LANGUAGES) are produced - currently
        # Hinglish only. The animation is timed to match the audio length, and
        # captions are timed from real word boundaries so everything stays in sync.
        langs = [l for l in config.LANGUAGES if l in ("en", "hi")] or ["hi"]
        narrations = {"en": narration_en, "hi": narration_hi}
        labels = {"en": "English", "hi": "Hinglish"}
        audio = {}
        for lang in langs:
            step(f"Synthesizing {labels[lang]} narration...")
            audio_path = job_dir / f"narration_{lang}.mp3"
            words = synth_narration(narrations[lang], audio_path, lang, state.voice_choice)
            audio[lang] = {"path": audio_path, "words": words,
                           "dur": probe_duration(audio_path), "narration": narrations[lang]}

        # The single silent animation is timed to the LONGEST enabled track so no
        # audio gets cut off; capped at the chosen duration band's max (+small margin).
        dur_cap = float(state.duration_band[1]) + 5.0
        target_dur = min(dur_cap, max(a["dur"] for a in audio.values()))
        step(f"Generating Manim code (~{target_dur:.0f}s to match the narration)...")
        code = build_manim_code(state.title, script, storyboard, target_dur)

        # ---- Render + screenshot-by-screenshot quality loop on silent video --
        verdict = None
        video_path = None
        for iteration in range(1, config.MAX_QUALITY_ITERATIONS + 1):
            step(f"Rendering the animation (round {iteration})...")
            video_path, code = render_with_repair(job_dir, code, state.title, log)

            step("Reviewing the video frame by frame for clarity...")
            verdict = verify(
                state.title, narration_en, code, video_path, video_path,
                video_path, job_dir, enable_vision=state.enable_vision,
            )
            state.verdict = verdict
            step(f"Review ({verdict.get('review_mode','?')}): "
                 f"scores={verdict.get('scores', {})} approved={verdict.get('approved')}")

            if verdict.get("approved") or iteration == config.MAX_QUALITY_ITERATIONS:
                break
            step("Applying reviewer feedback to make visuals clearer...")
            code = improve_manim_code(code, verdict.get("feedback", ""), state.title)

        v_dur = probe_duration(video_path)

        # ---- Build deliverables for each enabled language ---------------------
        for lang in langs:
            label = labels[lang]
            a = audio[lang]

            step(f"Writing {label} captions (VTT + SRT, synced to the voice)...")
            cap_dur = max(v_dur, a["dur"])
            vtt_path = config.VIDEO_DIR / f"{state.job_id}_{lang}.vtt"
            srt_path = config.VIDEO_DIR / f"{state.job_id}_{lang}.srt"
            write_vtt_from_words(a["narration"], a["words"], cap_dur, vtt_path)
            write_srt_from_words(a["narration"], a["words"], cap_dur, srt_path)

            # Add the hook SFX (whoosh+pop at t=0) under the narration to catch
            # scrollers on the frame-1 question.
            audio_track = a["path"]
            if getattr(config, "HOOK_SFX", True):
                step(f"Adding hook sound effect ({label})...")
                sfx_track = job_dir / f"narration_{lang}_sfx.mp3"
                add_hook_sfx(a["path"], sfx_track, gain=getattr(config, "HOOK_SFX_GAIN", 0.5))
                audio_track = sfx_track

            step(f"Combining {label} audio with the animation...")
            body = job_dir / f"body_{lang}.mp4"
            mux(video_path, audio_track, body)

            step(f"Adding the Pi Lens outro ({label})...")
            combined = config.VIDEO_DIR / f"{state.job_id}_{lang}.mp4"
            append_outro(body, job_dir, combined)

            state.outputs[lang] = {
                "video": f"/videos/{state.job_id}_{lang}.mp4",
                "captions": f"/videos/{state.job_id}_{lang}.vtt",
                "srt": f"/videos/{state.job_id}_{lang}.srt",
            }

        # ---- Promo metadata + thumbnail (once per short) ----------------------
        step("Writing the YouTube title & description...")
        try:
            meta = build_metadata(state.title, narration_en)
            state.outputs["meta"] = meta
        except Exception as e:
            log(f"metadata generation failed: {e}")

        step("Creating the thumbnail...")
        try:
            thumb_png = config.VIDEO_DIR / f"{state.job_id}_thumb.png"
            build_thumbnail(video_path, state.title, job_dir, thumb_png)
            state.outputs["thumbnail"] = f"/videos/{state.job_id}_thumb.png"
        except Exception as e:
            log(f"thumbnail generation failed: {e}")

        ideas_mod.mark_used(state.title)
        state.finished_at = time.time()
        state.status = "done"
        step(f"Done in {state.elapsed():.0f}s. Video, outro, title/description and thumbnail are ready.")
    except Exception as e:
        state.finished_at = time.time()
        state.status = "error"
        state.error = f"{e}\n{traceback.format_exc()[-1200:]}"
        step(f"Error: {e}")
