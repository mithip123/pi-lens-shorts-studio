"""Pi Lens promotional outro appended to every short.

Renders a ~5s branded end-card (CTA message + animated Pi Lens logo) as its own
Manim scene, then concatenates it after the main animation. Kept separate from
the AI-generated body so branding is always consistent and reliable.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import config

_LOGO = config.BASE_DIR / "app" / "assets" / "pilens_logo.png"

OUTRO_CTA = (
    "Preparing for competitive exams like JEE, NEET and UPSC?\n"
    "Study smarter with Pi Lens on YouTube.\n"
    "(Link in the description)"
)

_OUTRO_SCENE = '''from manim import *

class Outro(Scene):
    def construct(self):
        self.camera.background_color = "#0d0d0d"
        logo = ImageMobject(r"{logo}")
        logo.height = 2.9
        logo.move_to(UP * 3.4)

        header = Text(
            "Preparing for JEE, NEET & UPSC?",
            font_size=50, color=WHITE, weight=BOLD,
        ).move_to(UP * 1.1)

        # --- CTA 1: Subscribe ---
        sub_icon = RoundedRectangle(width=3.4, height=1.0, corner_radius=0.5,
                                    fill_color="#FF0000", fill_opacity=1, stroke_width=0)
        sub_label = Text("SUBSCRIBE", font_size=40, color=WHITE, weight=BOLD)
        sub_btn = VGroup(sub_icon, sub_label)
        sub_line = Text("for daily JEE / NEET / UPSC tricks",
                        font_size=36, color="#FFE600")
        sub = VGroup(sub_btn, sub_line).arrange(DOWN, buff=0.4).move_to(DOWN * 0.6)

        # --- CTA 2: Download Pi Lens ---
        dl1 = Text("Study smarter with Pi Lens",
                   font_size=40, color=WHITE, weight=BOLD)
        dl2 = Text("Download free - link in description",
                   font_size=32, color="#a3a3a3")
        dl = VGroup(dl1, dl2).arrange(DOWN, buff=0.3).move_to(DOWN * 3.6)

        self.play(FadeIn(logo, scale=0.85), run_time=0.8)
        self.play(FadeIn(header, shift=UP * 0.3), run_time=0.6)
        self.play(FadeIn(sub, shift=UP * 0.2), run_time=0.7)
        self.play(sub_btn.animate.scale(1.08), run_time=0.5, rate_func=there_and_back)
        self.play(FadeIn(dl, shift=UP * 0.2), run_time=0.7)
        self.play(logo.animate.scale(1.05), run_time=0.9, rate_func=there_and_back)
        self.wait(1.0)
'''


def _render_outro(job_dir: Path) -> Path:
    scene_file = job_dir / "outro_scene.py"
    scene_file.write_text(_OUTRO_SCENE.format(logo=str(_LOGO)), encoding="utf-8")
    cmd = [
        sys.executable, "-m", "manim", config.MANIM_QUALITY,
        "-r", f"{config.VIDEO_WIDTH},{config.VIDEO_HEIGHT}", "--fps", str(config.FPS),
        "--format", "mp4", "--media_dir", str(job_dir / "outro_media"),
        "-o", "outro", str(scene_file), "Outro",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=str(job_dir))
    mp4s = list((job_dir / "outro_media").rglob("outro.mp4"))
    if proc.returncode != 0 or not mp4s:
        raise RuntimeError(f"Outro render failed:\n{(proc.stdout + proc.stderr)[-800:]}")
    return mp4s[0]


def append_outro(main_video: Path, job_dir: Path, out_path: Path) -> Path:
    """Concatenate the branded outro after `main_video`, re-encoding to a uniform
    stream so the join is clean. Returns out_path (falls back to copying the main
    video if the outro can't be produced)."""
    try:
        outro = _render_outro(job_dir)
    except Exception as e:
        print(f"[outro] could not render outro ({str(e)[:120]}); shipping without it.")
        subprocess.run(["ffmpeg", "-y", "-i", str(main_video), "-c", "copy", str(out_path)],
                       capture_output=True, text=True, timeout=120)
        return out_path

    # The main video has audio, the outro is silent. Add a silent audio track for
    # the outro, then concat both (video+audio) into one continuous stream.
    cmd = [
        "ffmpeg", "-y",
        "-i", str(main_video),
        "-f", "lavfi", "-t", "6", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-i", str(outro),
        "-filter_complex",
        "[0:v]format=yuv420p,setsar=1[v0];"
        "[2:v]format=yuv420p,setsar=1[v1];"
        "[v0][0:a][v1][1:a]concat=n=2:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not out_path.exists():
        print(f"[outro] concat failed ({proc.stderr[-300:]}); shipping without outro.")
        subprocess.run(["ffmpeg", "-y", "-i", str(main_video), "-c", "copy", str(out_path)],
                       capture_output=True, text=True, timeout=120)
    return out_path
