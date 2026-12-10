"""Manifiesto de pares etiquetados -> CSV de scores, y generación del manifiesto.

La corrida va en dos pasadas:

  1. extraccion — cada imagen UNICA se procesa una sola vez (y se cachea)
  2. comparacion — los pares se resuelven contra los embeddings ya guardados

Por eso agregar pares nuevos a un manifiesto no reprocesa las imagenes viejas.

Las rutas del manifiesto se resuelven RELATIVAS AL PROPIO ARCHIVO de
manifiesto: desde manifests/ se escribe `../data/yo/01_ancla.jpg`.
"""

from __future__ import annotations

import csv
import itertools
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from facid.compare import compare
from facid.config import DEFAULT_FACE_POLICY

EXTENSIONES = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
MODO_ANCLA = "ancla"
MODO_TODOS = "todos"
MODOS = (MODO_ANCLA, MODO_TODOS)

# (actual, total, archivo, etapa)
ProgresoCB = Callable[[int, int, str, str], None]

# Las 7 primeras son contrato del encargo (hay una prueba que las fija); el
# resto es auditoria.
COLUMNAS_CSV = [
    "img_a", "img_b", "same_person", "score", "det_score_a", "det_score_b", "notes",
    "pair_ok", "error_a", "error_b", "n_faces_a", "n_faces_b",
    "face_selection_a", "face_selection_b", "sha256_a", "sha256_b",
    "provider_a", "provider_b",
]


class ManifestError(ValueError):
    """El manifiesto no existe, no es JSON, o alguna entrada está mal formada."""


def _resolver(base: Path, ruta: str) -> Path:
    p = Path(ruta).expanduser()
    if not p.is_absolute():
        p = base / p
    return Path(os.path.normpath(p))


def cargar_manifiesto(path: str | Path) -> list[dict[str, Any]]:
    """Lee y valida el manifiesto. Cada par trae además `ruta_a`/`ruta_b` resueltas."""
    path = Path(path)
    if not path.is_file():
        raise ManifestError(f"No existe el manifiesto: {path}")
    try:
        datos = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ManifestError(f"{path.name} no es JSON valido: {e}") from e
    if not isinstance(datos, list):
        raise ManifestError(f"{path.name}: se esperaba una LISTA de pares, llego {type(datos).__name__}")

    base = path.resolve().parent
    pares = []
    for i, e in enumerate(datos):
        donde = f"{path.name}[{i}]"
        if not isinstance(e, dict):
            raise ManifestError(f"{donde}: cada par debe ser un objeto")
        for k in ("img_a", "img_b"):
            if not isinstance(e.get(k), str) or not e[k].strip():
                raise ManifestError(f"{donde}: falta '{k}' (ruta de imagen)")
        if not isinstance(e.get("same_person"), bool):
            raise ManifestError(
                f"{donde}: 'same_person' debe ser true/false. Un par sin etiqueta "
                "envenena la calibracion y nada te avisa."
            )
        notes = e.get("notes", "")
        pares.append({
            "img_a": e["img_a"],
            "img_b": e["img_b"],
            "same_person": e["same_person"],
            "notes": "" if notes is None else str(notes),
            "ruta_a": _resolver(base, e["img_a"]),
            "ruta_b": _resolver(base, e["img_b"]),
        })
    return pares


def imagenes_unicas(pares: list[dict[str, Any]]) -> list[Path]:
    """Imagenes distintas del manifiesto, en orden de aparicion.

    Expuesta aparte porque quien reporta progreso necesita el total ANTES de
    arrancar el hilo que extrae, para no mostrar una barra en 0/0 mientras
    carga el modelo.
    """
    vistas: dict[str, Path] = {}
    for p in pares:
        for r in (p["ruta_a"], p["ruta_b"]):
            vistas.setdefault(os.path.normcase(str(r)), r)
    return list(vistas.values())


def _fmt(x: float | None, nd: int = 6) -> str:
    return "" if x is None else f"{x:.{nd}f}"


