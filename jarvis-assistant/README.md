# Jarvis: Voice-First AI Project Lead & Desktop Orchestrator

Ultra-lightweight (`< 45.0 MB` host RSS) AI project lead and desktop orchestrator with an authentic **Mike Ross** (*Suits*) persona. Engineered for dual-core laptops with non-blocking voice streaming, hybrid accented STT, local `Qwen3-1.7B` reasoning, universal Win32 OS primitives, deterministic safety guardrails, and Google Tasks sync.
Ultra-lightweight (`< 45.0 MB` host RSS) AI project lead and desktop orchestrator with an authentic **Mike Ross** (*Suits*) persona. Combines sub-second **Groq `qwen/qwen3.8-27b` (`reasoning_effort=high`)** online routing, **Groq `whisper-large-v3-turbo`** STT with lazy offline Moonshine fallback, local **`Qwen3-1.7B-Q4_K_M`** offline high-reasoning fallback, Win64 OS automation, offline timers/web answers, deterministic safety guardrails, and Google Tasks sync.

---

## Architecture

```text
[Microphone: Non-Blocking RawInputStream Callback]
                        │
                        ▼
[Adaptive Noise-Floor VAD] ──► [Hybrid STT Pipeline]
  (VAD_MODE=3, RMS floor,       ├─► Live UI: Moonshine v2 medium-streaming-en (~150ms partials)
   60ms onset, 12s cap,         ├─► Online Free: Groq whisper-large-v3-turbo (0.39s RTT)
   250ms post-TTS guard)        ├─► Online Fallback: Gemini Flash-Lite inline WAV
                                └─► Offline Fallback: Moonshine non-streaming (0.69s)
                                          │
                                          ▼
                                   [Brain Router]
     ┌────────────────────────────────────┼────────────────────────────────────┐
     ▼                                    ▼                                    ▼
Tier 1: Fast Action               Tier 2: Local SLM                    Tier 3: Cloud LLM
(Sub-5ms Shortcut)                (Qwen3-1.7B-Q4_K_M)                  (Gemini Flash-Lite)
• CoreAudio Volume (<10ms)        • --reasoning off / budget 0         • Multi-step Planning
• Media Keys & Windows SMTC       • SQLite FTS5 Facts & Recall         • Chainable Inspection
• Folders, Files, Agenda          • Mike Ross Suits Persona            • Agent Dispatch
     │                                    │                                    │
     └────────────────────────────────────┼───────────────────────┬────────────┘
                                          ▼                       ▼
                               [Deterministic Safety Gate]   [Universal OS Primitives]
                               • Denylist Block (format,     • os_input (ctypes SendInput)
                                 regedit, del /s, taskkill)  • os_launch (URIs & Apps)
                               • 6s Spoken Confirm           • web_dispatch (Multi-Engine)
                                 (ctrl+w, alt+f4)            • os_context (SMTC, Window, RAM)
                                          │
                                          ▼
                        [TTS Dispatch + Half-Duplex Lock]
                        ├─► Fish Audio (Cloud Stream)
                        └─► Kokoro-82M (Persistent WASAPI Stream, ross.pt)
[80Hz High-Pass + Adaptive VAD] ──► [Groq-First STT Pipeline]
  (VAD_MODE=3, 100ms onset,          ├─► Online Primary: Groq whisper-large-v3-turbo (prompt-free)
   650 min RMS, 700ms pause,         ├─► Hallucination Filter: drops uncorroborated silence phantoms
   0.75s post-TTS echo guard)        └─► Offline / 429 Fallback: Lazy Moonshine v2 (medium-streaming-en)
                                                │
                                                ▼
                                         [Brain Router]
     ┌──────────────────────────────────────────┼──────────────────────────────────────────┐
     ▼                                          ▼                                          ▼
Tier 1: Fast Action                  Tier 2: Groq Cloud Brain               Tier 3: Offline SLM / Gemini
(Sub-5ms Shortcut)                   (qwen/qwen3.8-27b -> gpt-oss-20b)      (Qwen3-1.7B-Q4_K_M / Flash-Lite)
• Timers, Volume (<10ms)             • reasoning_effort=high, ~295ms        • -t 4 -c 4096 --reasoning on
• Spotify/YT Song & Track Title      • Native OpenAI Tool Calling           • --reasoning-budget 1024 (max 1536)
• Folders, Files, Agenda             • Full Spoken Explanations             • SQLite FTS5 Facts & Recall
     │                                          │                                          │
     └──────────────────────────────────────────┼─────────────────────────────┬────────────┘
                                                ▼                             ▼
                                     [Deterministic Safety Gate]   [OS & Daily Tools (`tools/`)]
                                     • Denylist Block (format,     • os_input (40B Win64 SendInput)
                                       regedit, del /s, taskkill)  • play_spotify (Ctrl+K + Green Play)
                                     • 6s Spoken Confirm           • daily (timers, wttr.in, math, DDG)
                                       (ctrl+w, alt+f4)            • os_context (SMTC, Window, RAM)
                                                │
                                                ▼
                      [Sentence-Chunked Async TTS + Opt-In Barge-In]
                      ├─► Fish Audio PCM Stream (carry-buffered, 30s timeout, F9 abort)
                      └─► Kokoro-82M / Windows SAPI Offline Fallback
```

