"""Render Manim code to an MP4, with a self-repair loop on failure.

Runs the manim CLI in a subprocess for isolation. On error, the stderr is fed
back to the LLM to fix the code, up to config.MAX_RENDER_REPAIRS times.
The scene class name is auto-detected from the code (no fixed name assumed).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import config
from .authoring import repair_manim_code


def _write_scene(job_dir: Path, code: str) -> Path:
    scene_file = job_dir / "scene.py"
    scene_file.write_text(code, encoding="utf-8")
    return scene_file


def _detect_scene_names(code: str) -> List[str]:
    """Find all `class X(Scene...)` names defined in the code."""
    names = re.findall(r"^\s*class\s+(\w+)\s*\(([^)]*)\)\s*:", code, re.MULTILINE)
    scenes = [n for (n, bases) in names if "Scene" in bases]
    return scenes or [n for (n, _b) in names]


def _run_manim(scene_file: Path, job_dir: Path, scene_name: Optional[str]
               ) -> Tuple[bool, str, Optional[Path]]:
    out_name = "short"
    cmd = [
        sys.executable, "-m", "manim",
        config.MANIM_QUALITY,
        "-r", f"{config.VIDEO_WIDTH},{config.VIDEO_HEIGHT}",
        "--fps", str(config.FPS),
        "--format", "mp4",
        "--media_dir", str(job_dir / "media"),
        "-o", out_name,
        str(scene_file),
    ]
    if scene_name:
        cmd.append(scene_name)   # if omitted, manim renders all scenes it finds
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=600, cwd=str(job_dir)
        )
    except subprocess.TimeoutExpired:
        return False, "Manim render timed out after 600s.", None

    log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        return False, log, None

    mp4s = list((job_dir / "media").rglob(f"{out_name}.mp4"))
    if not mp4s:
        mp4s = list((job_dir / "media").rglob("*.mp4"))
    if not mp4s:
        return False, log + "\n[No MP4 produced]", None
    # newest mp4 wins
    mp4s.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return True, log, mp4s[0]


def render_with_repair(job_dir: Path, code: str, idea_title: str,
                       log_cb: Optional[Callable[[str], None]] = None
                       ) -> Tuple[Path, str]:
    def emit(msg: str):
        if log_cb:
            log_cb(msg)

    current = code
    last_log = ""
    for attempt in range(1, config.MAX_RENDER_REPAIRS + 2):
        scene_file = _write_scene(job_dir, current)
        scenes = _detect_scene_names(current)
        scene_name = scenes[0] if scenes else None
        emit(f"Rendering (attempt {attempt}"
             + (f", scene '{scene_name}'" if scene_name else "") + ")...")
        ok, log, mp4 = _run_manim(scene_file, job_dir, scene_name)
        last_log = log
        (job_dir / f"render_attempt_{attempt}.log").write_text(log, encoding="utf-8")
        if ok and mp4:
            emit("Render succeeded.")
            return mp4, current
        if attempt > config.MAX_RENDER_REPAIRS:
            break
        emit("Render failed - asking the model to fix the code...")
        current = repair_manim_code(current, log, idea_title)

    raise RuntimeError(
        f"Manim render failed after {config.MAX_RENDER_REPAIRS} repair attempts.\n"
        f"Last log tail:\n{last_log[-1500:]}"
    )
