# Kairos on Mac — Setup

## One-time

1. Install Homebrew: https://brew.sh
2. Install Ollama for Mac: https://ollama.com/download/mac
   - Open the app once after installing.
3. In Terminal, from this folder:
   chmod +x setup_mac.sh run.sh
   ./setup_mac.sh
4. Copy `.env.example` to `.env` and fill in the Gmail app password.

## Run

    ./run.sh

Open http://localhost:5000

## Troubleshooting

- `python3: command not found` → run `brew install python@3.11` then use `python3.11`
- `ModuleNotFoundError: edge_tts` → `python3.11 -m pip install edge-tts`
- Ollama connection refused → make sure the Ollama app is running (menu bar icon)
- Slow first reply → normal; the model is loading. Subsequent replies are 3-8s.
- Gmail errors → app password may contain spaces; remove them.