---

## Core Capabilities

- **Hybrid Accented STT (`audio/stt.py`, `audio/moonshine_worker.py`)**: Live terminal token preview via cached `Moonshine v2` (`medium-streaming-en`), paired with zero-CPU-load **Groq Free Tier `whisper-large-v3-turbo`** (`0.39s` RTT) and Gemini inline WAV / offline Moonshine (`0.69s`) fallbacks. Filters Whisper silence hallucinations via `verbose_json` `no_speech_prob` and minimum active speech gating.
- **Adaptive Noise-Floor VAD & Lock-Free Capture (`audio/vad.py`, `main.py`)**: WebRTC VAD Mode 3 combined with a pure-Python adaptive RMS noise floor (`VAD_MIN_RMS`), 60ms speech-onset debouncing, 12s max duration cap, and continuous non-blocking `RawInputStream` callbacks (zero per-turn WASAPI restarts).
- **Local `Qwen3-1.7B` Engine (`local_brain.py`)**: Serves `Qwen_Qwen3-1.7B-Q4_K_M.gguf` via `llama-server.exe` tuned for 2-core CPUs (`-c 1024 -b 512 -ub 256 -t 2 -fa on --parallel 1 --reasoning off --reasoning-budget 0`) with KV-prefix caching and SQLite fact/memory injection.
- **5 Universal OS Primitives (`tools/`)**: Pure Win32 `ctypes` / WinRT control with zero extra pip dependencies:
  - `os_input`: Hardware media keys (`playpause`, `nexttrack`, `prevtrack`), hotkeys (`ctrl+w`, `alt+tab`), and Unicode `SendInput`.
  - `os_launch`: Protocol URIs (`spotify:`, `ms-settings:`), executables, and Start Menu launch.
  - `web_dispatch`: Multi-engine web search (`google`, `youtube`, `spotify`, `github`, `reddit`) and direct URLs.
  - `os_context`: Windows 11 SMTC `now_playing` (Spotify/browser track, artist, playback state even when minimized), `active_window`, `clipboard`, and `system_stats`.
  - `existing_core`: Sub-10ms Win32 CoreAudio volume controls, `open_folder`, `search_files`, safe `run_terminal`, and Google Tasks.
- **Deterministic Safety Gate (`tools/safety_gate.py`)**: Blocks destructive commands (`format`, `del /s`, `rmdir /s`, `regedit`, `diskpart`, `shutdown`, `taskkill`, `powershell -enc`) and enforces a 6.0s spoken confirmation gate for high-risk hotkeys (`ctrl+w`, `alt+f4`).
- **Half-Duplex TTS Contention Guard (`audio/tts.py`, `audio/kokoro_worker.py`)**: Persistent WASAPI `OutputStream` in Kokoro-82M paired with `is_speaking()` mic gating to stop thread thrashing and self-echo.
- **Zero-Model FTS5 Memory & Autonomous Lead Sync**: Persistent SQLite state, facts, and BM25 recall (`memory/`), plus Google Tasks reconciliation and `NEXT_PLAN.md` generation (`tools/dev_sync.py`).
- **Groq-Primary Brain + High-Reasoning Offline `Qwen3-1.7B` (`brain.py`, `local_brain.py`)**:
  - `ROUTING_MODE=groq_hybrid` routes online turns to **`qwen/qwen3.8-27b`** (`reasoning_effort=high`, `max_tokens=1024`, native function calling) with **`openai/gpt-oss-20b`** and Gemini Flash-Lite backups.
  - When offline, `local_brain.py` lazily launches `Qwen_Qwen3-1.7B-Q4_K_M.gguf` via `llama-server.exe` (`-c 4096 -t 4 --reasoning on --reasoning-format deepseek --reasoning-budget 1024`, `max_tokens=1536`, `timeout=60s`).
- **Groq-First STT with Lazy Moonshine Fallback (`audio/stt.py`, `audio/moonshine_worker.py`)**:
  - Default `STT_ENGINE=groq` avoids local streaming CPU burn while online and omits static Whisper prompts to eliminate prompt-echo hallucinations; lazily starts Moonshine v2 (`medium-streaming-en`) only on network errors or Groq `429` limits.
