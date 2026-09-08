@echo off
REM Starts backend (:8000) and frontend (:5173) in two windows. Double-click or run: dev.cmd
cd /d "%~dp0"

if not exist "backend\.venv\Scripts\python.exe" (
  echo Creating virtualenv...
  python -m venv backend\.venv || goto :fail
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt || goto :fail
)
if not exist "backend\.env" copy backend\.env.example backend\.env >nul
if not exist "frontend\node_modules" (
  echo Installing npm packages...
  cmd /c "cd frontend && npm install" || goto :fail
)

backend\.venv\Scripts\python.exe backend\manage.py migrate || goto :fail

start "backend"  cmd /k "backend\.venv\Scripts\python.exe backend\manage.py runserver"
start "frontend" cmd /k "cd frontend && npm run dev"

echo.
echo Backend  http://127.0.0.1:8000
echo Frontend http://localhost:5173
echo Close the two opened windows to stop.
exit /b 0

:fail
echo.
echo Setup failed - see the error above.
pause
exit /b 1
