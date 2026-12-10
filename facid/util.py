"""Utilidades sin dependencias del resto del paquete."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    """sha256 del CONTENIDO del archivo: la identidad canónica de una imagen.

    La ruta puede cambiar, el contenido no. Sin esto no se puede reusar un
    embedding entre corridas ni afirmar que dos experimentos vieron el mismo
    pixel.
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloque in iter(lambda: f.read(chunk), b""):
            h.update(bloque)
    return h.hexdigest()


def utc_now_iso() -> str:
    """Marca de tiempo UTC, ISO 8601, a segundos."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
