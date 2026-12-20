@echo off
setlocal
cd /d "%~dp0"

if not exist ".env" if exist ".env.example" (
    copy ".env.example" ".env" >nul
    echo Created .env from .env.example
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\pip.exe install -e ".[dev]"
)

if not exist "frontend\out" (
    echo Building Next.js static export...
    pushd frontend
    call npm install
    call npm run build
    popd
)

echo Starting AnythingRouter on http://127.0.0.1:18900 ...
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 18900
