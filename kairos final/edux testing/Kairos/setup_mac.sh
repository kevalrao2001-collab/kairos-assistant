#!/bin/bash
set -e

echo "==> Checking Homebrew..."
if ! command -v brew &>/dev/null; then
  echo "Homebrew not found. Install it from https://brew.sh first."
  exit 1
fi

echo "==> Installing Python 3.11 and PortAudio..."
brew install python@3.11 portaudio

echo "==> Checking Ollama..."
if ! command -v ollama &>/dev/null; then
  echo "Ollama not found. Download from https://ollama.com/download/mac"
  exit 1
fi

echo "==> Pulling models (this can take 5-10 min)..."
ollama pull llama3.2:3b
ollama pull llava

echo "==> Installing Python dependencies..."
python3.11 -m pip install --upgrade pip
python3.11 -m pip install -r requirements.txt

echo "==> Done. Run: ./run.sh"