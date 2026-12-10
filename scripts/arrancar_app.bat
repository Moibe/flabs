@echo off
REM ============================================================================
REM  facid - levanta el API y el tablero con doble clic.
REM
REM Un solo comando levanta LAS DOS COSAS: web\scripts\dev.mjs arranca uvicorn
REM (API en el 8007), espera a que /health responda, y recien entonces lanza
REM Vite (tablero en el 5200). Por eso no hace falta un .bat por proceso.
REM
REM Si el API ya esta arriba, dev.mjs lo detecta y NO levanta un segundo: se
REM engancha al que hay. Y si el 8007 lo tiene otro servicio que no es facid,
REM avisa y no arranca, en vez de competir por la misma base.
REM ============================================================================
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo No encuentro .venv\Scripts\python.exe
  echo Crea el entorno primero ^(ver README, seccion Windows^).
  pause
  exit /b 1
)
if not exist "web\node_modules" (
  echo Falta web\node_modules. Corre una vez:  cd web  y luego  npm install
  pause
  exit /b 1
)

REM Vite tiene strictPort:false, asi que si el 5200 esta ocupado se mueve al
REM 5201 y el tablero abriria en otra direccion sin decir nada aqui.
netstat -ano -p TCP | findstr /R /C:":5200 .*LISTENING" >nul
if not errorlevel 1 (
  echo AVISO: el puerto 5200 ya esta ocupado. Vite se movera al siguiente libre
  echo ^(5201, 5202...^) y el tablero NO abrira en http://localhost:5200.
  choice /c SN /m "Seguir de todos modos"
  if errorlevel 2 exit /b 1
)

echo.
echo   API      http://127.0.0.1:8007   ^(docs: http://127.0.0.1:8007/docs^)
echo   Tablero  http://localhost:5200
echo   Ctrl+C detiene las dos.
echo.
cd web
call npm run dev
pause
