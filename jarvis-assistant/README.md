# Mike

Mike is a voice assistant for a Windows laptop, with the personality of Mike Ross from *Suits*. You talk, he answers out loud, controls the PC, remembers what you tell him and hands coding jobs to Claude Code.

He runs on free tiers and local models. Ordinary conversation is answered on the laptop, with or without internet.

## What he does

- **Talks.** Say "Mike", then speak. F9 toggles standby and stops speech.
- **Controls the PC.** Volume, timers, Spotify and YouTube, apps, folders, files, terminal commands.
- **Manages tasks.** Google Tasks when online, a local list when not.
- **Researches.** Web search, web pages, GitHub, arXiv and YouTube transcripts.
- **Plans and builds software.** He writes a spec, reads you a summary and waits for your "go" before starting Claude Code.
- **Sees.** Screen, webcam and face recognition.
- **Knows your taste.** Text-only profiles from Pinterest boards and YouTube history.
- **Picks what to watch.** Movies and series from your Stremio history. Ask "what should I watch tonight?", "something light under two hours" or "a movie like Inception", then "open the second one". Say "I loved Heat" to teach him.
- **Remembers.** Ask "what do you know about me?", or say "keep that private" or "forget that".
- **Grows.** After each day he writes a diary and forms opinions of his own. See "His personality" below.

There is also a typed chat page. Mike prints its local link when he starts.

## How it works

```text
microphone
   |  speech to text: Groq Whisper, or Moonshine offline
   v
exact commands ----------> done, no model used
   |
   v
which kind of request?
   |-- conversation ----> local model, then cloud
   |-- needs a tool ----> cloud, then local model with 4 tools
   |-- "think hard" ----> cloud, then local model
   v
safety gate (blocks destructive commands, asks before risky ones)
   |
   v
speech, sentence by sentence: Fish Audio, or Kokoro offline
```

| Part | File |
|---|---|
| Voice loop | `main.py`, `audio/` |
| Routing and tool use | `brain.py`, `router.py` |
| Local conversation | `local_chat.py`, `local_brain.py` |
| Offline voice | `audio/local_voice.py` |
| Tools and safety gate | `tools/` |
| Memory (SQLite with text search) | `memory/` |
| Movie and series picks | `tools/stremio.py`, `tools/movies.py` |
| Growing personality | `growth.py`, `memory/growth_store.py` |
| Background jobs | `workers/` |
| Chat page and on-screen display | `ui/` |

The cloud order is Groq, Gemini, then OpenRouter. Each has a daily cap that keeps it inside the free tier.

### The local model

Qwen3.5-2B runs in `llama-server` on the CPU. Three choices keep it quick on two cores:

- The conversation only grows at the end, so each turn reads only the new words.
- One worker thread is pinned to each physical core.
- The model never uses a thinking phase.

### His personality

His Mike Ross character is fixed. What he believes on top of it grows.

- When the laptop has been quiet for ten minutes, the local model looks back on what you said on the last finished day, writes a diary entry and picks up to two opinions.
- A new opinion starts weak and stays out of his conversations. It takes hold once a second day supports it, and fades if nothing does.
- He starts out curious, finds his feet after 7 days of conversation and becomes his own person after 30.
- Opinions that touch on commands, permissions or safety are thrown away. The safety gate does not read his opinions at all.

Say "how have you changed?", "read me your diary", "undo your last change", "stop growing" or "start growing again". `GROWTH_ENABLED=0` turns it off.

### Privacy

- Private facts and private turns are left out of every model prompt.
- Plain code answers questions about private data, and the offline voice reads the answer.
- Watch history is read from the Stremio app on the laptop, without its login. Picks are made by plain code. Stremio's catalog sees which titles and people he looks up, and no AI model sees the history.
- His diary stays on the laptop. Opinions that have taken hold are part of his character, so cloud models see them.
- Other conversation can reach a cloud model as recent history.
- Speech goes to Groq and replies go to Fish Audio when you are online and their keys are set. Leave the keys empty to keep audio on the laptop.

## Measured on an i3-1115G4, 2 cores, 8 GB RAM, no GPU

| Measurement | Result |
|---|---|
| Local model, first word | about 0.5 s |
| Local model, writing speed | 10 to 14 tokens per second |
| Fully offline, first spoken words of the answer | 7 to 8 s |
| Free memory with the local model and offline voice loaded | about 750 MB |

Mike says "Let me think." if nothing has arrived after 1.2 s.

Known limits: the 2B model gets some technical details wrong, and in long answers it makes up things about its own past. Offline tool requests are slow, at about 18 s before he speaks. Web tools need internet.

## Set up

You need Windows, Python 3.11 or newer and about 2 GB of disk space for the models.

```bash
git clone https://github.com/NetCatt/Jarvis.git
cd Jarvis/jarvis-assistant
pip install -r requirements.txt
cp .env.example .env
python scripts/setup_local_brain.py
run_mike.bat
```

Every key in `.env` is optional. `GROQ_API_KEY` adds fast speech recognition and the main cloud model. `FISH_AUDIO_KEY` and `FISH_AUDIO_MODEL_ID` add the online voice.

The offline voice needs a Kokoro voice file at `data/ross.npy`, which is not in this repository. Set `LOCAL_VOICE_PATH` to use another one. Without a voice file, Mike uses the built-in Windows voice.

### Optional accounts

- **Google Tasks:** run `python auth_setup.py`.
- **Pinterest:** needs a Business account and an app from developers.pinterest.com with the redirect `http://127.0.0.1:8890/callback`. Put its ID and secret in `.env`, then run `python scripts/pinterest_auth.py`.
- **YouTube:** export your history as JSON from Google Takeout, then run `python scripts/import_youtube.py <folder or zip>`.

## Commands

```bash
python jarvis_cli.py --ask "what is on my agenda today"
python jarvis_cli.py --agent-report "what was finished" --repo "."
python -m pytest tests -q
python scripts/live_check.py
```

`--agent-report` updates Google Tasks and writes `NEXT_PLAN.md`. `live_check.py` runs Mike offline with silent audio and prints the timings.

Design notes are in [docs/designs](docs/designs).
