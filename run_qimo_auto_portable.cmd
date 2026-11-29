@echo off
cd /d "%~dp0"
set PYTHONNOUSERSITE=1
set "QIMO_PYTHON=py -3.10"
if exist "%~dp0python310\python.exe" set QIMO_PYTHON="%~dp0python310\python.exe"
if /i "%~1"=="--login-only" (
    %QIMO_PYTHON% -u -B -c "from pathlib import Path; import zongti_auth as auth; auth._login_once(120, Path(auth.__file__).with_name('chromedriver.exe'))"
    exit /b
)
%QIMO_PYTHON% "%~dp0qimo_booking.py"
echo.
pause
