@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set "SIM=.venv-workbench\Scripts\python.exe"
if not exist "%SIM%" goto bootstrap
"%SIM%" -B -c "import cv2, mujoco, numpy, PIL, scipy" >nul 2>nul
if not errorlevel 1 goto runtime
:bootstrap
echo Preparing the local simulator in .venv-workbench with Python 3.12...
where uv.exe >nul 2>nul
if errorlevel 1 goto usepip
if exist "%SIM%" goto installuv
uv venv .venv-workbench --python 3.12
if errorlevel 1 goto failed
:installuv
uv pip install --python "%SIM%" -r scripts\rua_board\requirements.txt
if errorlevel 1 goto failed
goto runtime
:usepip
if exist "%SIM%" goto installpip
py -3.12 -m venv .venv-workbench
if errorlevel 1 goto failed
:installpip
"%SIM%" -m pip install -r scripts\rua_board\requirements.txt
if errorlevel 1 goto failed
:runtime
"%SIM%" -B scripts\rua_board\prepare.py
if errorlevel 1 echo Browser Python unavailable. Replay and manual mode can still work.
"%SIM%" -B scripts\rua_board\serve.py --open %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Check Python 3.12 and the instructions at docs\agent-rua\workbench\README.md
pause
exit /b 1
