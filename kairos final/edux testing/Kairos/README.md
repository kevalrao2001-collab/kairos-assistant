# Kairos

Local AI assistant: chat + voice + browser search + memory + attachments + Gmail + scheduled emails.

## Run (Windows)

Double-click `run.bat`, or in terminal:
    python server.py

Browser opens at http://localhost:5000

## Run (Mac)

    ./run.sh

First time on a new Mac:
    chmod +x setup_mac.sh run.sh
    ./setup_mac.sh

## Features

- Chat with any local Ollama model (dropdown in the header)
- Voice input via Whisper
- Voice output via edge-tts (12 voices in Settings)
- Web search — opens real DuckDuckGo tabs
- Open URLs directly
- Gmail: send now, or schedule for later
- Attachments: PDFs, images, txt files
- Per-chat memory (SQLite + JSONL)
- Sliding 30-message context window
- API → Ollama automatic fallback

## Identity

Built by Keval as a school project for EDU-X (September 2026).
Interface by Devang.