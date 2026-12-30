@echo off
setlocal
pushd "%~dp0" || exit /b 1

set "OFFERPATH_WORKER_MODE=shared"
set "OFFERPATH_API_WORKERS=2"
set "OFFERPATH_COLLECTION_WORKERS=2"
set "OFFERPATH_MODEL_WORKERS=2"
set "OFFERPATH_PUBLIC_URL=https://app.offerpath.bid"

if "%~1"=="--checked" if defined offerpath_python goto launch
call "%~dp0tools\server_python.bat"
if errorlevel 1 (
    popd
    pause
    exit /b 1
)
:launch
"%offerpath_python%" -m mailcheck.web.supervisor --prompt-broker --no-open --tunnel --allow-host app.offerpath.bid --max-workspaces 30

set "offerpath_exit_code=%errorlevel%"
popd
exit /b %offerpath_exit_code%
