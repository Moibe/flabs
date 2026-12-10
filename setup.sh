#!/usr/bin/env bash
# setup.sh — instala facid en Linux (Ubuntu + NVIDIA es el camino previsto).
#
#   ./setup.sh              # venv + dependencias + modelos (GPU con CUDA de sistema)
#   ./setup.sh --cuda-pip   # ademas instala CUDA/cuDNN como ruedas pip
#   ./setup.sh --cpu        # solo CPU: instala onnxruntime en vez de -gpu
#
# Termina corriendo `facid doctor`, que es quien de verdad dice si quedaste en
# GPU o en CPU. Si el doctor dice CPU y esperabas GPU, el setup NO quedo bien.
#
# En Windows este script no corre: ver la seccion Windows del README.
set -euo pipefail
cd "$(dirname "$0")"

MODO="gpu"
CUDA_PIP=0
for arg in "$@"; do
  case "$arg" in
    --cpu) MODO="cpu" ;;
    --cuda-pip) CUDA_PIP=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "opcion desconocida: $arg" >&2; exit 2 ;;
  esac
done

paso() { printf '\n== %s\n' "$*"; }
aviso() { printf '   AVISO: %s\n' "$*"; }

# --- 0. sistema -----------------------------------------------------------------
paso "0. sistema"
if [[ "$(uname -s)" != "Linux" ]]; then
  aviso "esto esta pensado para Linux; en $(uname -s) puede no funcionar tal cual."
fi
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || { echo "No encuentro $PY" >&2; exit 1; }
echo "   python: $($PY --version)"

# --- 1. GPU -----------------------------------------------------------------------
if [[ "$MODO" == "gpu" ]]; then
  paso "1. GPU"
  if command -v nvidia-smi >/dev/null; then
    nvidia-smi --query-gpu=name,driver_version,compute_cap --format=csv,noheader || true
    CAP="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -n1 || true)"
    if [[ "$CAP" == 12.* ]]; then
      # Blackwell / sm_120 (RTX 50xx): exige onnxruntime-gpu >=1.22 sobre CUDA
      # 12.8+. Con una version anterior el provider CUDA carga pero no tiene
      # kernels y onnxruntime se cae a CPU en silencio.
      aviso "Blackwell (sm_120): hace falta onnxruntime-gpu>=1.22 + CUDA 12.8+ y cuDNN 9."
    fi
  else
    aviso "no hay nvidia-smi: sin driver NVIDIA no hay GPU. Considera ./setup.sh --cpu"
  fi
fi

# --- 2. venv ------------------------------------------------------------------------
paso "2. entorno virtual"
if ! "$PY" -c "import venv, ensurepip" 2>/dev/null; then
  echo "Falta el modulo venv: sudo apt install python3-venv" >&2
  exit 1
fi
[[ -d .venv ]] || "$PY" -m venv .venv
VPY=".venv/bin/python"
"$VPY" -m pip install --upgrade pip -q
command -v gcc >/dev/null || aviso "no hay gcc: insightface se compila desde fuente (sudo apt install build-essential)"
# numpy<2.0 y cython ANTES: deben existir antes de compilar insightface.
"$VPY" -m pip install "numpy<2.0" cython -q

# --- 2b. dependencias -----------------------------------------------------------------
paso "2b. dependencias"
"$VPY" -m pip install -r requirements.txt -q
# Evita que convivan onnxruntime y onnxruntime-gpu: ambos exponen el mismo
# modulo y cual gana depende del orden de instalacion. Fuente clasica de
# "tengo onnxruntime-gpu instalado pero corre en CPU".
if [[ "$MODO" == "gpu" ]]; then
  "$VPY" -m pip uninstall -y onnxruntime >/dev/null 2>&1 || true
  "$VPY" -m pip install "onnxruntime-gpu>=1.22" -q
else
  "$VPY" -m pip uninstall -y onnxruntime-gpu >/dev/null 2>&1 || true
  "$VPY" -m pip install "onnxruntime>=1.22" -q
fi

# --- 2c. CUDA/cuDNN por pip (opcional) ---------------------------------------------------
if [[ "$CUDA_PIP" == 1 && "$MODO" == "gpu" ]]; then
  paso "2c. CUDA + cuDNN como ruedas pip"
  # facid.runtime las precarga con ctypes al arrancar, asi que no hace falta
  # exportar LD_LIBRARY_PATH.
  "$VPY" -m pip install "nvidia-cuda-runtime-cu12" "nvidia-cublas-cu12" "nvidia-cufft-cu12" \
    "nvidia-curand-cu12" "nvidia-cusparse-cu12" "nvidia-cusolver-cu12" "nvidia-cudnn-cu12>=9" -q
fi

# --- 3. modelos -------------------------------------------------------------------------
paso "3. modelos (buffalo_l, ~300 MB)"
# Unica vez que este proyecto toca la red. La inferencia es 100% local.
"$VPY" - <<'PYEOF'
from pathlib import Path
from insightface.utils.storage import ensure_available
from facid.config import MODEL_PACK, MODEL_ROOT
destino = ensure_available("models", MODEL_PACK, root=str(MODEL_ROOT))
print("   modelos en", destino)
for p in sorted(Path(destino).glob("*.onnx")):
    print(f"   {p.name:<20} {p.stat().st_size / 1e6:7.1f} MB")
PYEOF

# --- 4. verificacion ----------------------------------------------------------------------
paso "4. verificacion: facid doctor"
mkdir -p out
DEVICE="cuda"; [[ "$MODO" == "cpu" ]] && DEVICE="cpu"
if "$VPY" -m facid doctor --device "$DEVICE" --json out/entorno.json; then
  printf '\nListo. Activa el entorno con:  source .venv/bin/activate\n'
else
  echo
  echo "El doctor fallo. Si pediste GPU y quedo en CPU:"
  echo "  - sin CUDA de sistema:       ./setup.sh --cuda-pip"
  echo "  - si el stack CUDA pelea:    ./setup.sh --cpu   (la calibracion sigue siendo valida)"
  exit 1
fi
