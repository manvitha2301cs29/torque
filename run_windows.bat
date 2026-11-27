@echo off
REM One-command start for Windows
cd /d %~dp0
python -m pip install -r backend\requirements.txt
cd frontend
call npm install
call npx vite build
cd ..\backend
set PYTHONPATH=.
python -m uvicorn torque.api:app --port 8000