- **80Hz High-Pass + Adaptive VAD & Full-Speech TTS (`audio/vad.py`, `audio/tts.py`, `main.py`)**:
  - Strips `<80Hz` fan/AC rumble before WebRTC VAD Mode 3 + RMS noise-floor adaptation (`VAD_MIN_RMS=650`, `VAD_ONSET_FRAMES=5`, `VAD_SILENCE_MS=700`, `VAD_MIN_SPEECH_FRAMES=12`).
  - `speak_async` streams Fish Audio sentence-by-sentence over a continuous `RawOutputStream` with odd-byte `carry` buffering so long explanations finish speaking uninterrupted (`ENABLE_BARGE_IN=0` default on speakers, `1` opt-in for headsets; `F9` aborts anytime).
- **Daily Utility & Reliable Spotify/Win64 Automation (`tools/`)**:
  - `tools/daily.py`: Offline countdown `set_timer` / `list_timers` / `cancel_timer` with chime + spoken alert, safe `ast` math evaluator, current time/date, live `wttr.in` weather, and DuckDuckGo instant facts.
  - `tools/os_input.py` & `tools/media.py`: True 40-byte 64-bit Win32 `SendInput` union structs, title-preserving Spotify queries (`DEFAULT_MUSIC_PLATFORM=spotify`), Win32 `AttachThreadInput` foreground focus, `Ctrl+K` `Shift+Enter`, and `#1ED760` green Play button pixel-centroid fallback verified via Windows SMTC (`now_playing`).
  - Deterministic safety gate (`tools/safety_gate.py`), SQLite FTS5 memory (`memory/`), and autonomous Git + Google Tasks sync (`tools/dev_sync.py`).

---

## Quickstart

### 1. Installation
```bash
git clone https://github.com/NetCatt/Jarvis.git
cd Jarvis/jarvis-assistant
pip install -r requirements.txt
cp .env.example .env
```

### 2. Configure Environment (`.env`)
```ini
GEMINI_API_KEY=your_google_ai_studio_key
GROQ_API_KEY=your_free_groq_key          # Free tier (console.groq.com), powers 0.39s whisper-large-v3-turbo
STT_ENGINE=hybrid                        # 'hybrid' (Groq + Moonshine fallback) or 'moonshine' (100% offline)
GROQ_API_KEY=your_free_groq_key          # Powers whisper-large-v3-turbo STT + qwen/qwen3.8-27b brain
ROUTING_MODE=groq_hybrid                 # 'groq_hybrid' or 'local'
GROQ_BRAIN_MODEL=qwen/qwen3.8-27b
GROQ_BRAIN_FALLBACK=openai/gpt-oss-20b
GROQ_REASONING_EFFORT=high
LOCAL_BRAIN_THREADS=4
LOCAL_BRAIN_CTX=4096
LOCAL_BRAIN_REASONING=on
LOCAL_BRAIN_REASONING_BUDGET=1024
LOCAL_BRAIN_MAX_TOKENS=1536
STT_ENGINE=groq                          # 'groq' (Groq + lazy Moonshine offline fallback), 'hybrid', or 'moonshine'
VAD_MODE=3
VAD_SILENCE_MS=550
VAD_MIN_RMS=260
VAD_MAX_DURATION_SEC=12
ROUTING_MODE=hybrid
LOCAL_BRAIN_PORT=8088
TTS_ENGINE=fish_audio                    # 'fish_audio' or 'kokoro'
VAD_SILENCE_MS=700
VAD_MIN_RMS=650
VAD_ONSET_FRAMES=5
VAD_MIN_SPEECH_FRAMES=12
ENABLE_BARGE_IN=0                        # Set 1 with headsets to enable voice barge-in during TTS
DEFAULT_MUSIC_PLATFORM=spotify
TTS_ENGINE=fish_audio
```

### 3. Setup Local Brain (`Qwen3-1.7B-Q4_K_M`)
```bash
python scripts/setup_local_brain.py qwen3
```

### 4. Run
- **Interactive Voice Loop**:
  ```bash
  run_mike.bat
  # or: python main.py
  # Press F9 to toggle Active / Standby, Ctrl+C to quit
  # Press F9 to toggle Active / Standby (also stops current speech), Ctrl+C to quit
  ```
- **CLI Commands**:
  ```bash
  python jarvis_cli.py --ask "what is on my agenda today"
  python jarvis_cli.py --sync-git --repo "."
  ```

---

## Mike v2: local-first streaming brain

Design and decisions: [docs/designs/mike-upgrade-v2.md](docs/designs/mike-upgrade-v2.md).

**How a turn is routed**
1. Exact command phrases ("pause music", "volume 40") run instantly with no model.
2. Close paraphrases of simple commands ("kill the music") run instantly. `router.py` uses `model2vec` and only fires on short, single-clause commands.
3. Everything else goes to the local brain (`llama-server`) and is streamed into speech sentence by sentence. "Let me think." plays if nothing arrives within 1.2 s.
4. "Think hard", "research" or a long typed question uses the free cloud boost: Groq models in rotation, then Gemini, then OpenRouter, each with a daily cap. If every cloud provider is capped or down, the local brain answers.

