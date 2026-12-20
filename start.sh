#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/pip install -e ".[dev]"
fi

if [ ! -d "frontend/out" ]; then
  echo "Building Next.js static export..."
  (cd frontend && npm install && npm run build)
fi

echo "Starting AnythingRouter on http://127.0.0.1:18900 ..."
exec .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 18900
