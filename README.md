# Pi Lens Shorts Studio

A local browser app for making vertical, narrated educational Shorts with Manim Community Edition. It generates and stores topic ideas, writes a script and storyboard, renders and reviews an animation, and packages a video with captions, a thumbnail, and suggested YouTube metadata. The output includes a Pi Lens download and subscribe outro.

**This is a local production tool, not a hosted service.** It uses external AI and speech services when generating content. Review the script, animation, captions, title, and description before publishing. Automated review and timing are not a guarantee of correctness or perfect synchronization.

## Requirements

- Python **3.11** is recommended (the current development environment); Python 3.10+ may work, but is not tested here.
- FFmpeg and `ffprobe` on your `PATH`.
- Manim Community Edition system dependencies (Cairo and Pango). For mathematical text, install LaTeX and `dvisvgm`.
- A Gemini API key for idea/script/code generation and visual review. Groq is an optional fallback for text. API providers may impose quotas or charges depending on your plan.
- Internet access for AI requests and speech synthesis.

### macOS

Install Homebrew if needed, then install the supporting tools:

```bash
brew install python@3.11 ffmpeg pkg-config cairo pango
brew install --cask basictex
```

After installing BasicTeX, open a new Terminal window and check `latex` and `dvisvgm` are available. BasicTeX may need additional LaTeX packages for some generated scenes; if Manim reports missing packages, install the named packages or use a fuller TeX distribution. See [Manim's installation guide](https://docs.manim.community/en/stable/installation.html) if your machine needs more build dependencies.

### Ubuntu/Debian

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-dev build-essential \
  pkg-config libcairo2-dev libpango1.0-dev ffmpeg \
  texlive-latex-base texlive-latex-extra texlive-fonts-recommended dvisvgm
```

## Setup

From a terminal in this repository:

```bash
python3.11 -m venv .venv   # use python3 if 3.11 is your default
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit **`.env`**, not `.env.example`, and set `GEMINI_API_KEY` to your own key. The key is obtained from [Google AI Studio](https://aistudio.google.com/app/apikey). Optionally set `GROQ_API_KEY` for a text-model fallback. Never paste real keys into source files, the README, screenshots, issues, or commits. `.env` is ignored by Git. If you accidentally publish a key, revoke/rotate it immediately; deleting it from a later commit is not enough.

Some config defaults can be overridden in `.env` (see `.env.example` and `config.py`):

```dotenv
LANGUAGES=hi
MANIM_QUALITY=-qm
TTS_ENGINE=gemini
```

`hi` means the Hinglish narration track. Set `LANGUAGES=hi,en` to also generate an English track. `-ql`, `-qm`, and `-qh` are Manim's low-, medium-, and high-quality presets. Gemini TTS is preferred; if it is unavailable or rate-limited, the app can fall back to Edge TTS, which may sound different. Models and quotas change, so check your provider settings when generation fails.

## Run

```bash
cd /path/to/manim_shorts
source .venv/bin/activate
./run.sh
```

Open **http://127.0.0.1:5000**. Keep the terminal open while using the app; press **Ctrl+C** to stop it. The server binds to localhost, not the public internet. If that address is already working, an instance may already be running – do not start a second one on the same port.

If you use VS Code, open this folder with **File → Open Folder**, then run the commands above in **Terminal → New Terminal**. Closing editor tabs does not remove the project.

## Make a Short

1. Select an exam, class, and subject if you want focused ideas (JEE, NEET, CUET, or UPSC), then generate ideas. Ideas persist locally and can be searched through the table; deleted ideas can be restored.
2. Choose an idea (including a previously made topic), duration, voice, and opening tone, then start generation. The right-hand drawer shows elapsed time, steps, and detailed logs.
3. Inspect the finished video and review results. The package includes an MP4, browser captions (VTT), separately uploadable captions (SRT), a thumbnail, and suggested YouTube title and description. The description includes the Pi Lens tracking link.
4. Check narration/visual timing and subtitle timestamps manually before uploading to YouTube. Captions may use proportional timing when speech word boundaries are unavailable; video stretching does not guarantee beat-by-beat synchronization.

Generated content is saved under `data/videos/`; transient scenes, narration, and logs are in `data/work/`. The persistent idea library is `data/ideas.json`. **The entire `data/` directory is ignored by Git** to keep personal ideas, logs, and large generated videos off GitHub. Back up `data/` separately if you want to preserve your local work across machines.

## Troubleshooting

- **No LLM provider configured:** Put your key in `.env` (not `.env.example`) and restart the server. Do not include the key when sharing logs.
- **Manim or `MathTex` fails:** Check `latex`, `dvisvgm`, Cairo/Pango, and the render-attempt logs under `data/work/<job_id>/`.
- **Rate limit or slow generation:** Inspect the Logs tab. Retries and review rounds can take several minutes; provider quotas may require waiting or changing your plan.
- **Port 5000 already in use:** Visit the URL first to check whether the app is already running.
- **Subtitle upload fails or timing is off:** Inspect the SRT in a text editor and compare it with the spoken video. An SRT file being generated is not proof a particular platform has accepted it.

## Project layout

```text
app/server.py             Local Flask server and API
app/static/index.html     Browser interface
app/pipeline/             Ideas, writing, rendering, TTS, review, packaging
app/assets/               Pi Lens outro asset
config.py                 Environment-driven configuration
run.sh                    Start the local server (loads .env)
requirements.txt          Python dependencies
.env.example              Key-free configuration template
data/                    Local ideas, outputs, and job artifacts (not committed)
```

The renderer is **Manim Community Edition**, not ManimGX. Changing renderers would require compatibility testing of existing scenes, the generated code, and the outro.
