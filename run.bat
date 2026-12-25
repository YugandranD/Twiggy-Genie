@echo off
cd /d "%~dp0"
if not exist .env (
    if exist .env.example (
        copy .env.example .env >nul
        echo Created .env from .env.example. Add your GEMINI_API_KEY or GROQ_API_KEY in .env to enable live LLM mode.
    )
)
if not exist .venv\Scripts\python.exe (
    py -3.12 -m venv .venv || python -m venv .venv || goto fail
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
echo.
echo Twiggy Genie starting at http://127.0.0.1:8000
echo MCP Streamable HTTP endpoint: http://127.0.0.1:8000/mcp
echo.
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
exit /b
:fail
echo Install Python 3.12+ and check your internet connection.
pause
