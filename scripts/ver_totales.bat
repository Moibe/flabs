@echo off
REM ============================================================================
REM  facid - cuantas caras llevas del corpus, al instante.
REM
REM Solo CONSULTA: no carga el modelo ni toca una sola foto, sale todo de
REM out\index.sqlite. Por eso responde al instante aunque el corpus tenga
REM decenas de miles de fotos, y da igual si hay una indexacion corriendo.
REM
REM Sin argumentos muestra todos los corpus registrados en el tablero.
REM ============================================================================
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo No encuentro .venv\Scripts\python.exe ^(ver README, seccion Windows^).
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m facid cobertura %*
echo.
pause
