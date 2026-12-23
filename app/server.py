"""Simple local web app for the Manim Shorts tool.

Endpoints:
  GET  /                 -> UI
  GET  /api/ideas        -> fresh ideas (dedup-aware)
  POST /api/create       -> start a job {title, language, vision} -> {job_id}
  GET  /api/status/<id>  -> job progress + result
  GET  /videos/<file>    -> serve final mp4

Run: python -m app.server   (from the manim_shorts/ directory)
"""
from __future__ import annotations

import threading
import uuid

from flask import Flask, jsonify, request, send_from_directory

import config
from app.pipeline import ideas as ideas_mod
from app.pipeline import taxonomy
from app.pipeline.llm import provider_status
from app.pipeline.orchestrator import JobState, run_job

app = Flask(__name__, static_folder="static", static_url_path="/static")

JOBS: dict[str, JobState] = {}


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/health")
def health():
    return jsonify({"providers": provider_status()})


@app.get("/api/options")
def api_options():
    """Exam/class/subject taxonomy + short-parameter options for the UI."""
    return jsonify({"exams": taxonomy.exam_options(), "params": taxonomy.param_options()})


@app.get("/api/ideas")
def api_ideas():
    """Active idea repository (newest first)."""
    try:
        return jsonify({"ideas": ideas_mod.list_ideas()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.get("/api/ideas/deleted")
def api_ideas_deleted():
    return jsonify({"ideas": ideas_mod.list_deleted()})


@app.post("/api/ideas/generate")
def api_ideas_generate():
    """Generate a filtered batch (exam/class/subject), append, return the repo."""
    try:
        data = request.get_json(silent=True) or {}
        ideas_mod.generate_ideas(
            6,
            exam=(data.get("exam") or None),
            klass=(data.get("klass") or None),
            subject=(data.get("subject") or None),
        )
        return jsonify({"ideas": ideas_mod.list_ideas()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.post("/api/ideas/delete")
def api_ideas_delete():
    data = request.get_json(force=True)
    ok = ideas_mod.delete_idea((data.get("id") or "").strip())
    return jsonify({"ok": ok, "ideas": ideas_mod.list_ideas()})


@app.post("/api/ideas/restore")
def api_ideas_restore():
    data = request.get_json(force=True)
    ok = ideas_mod.restore_idea((data.get("id") or "").strip())
    return jsonify({"ok": ok, "ideas": ideas_mod.list_ideas(),
                    "deleted": ideas_mod.list_deleted()})


@app.post("/api/create")
def api_create():
    data = request.get_json(force=True)
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "title required"}), 400
    # Resolve duration band + defaults.
    band_key = data.get("duration") or taxonomy.DEFAULT_DURATION
    band = taxonomy.DURATION_BANDS.get(band_key, taxonomy.DURATION_BANDS[taxonomy.DEFAULT_DURATION])
    voice = data.get("voice") or taxonomy.DEFAULT_VOICE
    tone_key = data.get("tone") or taxonomy.DEFAULT_TONE
    tone_opener = "" if tone_key == "auto" else taxonomy.TONE_OPENERS.get(tone_key, "")

    job_id = uuid.uuid4().hex[:12]
    state = JobState(
        job_id=job_id,
        title=title,
        enable_vision=bool(data.get("vision", config.ENABLE_VISION_CHECK_DEFAULT)),
        duration_band=band,
        voice_choice=voice,
        tone_opener=tone_opener,
    )
    JOBS[job_id] = state

    def _log(msg: str):
        pass  # steps are already appended to state.steps

    threading.Thread(target=run_job, args=(state, _log), daemon=True).start()
    return jsonify({"job_id": job_id})


@app.get("/api/status/<job_id>")
def api_status(job_id: str):
    state = JOBS.get(job_id)
    if not state:
        return jsonify({"error": "unknown job"}), 404
    return jsonify({
        "status": state.status,
        "steps": state.steps,       # [{msg, t}]
        "logs": state.logs,         # [{line, t}] detailed
        "elapsed": state.elapsed(),
        "outputs": state.outputs,   # {"en": {video, captions}, "hi": {...}}
        "verdict": state.verdict,
        "error": state.error,
    })


@app.get("/videos/<path:filename>")
def videos(filename: str):
    # Ensure .vtt is served as WebVTT so the <track> loads.
    mimetype = None
    if filename.endswith(".vtt"):
        mimetype = "text/vtt"
    elif filename.endswith(".srt"):
        mimetype = "application/x-subrip"
    return send_from_directory(config.VIDEO_DIR, filename, mimetype=mimetype)


if __name__ == "__main__":
    print("Providers:", provider_status())
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
