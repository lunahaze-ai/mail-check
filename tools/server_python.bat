@echo off
rem Run from the checkout root. Keep the existing start.bat interpreter preference.
set "offerpath_python=python"
python -c "import sys; assert sys.version_info >= (3,11); import pika, uvicorn, mailcheck.web.gateway" >nul 2>&1
if errorlevel 1 (
    if exist ".venv\Scripts\python.exe" set "offerpath_python=.venv\Scripts\python.exe"
)
"%offerpath_python%" -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
if errorlevel 1 (
    echo OfferPath needs Python 3.11 or later on PATH or in .venv.
    exit /b 1
)
"%offerpath_python%" -m tools.server_dependencies
exit /b %errorlevel%
