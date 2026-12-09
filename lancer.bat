@echo off
cd /d "%~dp0"
set PYEXE=
if exist "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" set PYEXE=%LOCALAPPDATA%\Programs\Python\Python314\python.exe
if "%PYEXE%"=="" if exist "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" set PYEXE=%LOCALAPPDATA%\Programs\Python\Python314\python.exe
if "%PYEXE%"=="" if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set PYEXE=%LOCALAPPDATA%\Programs\Python\Python313\python.exe
if "%PYEXE%"=="" set PYEXE=python
"%PYEXE%" -c "import fastapi, uvicorn, cryptography, multipart" 2>nul
if errorlevel 1 "%PYEXE%" -m pip install -r requirements.txt
echo Demarrage de DROPMASTER sur http://127.0.0.1:8010
"%PYEXE%" run.py
pause