def run_manifest(
    manifest_path: str | Path,
    runtime,
    csv_out: str | Path,
    *,
    face_policy: str = DEFAULT_FACE_POLICY,
    force: bool = False,
    verbose: bool = True,
    on_progreso: ProgresoCB | None = None,
) -> dict[str, Any]:
    from facid.store import EmbeddingStore

    pares = cargar_manifiesto(manifest_path)
    unicas = imagenes_unicas(pares)
    total = len(unicas)

    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    # 1. extraccion: cada imagen una sola vez
    resultados: dict[str, dict[str, Any]] = {}
    origenes: Counter = Counter()
    with EmbeddingStore() as store:
        for i, ruta in enumerate(unicas, 1):
            res = store.obtener(ruta, runtime, face_policy=face_policy, force=force)
            resultados[os.path.normcase(str(ruta))] = res
            origenes[res.get("origen", "nueva")] += 1
            if on_progreso:
                on_progreso(i, total, ruta.name, "extraccion")
            estado = res["error"] or f"det={res['det_score']:.3f}"
            if res.get("margen_agregado"):
                estado += f" (+{res['margen_agregado']:.0%} margen)"
            log(f"  [{i}/{total}] {ruta.name}: {estado}  ({res.get('origen')})")

    # 2. comparacion: incluso miles de pares se resuelven en el orden de un
    # segundo, asi que no amerita progreso por par — un solo aviso de etapa.
    if on_progreso:
        on_progreso(total, total, "", "comparacion")

    csv_out = Path(csv_out)
    csv_out.parent.mkdir(parents=True, exist_ok=True)
    errores: Counter = Counter()
    providers: Counter = Counter()
    ok = 0
    with open(csv_out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS_CSV)
        w.writeheader()
        for p in pares:
            ra = resultados[os.path.normcase(str(p["ruta_a"]))]
            rb = resultados[os.path.normcase(str(p["ruta_b"]))]
            par_ok = ra["embedding"] is not None and rb["embedding"] is not None
            # Un par sin score NO es un score de 0: se deja vacio y calibrate
            # lo cuenta aparte en vez de contaminar la distribucion.
            score = compare(ra["embedding"], rb["embedding"]) if par_ok else None
            ok += int(par_ok)
            for r in (ra, rb):
                if r["error"]:
                    errores[r["error"]] += 1
                if r.get("provider"):
                    providers[r["provider"]] += 1
            w.writerow({
                "img_a": p["img_a"],
                "img_b": p["img_b"],
                "same_person": "true" if p["same_person"] else "false",
                "score": _fmt(score),
                "det_score_a": _fmt(ra["det_score"], 4),
                "det_score_b": _fmt(rb["det_score"], 4),
                "notes": p["notes"],
                "pair_ok": "true" if par_ok else "false",
                "error_a": ra["error"] or "",
                "error_b": rb["error"] or "",
                "n_faces_a": ra["n_faces_detected"],
                "n_faces_b": rb["n_faces_detected"],
                "face_selection_a": ra["face_selection"] or "",
                "face_selection_b": rb["face_selection"] or "",
                "sha256_a": ra["image_sha256"] or "",
                "sha256_b": rb["image_sha256"] or "",
                "provider_a": ra.get("provider") or "",
                "provider_b": rb.get("provider") or "",
            })

    resumen = {
        "csv": str(csv_out),
        "pares": len(pares),
        "pares_ok": ok,
        "descartados": len(pares) - ok,
        "imagenes_unicas": total,
        "en_cache": origenes["cache"] + origenes["cache_fallo"],
        "nuevas": origenes["nueva"],
        "errores": dict(errores),
        "providers": dict(providers),
    }
    log(
        f"\n{ok}/{len(pares)} pares con score -> {csv_out}  "
        f"({resumen['en_cache']} imagenes de cache, {resumen['nuevas']} nuevas)"
    )
    if resumen["descartados"]:
        log(f"  {resumen['descartados']} pares descartados por fallo de extraccion: {dict(errores)}")
    return resumen


def descubrir_personas(data_dir: str | Path) -> dict[str, list[Path]]:
    """Una subcarpeta = una persona. La identidad la da la carpeta, no el
    nombre del archivo. Ordenado alfabeticamente para que correr esto dos
    veces produzca el mismo manifiesto."""
    data_dir = Path(data_dir)
    personas: dict[str, list[Path]] = {}
    if not data_dir.is_dir():
        return personas
    with os.scandir(data_dir) as it:
        carpetas = sorted((e for e in it if e.is_dir() and not e.name.startswith(".")), key=lambda e: e.name)
    for c in carpetas:
        with os.scandir(c.path) as it:
            fotos = sorted(
                (Path(e.path) for e in it
                 if e.is_file() and not e.name.startswith(".") and e.name.lower().endswith(EXTENSIONES)),
                key=lambda p: p.name,
            )
        if fotos:
            personas[c.name] = fotos
    return personas


