# Jarvis

Mike is a voice assistant for a Windows laptop, with the personality of Mike Ross from *Suits*. He holds a conversation, controls the PC, manages tasks, researches the web and hands coding jobs to Claude Code. Conversation keeps working without internet, using a local model and a local voice.

The code, setup steps and architecture are in [jarvis-assistant](jarvis-assistant/README.md).

```bash
git clone https://github.com/NetCatt/Jarvis.git
cd Jarvis/jarvis-assistant
pip install -r requirements.txt
cp .env.example .env
python scripts/setup_local_brain.py
run_mike.bat
```
