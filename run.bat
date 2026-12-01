@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Missing project virtual environment. See README.md for setup.
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -m photocropmanager %*
set "APP_EXIT_CODE=%ERRORLEVEL%"
popd
exit /b %APP_EXIT_CODE%
