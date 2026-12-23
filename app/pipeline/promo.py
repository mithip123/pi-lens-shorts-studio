"""YouTube promo metadata (title + description) and thumbnail for each short.

Title/description are written by the LLM for Pi Lens's funnel, always including
the Play Store link. The thumbnail is a snapshot from the short with a bold
overlay title (rendered via Manim over the frame).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import config
from .audio import probe_duration
from .llm import generate_json

# Pi Lens OneLink (attribution/tracking) - counts installs driven by these shorts.
PLAYSTORE_URL = "https://pi-lens.onelink.me/4jfH/bmeeqp56"
YT_CHANNEL = "https://www.youtube.com/@pi-lens/shorts"

_SYSTEM = (
    "You write high-performing YouTube Shorts metadata for Pi Lens, PhysicsWallah's "
    "study app for JEE/NEET/CUET/UPSC aspirants. Titles are punchy and curiosity-driven "
    "(<= 90 chars, may use 1-2 tasteful emojis). Descriptions hook the viewer, explain "
    "the concept value, and drive app installs.\n"
    "Our best-performing titles followed two patterns, so prefer these:\n"
    "  (A) Curiosity question about an everyday thing: 'Why Diamonds Sparkle? 💎', "
    "'Why Does Ice Float? 🧊'.\n"
    "  (B) Speed/trick promise: '[Concept] in 30 Seconds! ⚡', 'NEET Trick: [X] Made "
    "Easy! 🧬'.\n"
    "Put the hook FIRST in the title (before any hashtags)."
)


def build_metadata(idea_title: str, narration_en: str) -> dict:
    prompt = f"""Write YouTube Shorts metadata for a Pi Lens educational short.

Topic: "{idea_title}"
Narration (for context): "{narration_en[:600]}"

Use one of the two proven title patterns: a curiosity 'Why...?' question about an
everyday phenomenon, OR a '[concept] in 30 seconds / exam trick' promise. Lead with
the hook; put #Shorts and tags at the end.

Return STRICT JSON:
{{
  "title": "catchy Shorts title, <= 90 chars, hook first, include #Shorts",
  "description": "2-3 punchy lines about the concept and why it matters for the exam",
  "hashtags": ["#JEE", "#NEET", ...]  // 6-10 relevant tags
}}
Return only JSON."""
    data = generate_json(prompt, system=_SYSTEM)
    title = (data.get("title") or idea_title).strip()
    desc_body = (data.get("description") or "").strip()
    tags = data.get("hashtags") or ["#Shorts", "#JEE", "#NEET", "#UPSC", "#PiLens"]
    if isinstance(tags, str):
        tags = [tags]

    # Assemble the full description with the CTA + Pi Lens OneLink (tracked).
    description = (
        f"{desc_body}\n\n"
        f"Preparing for competitive exams like JEE, NEET and UPSC? "
        f"Study smarter with Pi Lens.\n\n"
        f"Download Pi Lens (free):\n{PLAYSTORE_URL}\n\n"
        f"More shorts: {YT_CHANNEL}\n\n"
        f"{' '.join(tags)}"
    )
    return {"title": title, "description": description, "hashtags": tags}


# ---------------------------------------------------------------------------
# Thumbnail: grab a strong frame from the short + bold overlay title
# ---------------------------------------------------------------------------
_THUMB_SCENE = '''from manim import *

class Thumb(Scene):
    def construct(self):
        self.camera.background_color = "#0d0d0d"
        fw, fh = config.frame_width, config.frame_height
        bg = ImageMobject(r"{frame}")
        bg.height = fh
        self.add(bg)
        # Full-width dark scrim across the bottom third for text legibility.
        scrim = Rectangle(width=fw + 2, height=fh * 0.34,
                          fill_color="#000000", fill_opacity=0.72, stroke_width=0)
        scrim.to_edge(DOWN, buff=0)
        self.add(scrim)
        # Full-width subtle top scrim behind the badge.
        top = Rectangle(width=fw + 2, height=fh * 0.12,
                        fill_color="#000000", fill_opacity=0.55, stroke_width=0)
        top.to_edge(UP, buff=0)
        self.add(top)
        title = Text({title!r}, font_size=80, color="#FFE600", weight=BOLD)
        title.set(width=min(fw - 1.2, 7.0))
        title.move_to(DOWN * (fh / 2 - 2.0))
        self.add(title)
        badge = Text("Pi Lens", font_size=46, color=WHITE, weight=BOLD)
        badge.move_to(UP * (fh / 2 - 0.9))
        self.add(badge)
        self.wait(0.1)
'''


def _pick_busiest_frame(video: Path, job_dir: Path) -> Path:
    """Sample several frames and keep the one with the most on-screen content
    (largest file size ~ most non-black detail), so the thumbnail shows the
    actual diagram rather than a sparse moment."""
    dur = probe_duration(video) or 20.0
    best, best_size = None, -1
    for i, frac in enumerate((0.3, 0.45, 0.6, 0.75)):
        p = job_dir / f"thumb_cand_{i}.png"
        subprocess.run(["ffmpeg", "-y", "-ss", f"{dur*frac:.2f}", "-i", str(video),
                        "-frames:v", "1", str(p)], capture_output=True, text=True, timeout=60)
        if p.exists() and p.stat().st_size > best_size:
            best, best_size = p, p.stat().st_size
    if best is None:
        best = job_dir / "thumb_cand_first.png"
        subprocess.run(["ffmpeg", "-y", "-i", str(video), "-frames:v", "1", str(best)],
                       capture_output=True, text=True, timeout=60)
    return best


def build_thumbnail(video: Path, idea_title: str, job_dir: Path, out_png: Path) -> Path:
    # 1) pick the frame with the most visual content.
    frame_png = _pick_busiest_frame(video, job_dir)

    # 2) overlay a bold title + Pi Lens badge via Manim.
    short_title = idea_title if len(idea_title) <= 40 else idea_title[:37] + "..."
    scene_file = job_dir / "thumb_scene.py"
    scene_file.write_text(
        _THUMB_SCENE.format(frame=str(frame_png), title=short_title), encoding="utf-8")
    cmd = [
        sys.executable, "-m", "manim", "-s",  # -s = save last frame as image
        "-r", f"{config.VIDEO_WIDTH},{config.VIDEO_HEIGHT}",
        "--media_dir", str(job_dir / "thumb_media"),
        "-o", "thumb", str(scene_file), "Thumb",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, cwd=str(job_dir))
    imgs = list((job_dir / "thumb_media").rglob("thumb.png"))
    if imgs:
        subprocess.run(["cp", str(imgs[0]), str(out_png)], timeout=30)
        return out_png
    # Fallback: use the raw frame as the thumbnail.
    subprocess.run(["cp", str(frame_png), str(out_png)], timeout=30)
    return out_png
