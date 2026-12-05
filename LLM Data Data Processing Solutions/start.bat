@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PORT=8790
if not "%LDPS_PORT%"=="" set PORT=%LDPS_PORT%

echo [LDPS] Agent Eval Studio - LLM Data Processing Solution

set PYEXE=
for %%P in (python.exe py.exe) do (
  if not defined PYEXE for /f "delims=" %%I in ('where %%P 2^>nul') do if not defined PYEXE set "PYEXE=%%I"
)
for %%C in ("%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\miniconda3\python.exe" "C:\ProgramData\anaconda3\python.exe" "C:\ProgramData\miniconda3\python.exe") do (
  if not defined PYEXE if exist %%C set "PYEXE=%%~C"
)
if not exist ".venv\Scripts\python.exe" (
  echo [LDPS] creating virtual environment .venv with %PYEXE% ...
  "%PYEXE%" -m venv .venv || goto :fail
)
set VPY=.venv\Scripts\python.exe

echo [LDPS] installing Python dependencies ...
%VPY% -m pip install -q --disable-pip-version-check -r requirements.txt || %VPY% -m pip install -q -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple || goto :fail

if not exist "web\index.html" (
  where npm >nul 2>nul && (
    echo [LDPS] building the UI once ^(npm^) ...
    pushd frontend && call npm install --no-audit --no-fund && call npm run build && popd
  ) || echo [LDPS] web\ is missing and npm is not installed: the API still works at /docs
)

if not exist "data\ldps.db" (
  echo [LDPS] seeding sample data and preset benchmarks ^(first run, about 3 minutes^) ...
  set LDPS_FAST=1
  %VPY% -m backend.seed || goto :fail
  set LDPS_FAST=
)

echo [LDPS] open http://127.0.0.1:%PORT%
start "" http://127.0.0.1:%PORT%
%VPY% -m uvicorn backend.main:app --host 127.0.0.1 --port %PORT%
goto :eof

:fail
echo [LDPS] start failed. See the messages above.
pause
exit /b 1