**Speed notes for this laptop (i3-1115G4, measured)**
- 2 threads generate faster than 4 (10.2 vs 7.0 tok/s on Qwen3-1.7B).
- The fixed system prompt and tool list (about 2.7k tokens) take about 80-90 s to read the first time. They are saved to `data/slots/` and restored in about 4 s on later launches.
- Keep per-turn context small: with a long cached prompt, each new token is read at about 14 tok/s.
- Benchmark candidate models with `python scripts/bench_brain.py --model models/<file>.gguf --threads 2`. Results go to `data/bench.json`.

**Typed chat**: on startup Mike prints `Chat page: http://127.0.0.1:8765/?t=...`. The link is also saved to `data/chat_url.txt`. The page shares voice memory. It only accepts requests from this machine that carry the startup token.

**Research tools**: `web_search` (ddgs), `read_url` (Jina Reader with a plain-fetch fallback), `github_search`, `arxiv_search` and `youtube_transcript`. Web content is labelled untrusted. After Mike reads web content in a turn, any side-effect tool (terminal, keystrokes, launching apps, coding dispatch, tasks) asks for your spoken "yes" first.

**Architect mode**: "Plan me a lamp store with Stripe" writes `docs/specs/<name>.md` into `DEFAULT_REPO_PATH` from a template in `lead/templates/` (e-commerce, CV or generic) and reads you the summary. Saying "go build it" queues the build for Claude Code in the background worker. When it finishes or gets stuck, you hear about it. A direct `dispatch_coding_agent` call always asks first.

**Knowledge pack**: `lead/knowledge_sources.txt` lists the docs to index (Ultralytics, OpenCV, ONNX Runtime, OpenVINO, Next.js, Stripe, OWASP). Your repos' READMEs and `docs/` come from `KNOWLEDGE_REPOS` (separate folders with `;`) or `DEFAULT_REPO_PATH`. It builds once in the background. "Refresh the knowledge pack" rebuilds it.

**Pinterest taste (text only, no images downloaded)**
1. The account must be a Business account. Personal accounts get `PINNER_DATA_ACCESS_DENIED` on apps registered after 2026-09-14.
2. Create an app at developers.pinterest.com. Set the redirect URI to `http://127.0.0.1:8890/callback` and add a privacy-policy URL. Request Trial access.
3. Put `PINTEREST_APP_ID` and `PINTEREST_APP_SECRET` in `.env`, then run `python scripts/pinterest_auth.py` and click Allow.
4. Say "check my Pinterest". Mike reads the fashion, furniture, web design and lamp boards, plus one pass over all boards. He writes a taste profile and a short personality sketch.
5. Ask "recommend me a lamp" or "what's my style?".

**YouTube interests (local by default)**:
1. Go to takeout.google.com and select only **YouTube and YouTube Music**.
2. Under "Multiple formats", set history to **JSON**. HTML also works, but it is slower.
3. Export, then run `python scripts/import_youtube.py <Takeout folder or .zip>`.

Mike keeps only aggregates: top channels, topics, busiest hours, subscriptions, playlist names and 40 recent titles. The summary is written by the local model. Set `YOUTUBE_PROFILE_CLOUD=1` to allow a cloud model. Ask "what do I watch on YouTube?" to see it.

**Background workers**: `workers/supervisor.py` (in the main process) starts `workers/runner.py` as a below-normal-priority process on the upper CPU cores. The runner does jobs one at a time: dispatch, repo monitor, Pinterest sync and knowledge build. It pauses while Mike is speaking or thinking. The supervisor:
- restarts the runner if its heartbeat is over 60 s stale (increasing delay, up to 10 min),
- kills it when free RAM drops below `WORKER_RAM_FLOOR_MB`,
- quarantines it after more than 5 crashes in an hour.

Results land in the `inbox` table, and the autonomy loop speaks priority 2+ items when you're idle.

## Project Lead Sync Hook

```bash
python "d:/path/to/jarvis-assistant/jarvis_cli.py" --agent-report "<1-sentence summary of completed milestone>" --repo "."
```

Automatically reconciles repository commits with Google Tasks ("Daily Agenda"), checks off finished items, appends progress notes, and updates `NEXT_PLAN.md`.

---

## Verification & Benchmarks

```bash
python -m pytest tests -q       # 96/96 passing
python benchmark_synthetic.py   # 6/6 PASS | Active RSS: 40.59 MB (< 45.0 MB) | 0.0% comments
python -m pytest tests -q       # 104/104 passing
python benchmark_synthetic.py   # 6/6 PASS | Final Process RSS: 40.81 MB (< 45.0 MB) | 0.0% comments
```
