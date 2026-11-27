#!/usr/bin/env bash
# One-command start (macOS / Linux). Windows: see README.
set -e
cd "$(dirname "$0")"
python3 -m pip install -r backend/requirements.txt
( cd frontend && npm install && npx vite build )
cd backend && PYTHONPATH=. python3 -m uvicorn torque.api:app --port 8000
