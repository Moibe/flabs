"""Arma un GIF animado con los rostros indexados de una persona del corpus.

Vive en scripts/ y no en el CLI de facid a proposito: `facid` es el
instrumento de medicion (extraer, comparar, calibrar) y esto es una utilidad
de visualizacion. Meterlo ahi ensuciaria esa frontera.

Usa las fotos que TIENEN rostro detectado (las que estan en embeddings), no
todo el contenido de la carpeta: un GIF con los recortes que dieron NO_FACE
mostraria nucas y manos entre las caras.

Uso:
    python scripts/gif_persona.py <carpeta_persona> [--corpus RUTA] [-o salida.gif]
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from facid.config import CORPUS_DIR, INDEX_DB, OUT_DIR  # noqa: E402


def _orden_numerico(ruta: str) -> tuple:
    # Por NUMERO y no por texto: alfabeticamente '122943' < '9524', que dejaria
    # el GIF en un orden que no corresponde a como se fueron capturando las fotos.
    stem = Path(ruta).stem
    m = re.search(r"\d+", stem)
    return (int(m.group()) if m else float("inf"), stem)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("persona", help="nombre de la carpeta de la persona dentro del corpus")
    p.add_argument("--corpus", default=str(CORPUS_DIR), help=f"raiz del corpus (default: {CORPUS_DIR})")
    p.add_argument("-o", "--salida", default=None, help="default: out/gif_<persona>.gif")
    p.add_argument("--lado", type=int, default=160, help="lado de cada cuadro en px")
    p.add_argument("--ms", type=int, default=120, help="duracion de cada cuadro")
    p.add_argument("--max", type=int, default=300, help="maximo de cuadros")
    args = p.parse_args(argv)

    if "/" in args.persona or "\\" in args.persona or args.persona in (".", ".."):
        print(f"nombre de persona invalido: {args.persona!r}", file=sys.stderr)
        return 2
    if not INDEX_DB.is_file():
        print(f"No existe {INDEX_DB}: indexa el corpus primero.", file=sys.stderr)
        return 1

    # Solo lectura: esto nunca debe poder escribir la cache.
    con = sqlite3.connect(f"file:{INDEX_DB.as_posix()}?mode=ro", uri=True, timeout=30.0)
    prefijo = str(args.corpus).rstrip("\\/") + os.sep + args.persona + os.sep
    rutas = [r[0] for r in con.execute(
        "SELECT DISTINCT source_path FROM embeddings WHERE substr(source_path, 1, ?) = ?",
        (len(prefijo), prefijo))]
    con.close()
    if not rutas:
        print(f"No hay rostros indexados de {args.persona!r} en {args.corpus}", file=sys.stderr)
        return 1
    rutas.sort(key=_orden_numerico)
    rutas = rutas[: args.max]

    from PIL import Image, ImageOps  # perezoso: solo esta utilidad lo necesita

    cuadros, omitidas = [], 0
    for r in rutas:
        try:
            with Image.open(r) as im:
                cuadros.append(ImageOps.fit(im.convert("RGB"), (args.lado, args.lado)))
        except (OSError, ValueError):
            omitidas += 1  # ilegible: se cuenta, no se aborta
    if not cuadros:
        print("Ninguna foto se pudo leer.", file=sys.stderr)
        return 1
    salida = Path(args.salida) if args.salida else OUT_DIR / f"gif_{args.persona}.gif"
    salida.parent.mkdir(parents=True, exist_ok=True)
    cuadros[0].save(salida, save_all=True, append_images=cuadros[1:], duration=args.ms, loop=0)
    extra = f" ({omitidas} ilegibles omitidas)" if omitidas else ""
    print(f"{salida}: {len(cuadros)} cuadros{extra}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
