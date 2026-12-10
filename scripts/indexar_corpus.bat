@echo off
REM ============================================================================
REM  facid - indexa el corpus de Run desde la terminal, sin abrir el tablero.
REM
REM Esto NO necesita el tablero ni Vite: habla directo con facid y escribe en
REM la MISMA cache (out\index.sqlite) que usa Run. Lo que se indexe aqui ya
REM queda disponible para buscar desde el navegador, y al reves.
REM
REM Es la corrida larga: decenas de miles de fotos, horas en CPU. Se puede
REM cortar con Ctrl+C sin perder nada - la proxima vez retoma donde quedo,
REM porque la cache es por contenido (sha256), no por corrida.
REM
REM Uso:  indexar_corpus.bat                 (el corpus de FACID_CORPUS / config.py)
REM       indexar_corpus.bat D:\fotos\corpus (cualquier otra carpeta)
REM ============================================================================
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo No encuentro .venv\Scripts\python.exe ^(ver README, seccion Windows^).
  pause
  exit /b 1
)

REM Dos procesos indexando el mismo corpus no corrompen nada (la cache es por
REM sha256 y SQLite espera su turno), pero duplican el trabajo.
curl -s -o nul -m 1 http://127.0.0.1:8007/health
if not errorlevel 1 (
  echo AVISO: el API de facid esta arriba. Si el tablero ya esta indexando, esto
  echo duplica el trabajo ^(no corrompe nada: la cache es por sha256 y SQLite
  echo espera su turno^). Revisa antes:
  echo   http://127.0.0.1:8007/api/corpus/indexar/estado
  echo.
)

REM Sin esto las lineas de avance no se ven hasta que se llena el buffer.
set PYTHONUNBUFFERED=1
REM --device cpu explicito: esta maquina no tiene GPU NVIDIA, y el default de
REM facid es cuda.
".venv\Scripts\python.exe" -m facid indexar-corpus --device cpu %*
echo.
pause