def init_manifest(
    data_dir: str | Path,
    salida: str | Path,
    *,
    modo: str = MODO_ANCLA,
    excluir: set[str] | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Genera el manifiesto a partir de la estructura de carpetas.

    misma carpeta = misma persona; carpeta distinta = personas distintas. Es el
    paso más propenso a errores hecho a mano: un same_person equivocado
    envenena la calibración y nada te avisa.

    modo 'ancla' (default): en cada persona la primera foto es el ancla y se
    compara contra las demás; entre personas sólo se comparan las anclas.
    modo 'todos': Da muchos mas pares SIN agregar informacion nueva (salen de
    las mismas fotos), asi que estrecha los intervalos de confianza sin
    justificarlo. Usalo para explorar, no para reportar un threshold.

    `excluir`: rutas relativas a data_dir ("persona/archivo.jpg") que el
    usuario sacó de esta corrida desde el picker del tablero.
    """
    if modo not in MODOS:
        raise ValueError(f"modo invalido: {modo!r} (opciones: {MODOS})")
    data_dir = Path(data_dir)
    salida = Path(salida)
    excluir = {e.replace("\\", "/") for e in (excluir or set())}

    personas: dict[str, list[Path]] = {}
    n_excluidas = 0
    for persona, fotos in descubrir_personas(data_dir).items():
        quedan = []
        for f in fotos:
            if f"{persona}/{f.name}" in excluir:
                n_excluidas += 1
            else:
                quedan.append(f)
        if quedan:
            personas[persona] = quedan

    base = salida.resolve().parent

    def rel(p: Path) -> str:
        return os.path.relpath(p.resolve(), base).replace("\\", "/")

    pares: list[dict[str, Any]] = []
    avisos: list[dict[str, str]] = []
    nombres = list(personas)

    for persona, fotos in personas.items():
        if len(fotos) < 2:
            avisos.append({
                "codigo": "sin_pares_match",
                "detalle": f"'{persona}' tiene una sola foto: no aporta pares de misma persona.",
            })
            continue
        if modo == MODO_ANCLA:
            combos = [(fotos[0], f) for f in fotos[1:]]
        else:
            combos = list(itertools.combinations(fotos, 2))
        for a, b in combos:
            pares.append({"img_a": rel(a), "img_b": rel(b), "same_person": True,
                          "notes": f"{persona}: {a.stem} vs {b.stem}"})

    for pa, pb in itertools.combinations(nombres, 2):
        if modo == MODO_ANCLA:
            combos = [(personas[pa][0], personas[pb][0])]
        else:
            combos = list(itertools.product(personas[pa], personas[pb]))
        for a, b in combos:
            pares.append({"img_a": rel(a), "img_b": rel(b), "same_person": False,
                          "notes": f"{pa} vs {pb}"})

    if len(nombres) < 2:
        avisos.append({
            "codigo": "sin_pares_nonmatch",
            "detalle": "Hace falta al menos 2 personas para tener pares de personas distintas.",
        })

    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(json.dumps(pares, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    n_match = sum(p["same_person"] for p in pares)
    n_nonmatch = len(pares) - n_match
    resumen = {
        "salida": str(salida),
        "modo": modo,
        "personas": len(nombres),
        "fotos": sum(len(f) for f in personas.values()),
        "excluidas": n_excluidas,
        "pares": len(pares),
        "match": n_match,
        "nonmatch": n_nonmatch,
        "fmr_minima_medible": (1.0 / n_nonmatch) if n_nonmatch else None,
        "avisos": avisos,
    }
    if verbose:
        print(
            f"{salida}: {len(pares)} pares ({n_match} match, {n_nonmatch} non-match) "
            f"de {resumen['fotos']} fotos de {len(nombres)} personas, modo '{modo}'."
        )
        if n_excluidas:
            print(f"  {n_excluidas} foto(s) excluida(s) a peticion.")
        for a in avisos:
            print(f"  AVISO: {a['detalle']}")
        if n_nonmatch:
            print(
                f"\nCon {n_nonmatch} pares non-match, la FMR mas chica que vas a poder MEDIR es "
                f"1/{n_nonmatch} = {1 / n_nonmatch:.1%}. Si necesitas resolucion mas fina, lo que "
                "hace falta son mas PERSONAS, no mas pares."
            )
        print("Revisa las 'notes': son lo unico que te va a explicar un par raro despues.")
    return resumen
