@echo off
REM ATLAS Local-AI Launcher (Windows)
REM Sets OLLAMA_NO_CLOUD=1 for this session and binds Streamlit strictly to localhost.
REM Note: Setting OLLAMA_NO_CLOUD=1 here does NOT alter or inspect an already-running Ollama service.
setlocal
cd /d "%~dp0"
set OLLAMA_NO_CLOUD=1
set OLLAMA_HOST=127.0.0.1:11434

echo Note: ATLAS sets OLLAMA_NO_CLOUD=1 for this session and rejects cloud-backed model metadata,
echo       but cannot inspect or change an already-running Ollama daemon's environment or firewall.
echo       To enforce OLLAMA_NO_CLOUD=1 inside Ollama itself, set it as a system variable and restart Ollama.

if /I "%~1"=="--check-only" (
    call run.bat --check-only
    if not "%ERRORLEVEL%"=="0" exit /b %ERRORLEVEL%
    exit /b 0
)

call run.bat --check-only
if not "%ERRORLEVEL%"=="0" exit /b %ERRORLEVEL%
.venv\Scripts\streamlit.exe run app.py --server.address=localhost --browser.gatherUsageStats=false
exit /b %ERRORLEVEL%
