"""Rutas y constantes del paquete.

Todo se lee A NIVEL DE MÓDULO, en el import. Las variables de entorno existen
para poder apuntar a otro set (o a un temporal en las pruebas) sin tocar el
codigo ni mover fotos de lugar — por eso las pruebas las fijan ANTES de
importar cualquier cosa de facid.
"""

from __future__ import annotations

import os
from pathlib import Path

from facid.errors import FacePolicy

REPO_ROOT = Path(__file__).resolve().parent.parent


def _ruta_env(nombre: str, default: Path | str) -> Path:
    # expanduser() y NO resolve(): ver CORPUS_DIR.
    valor = os.environ.get(nombre)
    return Path(valor).expanduser() if valor else Path(default).expanduser()


DATA_DIR = _ruta_env("FACID_DATA", REPO_ROOT / "data")
OUT_DIR = _ruta_env("FACID_OUT", REPO_ROOT / "out")
EMBEDDINGS_DIR = OUT_DIR / "embeddings"

# Compartido por EmbeddingStore (cache) e HistorialStore (lo que se ha hecho).
INDEX_DB = OUT_DIR / "index.sqlite"

# Corpus externo por default para Run. Es especifico de la maquina donde nacio
# el proyecto; en cualquier otra se registra el propio desde el tablero.
#
# expanduser() y no resolve(): este string tiene que ser BYTE A BYTE el mismo
# que guardan las filas viejas del historial y el mismo con el que
# descubrir_corpus() arma source_path. Un resolve() podria diferir en
# mayusculas o symlinks y romper en silencio el prefix-match de cobertura().
CORPUS_DIR = _ruta_env("FACID_CORPUS", r"C:\Moibe\code\chaturlist\rostros")

# Los pesos viven DENTRO del repo (models/<pack>/, gitignored) para que doctor
# pueda hashearlos: la etiqueta del pack puede mentir, el hash no.
MODEL_ROOT = _ruta_env("FACID_MODEL_ROOT", REPO_ROOT)
MODEL_PACK = os.environ.get("FACID_MODEL_PACK") or "buffalo_l"

# Los otros modulos del pack (landmarks 3D, genderage) no se usan y solo
# agregan superficie de fallo y tiempo de carga.
ALLOWED_MODULES = ("detection", "recognition")

# Cambia el crop y por lo tanto el embedding -> forma parte de la llave de
# cache. Cambiarlo invalida embeddings previos, a proposito.
DET_SIZE = (640, 640)

DEFAULT_FACE_POLICY = FacePolicy.STRICT
DEFAULT_DEVICE = os.environ.get("FACID_DEVICE") or "cuda"
