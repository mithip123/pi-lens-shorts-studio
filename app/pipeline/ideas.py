"""Persistent idea repository + filtered generation + soft delete.

Each idea: {id, title, hook, why_visual, status, created_at, deleted, exam, subject, klass}
  status : "new" (not made) | "made" (a short was produced)
  deleted: True  -> in the Deleted list (recoverable), hidden from the main list

- list_ideas(include_deleted=False) -> active repository (newest first)
- list_deleted()                    -> soft-deleted ideas
- generate_ideas(n, exam, klass, subject) -> filtered generation, appended
- mark_used(title)                  -> flip to "made"
- delete_idea(id) / restore_idea(id)-> soft delete / restore
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import List, Optional

import config
from .llm import generate_json
from .taxonomy import EXAMS

_SYSTEM = (
    "You are the content lead for Pi Lens, a YouTube channel making animated "
    "explainer shorts for Indian competitive-exam aspirants. You pitch SIMPLE, "
    "single-concept topics straight from the exam syllabus that can be clearly "
    "explained in a short animation and are visually satisfying.\n"
    "PROVEN by our analytics - lean into TWO winning framings:\n"
    "  (A) Everyday-phenomenon curiosity: tie a syllabus concept to something the "
    "student already sees ('Why do diamonds sparkle?', 'Why does ice float?', 'Why "
    "does salt vanish in water?'). These got the MOST views.\n"
    "  (B) Exam trick / quick formula hack: a crisp '[concept] in 30 seconds' or a "
    "memory trick ('DNA base pairing made easy'). These got the BEST retention.\n"
    "Our highest-retention shorts (>74% stayed) were concise EXAM TRICKS, SURPRISING "
    "SCIENCE, and HIGH-YIELD REVISION points (e.g. DNA base pairing, projectile max "
    "height, why a fuse melts). Weight your pitches toward these: one sharp, "
    "high-yield, instantly-useful idea per short.\n"
    "AUDIENCE FIT (proven by views): JEE/NEET Chemistry & Physics fundamentals have a "
    "dense, active revision audience and vastly outperform UPSC-leaning topics. Our "
    "biggest hits were chemistry/physics mnemonic hacks: 'Aufbau order in 30 seconds', "
    "'sigma vs pi bonds', hybridisation shortcuts. STRONGLY prefer JEE/NEET Chemistry "
    "and Physics topics that have a memorable TRICK, MNEMONIC, or ANALOGY. Good veins: "
    "hybridisation shortcuts, organic reaction roadmaps, ray-optics sign conventions, "
    "periodic-trend tricks, kinematics shortcuts. Only pitch UPSC topics if the exam "
    "filter is explicitly UPSC.\n"
    "Prefer titles that name a student pain-point or promise an exam-trick. Avoid dry "
    "textbook phrasing and broad multi-part topics."
)

_REPO_FILE = config.USED_IDEAS_FILE.parent / "ideas.json"


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()


def _load() -> List[dict]:
    if _REPO_FILE.exists():
        try:
            return json.loads(_REPO_FILE.read_text())
        except Exception:
            return []
    return []


def _save(items: List[dict]) -> None:
    _REPO_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False))


def list_ideas(include_deleted: bool = False) -> List[dict]:
    items = [i for i in _load() if include_deleted or not i.get("deleted")]
    items.sort(key=lambda i: i.get("created_at", 0), reverse=True)
    return items


def list_deleted() -> List[dict]:
    items = [i for i in _load() if i.get("deleted")]
    items.sort(key=lambda i: i.get("deleted_at", 0), reverse=True)
    return items


def _context_line(exam, klass, subject) -> str:
    parts = []
    if exam and exam in EXAMS:
        parts.append(EXAMS[exam]["label"])
    if klass:
        parts.append(klass)
    if subject:
        parts.append(subject)
    return ", ".join(parts) if parts else "JEE / NEET / UPSC aspirants (general)"


def generate_ideas(n: int = 6, exam: Optional[str] = None,
                   klass: Optional[str] = None, subject: Optional[str] = None) -> List[dict]:
    """Generate n NEW ideas targeted to the chosen exam/class/subject."""
    repo = _load()
    existing_titles = [i["title"] for i in repo]
    avoid_block = ""
    if existing_titles:
        avoid_block = ("Do NOT repeat any of these existing topics or close variants:\n- "
                       + "\n- ".join(existing_titles[-120:]))

    target = _context_line(exam, klass, subject)
    scope = ""
    if exam and exam in EXAMS:
        subs = subject or ", ".join(EXAMS[exam]["subjects"])
        scope = f"Stay strictly within the {EXAMS[exam]['label']} syllabus. Subject focus: {subs}."
        if klass:
            scope += f" Pitch topics appropriate for {klass}."

    prompt = f"""Pitch {n + 4} short-video ideas for Pi Lens.

Target audience: {target}.
{scope}

Each idea must be:
- a SINGLE, SIMPLE concept from that syllabus - not a big or complicated topic.
- clearly explainable in a short animation (shapes, arrows, a diagram, a formula).
- visually satisfying and directly exam-relevant.

{avoid_block}

Return STRICT JSON: an array of objects with keys:
  "title"      - the catchy topic (max 8 words)
  "hook"       - one-line reason a student would stop scrolling
  "why_visual" - one line on how it animates well
Return only the JSON array."""

    data = generate_json(prompt, system=_SYSTEM)
    if isinstance(data, dict):
        data = data.get("ideas") or next(iter(data.values()), [])

    seen = {_norm(t) for t in existing_titles}
    fresh = []
    for item in data:
        if not isinstance(item, dict) or "title" not in item:
            continue
        key = _norm(item["title"])
        if key in seen:
            continue
        seen.add(key)
        fresh.append({
            "id": uuid.uuid4().hex[:10],
            "title": item["title"].strip(),
            "hook": item.get("hook", "").strip(),
            "why_visual": item.get("why_visual", "").strip(),
            "status": "new",
            "deleted": False,
            "exam": exam or "",
            "klass": klass or "",
            "subject": subject or "",
            "created_at": time.time(),
        })
        if len(fresh) >= n:
            break

    repo.extend(fresh)
    _save(repo)
    return fresh


def delete_idea(idea_id: str) -> bool:
    repo = _load()
    for i in repo:
        if i.get("id") == idea_id:
            i["deleted"] = True
            i["deleted_at"] = time.time()
            _save(repo)
            return True
    return False


def restore_idea(idea_id: str) -> bool:
    repo = _load()
    for i in repo:
        if i.get("id") == idea_id:
            i["deleted"] = False
            i.pop("deleted_at", None)
            _save(repo)
            return True
    return False


def mark_used(title: str) -> None:
    repo = _load()
    key = _norm(title)
    for i in repo:
        if _norm(i["title"]) == key:
            i["status"] = "made"
            i["made_at"] = time.time()
            i["deleted"] = False  # making it un-deletes it
            _save(repo)
            return
    repo.append({
        "id": uuid.uuid4().hex[:10], "title": title.strip(),
        "hook": "", "why_visual": "", "status": "made", "deleted": False,
        "created_at": time.time(), "made_at": time.time(),
    })
    _save(repo)
