@echo off
setlocal
pushd "%~dp0" || exit /b 1
call "%~dp0tools\server_python.bat"
if errorlevel 1 (
    popd
    pause
    exit /b 1
)
"%offerpath_python%" -m mailcheck.web.supervisor --request-restart
set "result=%errorlevel%"
if "%result%"=="3" (
    echo Starting OfferPath...
    call "%~dp0start.bat" --checked
    goto finished
)
if not "%result%"=="0" pause
popd
exit /b %result%
:finished
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
