"""Run: búsqueda 1:N de una persona dentro de un corpus externo grande.

La separación en dos pasos es LA decisión del módulo:

  indexar_corpus() — SOLO extrae y cachea. Es lo lento.
  buscar()         — compara contra lo que YA esta en cache. Es casi gratis,
                     pero NO extrae nada del corpus que no se haya indexado antes.

El corpus es una carpeta con una subcarpeta por persona (o por lo que sea que
agrupe las fotos): la identidad del candidato es el nombre de su carpeta.

Limites: `0` (o None) significa SIN LIMITE. Interpretarlo literal como "las
primeras cero carpetas" hacia que la corrida terminara al instante sin indexar
nada y sin avisar por que.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from facid.config import DEFAULT_FACE_POLICY, INDEX_DB
from facid.harness import EXTENSIONES

ProgresoIndexCB = Callable[[dict[str, Any]], None]


def _sin_limite(x: int | None) -> int | None:
    return None if not x or x <= 0 else int(x)


def descubrir_corpus(corpus_dir: str | Path, *, limite_carpetas: int | None = None,
                     limite_por_carpeta: int | None = None) -> dict[str, Any]:
    """Lista carpetas y fotos del corpus, en orden alfabetico (reproducible).

    os.scandir y no Path.iterdir() + is_dir(): is_dir() hace un stat() POR
    ENTRADA, mientras que scandir trae el tipo en la propia entrada del
    directorio. Sobre ~47 mil carpetas: 53.8 s -> 1.3 s.

    La raiz se usa LITERAL (str(corpus_dir), sin resolve()): source_path sale
    de aqui y cobertura() hace prefix-match contra ese mismo string.
    """
    raiz = str(corpus_dir)
    lc, lp = _sin_limite(limite_carpetas), _sin_limite(limite_por_carpeta)
    if not os.path.isdir(raiz):
        return {"corpus_dir": raiz, "existe": False, "carpetas": [], "n_carpetas": 0,
                "n_carpetas_total": 0, "n_fotos": 0}
    with os.scandir(raiz) as it:
        carpetas = sorted(((e.name, e.path) for e in it if e.is_dir() and not e.name.startswith(".")))
    total = len(carpetas)
    if lc:
        carpetas = carpetas[:lc]
    salida = []
    n_fotos = 0
    for nombre, ruta in carpetas:
        with os.scandir(ruta) as it:
            fotos = sorted(e.path for e in it
                           if e.is_file() and e.name.lower().endswith(EXTENSIONES))
        if lp:
            fotos = fotos[:lp]
        n_fotos += len(fotos)
        salida.append((nombre, fotos))
    return {"corpus_dir": raiz, "existe": True, "carpetas": salida, "n_carpetas": len(salida),
            "n_carpetas_total": total, "n_fotos": n_fotos}


def indexar_corpus(
    corpus_dir: str | Path,
    runtime,
    *,
    limite_carpetas: int | None = None,
    limite_por_carpeta: int | None = None,
    face_policy: str = DEFAULT_FACE_POLICY,
    on_progreso: ProgresoIndexCB | None = None,
    pausable: threading.Event | None = None,
    cancelable: threading.Event | None = None,
) -> dict[str, Any]:
    """Extrae y cachea cada foto del corpus. Retomable: lo ya guardado sale de cache.

    `pausable`: "set" = puede avanzar, "clear" = pausado. Indexar y buscar()
    compiten por el mismo CPU (ambos usan el modelo); sin esto, una busqueda
    disparada mientras el corpus se indexa se queda muerta de hambre.

    `cancelable`: "set" = detenerse en el siguiente punto seguro (entre fotos,
    nunca a mitad de una extraccion) y devolver lo que ya se alcanzo a guardar.

    Ojo con la polaridad: es INVERSA entre los dos Events, y es correcto.
    """
    from facid.store import EmbeddingStore

    cuenta = {"en_cache": 0, "nuevas": 0, "nuevas_ok": 0, "nuevas_fallidas": 0}

    def _avisar(actual: int, archivo: str, etapa: str) -> None:
        if on_progreso:
            on_progreso({"actual": actual, "total": total, "archivo": archivo, "etapa": etapa, **cuenta})

    total = 0
    _avisar(0, "", "descubriendo")
    desc = descubrir_corpus(corpus_dir, limite_carpetas=limite_carpetas, limite_por_carpeta=limite_por_carpeta)
    rutas = [r for _, fotos in desc["carpetas"] for r in fotos]
    total = len(rutas)

    ok = fallidas = 0
    detenido = False
    k = 0
    with EmbeddingStore() as store:
        for k, ruta in enumerate(rutas, 1):
            while pausable is not None and not pausable.is_set():
                if cancelable is not None and cancelable.is_set():
                    break
                _avisar(k - 1, "", "pausado")
                pausable.wait(timeout=0.5)
            if cancelable is not None and cancelable.is_set():
                detenido = True
                k -= 1
                break
            res = store.obtener(ruta, runtime, face_policy=face_policy)
            if res.get("origen") == "nueva":
                cuenta["nuevas"] += 1
                cuenta["nuevas_ok" if res["embedding"] is not None else "nuevas_fallidas"] += 1
            else:
                cuenta["en_cache"] += 1
            if res["embedding"] is not None:
                ok += 1
            else:
                fallidas += 1
            _avisar(k, os.path.basename(ruta), "indexando")
        store.commit()

    resultado = {
        "corpus_dir": desc["corpus_dir"],
        "existe": desc["existe"],
        "carpetas_vistas": desc["n_carpetas"],
        # fotos_vistas es lo que hay en el corpus (lo que vio el recorrido),
        # no lo que alcanzo a procesar: es el denominador de la cobertura.
        "fotos_vistas": desc["n_fotos"],
        "procesadas": k,
        "indexadas_ok": ok,
        "fallidas": fallidas,
        **cuenta,
        "detenido": detenido,
        "limite_carpetas": _sin_limite(limite_carpetas),
        "limite_por_carpeta": _sin_limite(limite_por_carpeta),
    }
    _avisar(k, "", "detenido" if detenido else "terminado")
    return resultado


# --- busqueda ----------------------------------------------------------------

class _MatrizCorpus:
    """Embeddings del corpus ya indexados, en memoria del proceso.

    Releer ~200 mil .npy en cada busqueda la volveria lenta; aqui se cargan
    una vez y despues solo se agregan las filas nuevas (id > max_id). Una fila
    reescrita con INSERT OR REPLACE recibe id nuevo y reemplaza a la vieja por
    source_path. Es solo una optimizacion: la verdad sigue en SQLite + .npy.
    """

    def __init__(self) -> None:
        self.max_id = 0
        self.idx: dict[str, int] = {}
        self.rutas: list[str] = []
        self.vectores: list[np.ndarray] = []
        self.matriz: np.ndarray | None = None

    def actualizar(self, conn, prefijo: str, llave: tuple[str, str, str]) -> None:
        filas = conn.execute(
            "SELECT id, source_path, npy_path FROM embeddings WHERE model_pack = ? AND rec_model_sha256 = ? "
            "AND det_size = ? AND substr(source_path, 1, ?) = ? AND id > ? ORDER BY id",
            (*llave, len(prefijo), prefijo, self.max_id),
        ).fetchall()
        if not filas and self.matriz is not None:
            return
        for f in filas:
            try:
                v = np.load(f["npy_path"]).astype(np.float32).ravel()
            except (OSError, ValueError):
                continue
            ruta = f["source_path"]
            if ruta in self.idx:
                self.vectores[self.idx[ruta]] = v
            else:
                self.idx[ruta] = len(self.rutas)
                self.rutas.append(ruta)
                self.vectores.append(v)
            self.max_id = max(self.max_id, f["id"])
        self.matriz = np.vstack(self.vectores) if self.vectores else np.zeros((0, 512), np.float32)


_MATRICES: dict[tuple, _MatrizCorpus] = {}
_MATRICES_LOCK = threading.Lock()


def _partes(source_path: str, prefijo: str) -> tuple[str, str] | None:
    resto = source_path[len(prefijo):].replace("\\", "/").split("/")
    if len(resto) < 2:
        return None
    return resto[0], resto[-1]


def buscar(
    query_paths: list[str | Path],
    corpus_dir: str | Path,
    runtime,
    *,
    limite_carpetas: int | None = None,
    limite_por_carpeta: int | None = None,
    face_policy: str = DEFAULT_FACE_POLICY,
    top_n: int = 15,
) -> dict[str, Any]:
    """Compara cada foto de referencia contra el corpus YA indexado.

    Devuelve el ranking por consulta (top_n) y un consolidado por persona del
    corpus que junta todas las consultas.
    """
    from facid.store import EmbeddingStore, det_size_str

    raiz = str(corpus_dir)
    prefijo = raiz.rstrip("\\/") + os.sep
    llave = (runtime.model_pack, runtime.rec_model_sha256, det_size_str(runtime.det_size))

    with EmbeddingStore() as store:
        consultas = []
        for q in query_paths:
            res = store.obtener(q, runtime, face_policy=face_policy)
            consultas.append((Path(q), res))
        with _MATRICES_LOCK:
            cache = _MATRICES.setdefault((str(INDEX_DB), prefijo, llave), _MatrizCorpus())
            cache.actualizar(store.conn, prefijo, llave)
            matriz = cache.matriz
            rutas = list(cache.rutas)

    # Que pertenece a quien. Con limites, solo lo que el recorrido acotado ve.
    permitidas = None
    if _sin_limite(limite_carpetas) or _sin_limite(limite_por_carpeta):
        desc = descubrir_corpus(raiz, limite_carpetas=limite_carpetas, limite_por_carpeta=limite_por_carpeta)
        permitidas = {r for _, fotos in desc["carpetas"] for r in fotos}

    filas, personas, archivos = [], [], []
    for i, r in enumerate(rutas):
        if permitidas is not None and r not in permitidas:
            continue
        p = _partes(r, prefijo)
        if p is None:
            continue
        filas.append(i)
        personas.append(p[0])
        archivos.append(p[1])
    M = matriz[filas] if filas else np.zeros((0, matriz.shape[1] if matriz is not None else 512), np.float32)
    nombres_persona, persona_idx = np.unique(np.array(personas, dtype=object), return_inverse=True) \
        if personas else (np.array([], dtype=object), np.array([], dtype=int))
    n_fotos_persona = np.bincount(persona_idx, minlength=len(nombres_persona)) if personas else np.array([])

    salida_consultas = []
    mejores_por_consulta: list[tuple[str, np.ndarray, np.ndarray]] = []  # (nombre, mejor score, idx fila)
    for q, res in consultas:
        entrada = {
            "consulta": q.name,
            "ruta": str(q),
            "error": res["error"],
            "error_message": res["error_message"],
            "det_score": res["det_score"],
            "margen_agregado": res.get("margen_agregado"),
            "coincidencias": [],
        }
        if res["embedding"] is not None and M.shape[0]:
            q_emb = res["embedding"] / np.linalg.norm(res["embedding"])
            scores = np.clip(M @ q_emb.astype(np.float32), -1.0, 1.0)
            orden = np.argsort(-scores, kind="stable")[:top_n]
            entrada["coincidencias"] = [
                {"persona": personas[j], "archivo": archivos[j], "ruta": f"{personas[j]}/{archivos[j]}",
                 "score": float(scores[j]), "orden": k + 1}
                for k, j in enumerate(orden)
            ]
            # Mejor foto por persona: orden por (persona, -score) y la primera de cada una.
            o = np.lexsort((-scores, persona_idx))
            _, primeras = np.unique(persona_idx[o], return_index=True)
            mejor_fila = o[primeras]
            mejores_por_consulta.append((q.name, scores[mejor_fila], mejor_fila))
        salida_consultas.append(entrada)

    # Consolidado por persona. Se agrega ANTES de recortar a top_n: si se
    # consolidara sobre los top_n ya recortados, una persona quedaria fuera
    # solo por no haber entrado en la lista corta de una de las consultas.
    consolidado = []
    if mejores_por_consulta:
        S = np.vstack([s for _, s, _ in mejores_por_consulta])  # consultas x personas
        promedio = S.mean(axis=0)
        mejor = S.max(axis=0)
        cual = S.argmax(axis=0)
        # Por PROMEDIO y no por mejor score, a proposito: 0.30/0.29/0.31 contra
        # tres referencias es mucho mas creible que 0.35/0.05/0.02, y ordenar
        # por el maximo pondria al segundo primero. El maximo se reporta igual.
        orden = np.argsort(-promedio, kind="stable")[:top_n]
        for k, pi in enumerate(orden):
            fila_mejor = mejores_por_consulta[cual[pi]][2][pi]
            consolidado.append({
                "persona": str(nombres_persona[pi]),
                "mejor": float(mejor[pi]),
                "promedio": float(promedio[pi]),
                "n_consultas": len(mejores_por_consulta),
                "n_fotos_corpus": int(n_fotos_persona[pi]),
                "mejor_ruta": f"{personas[fila_mejor]}/{archivos[fila_mejor]}",
                "por_consulta": {nombre: float(s[pi]) for nombre, s, _ in mejores_por_consulta},
                "orden": k + 1,
            })

    return {
        "corpus_dir": raiz,
        "n_indexado": int(M.shape[0]),
        "n_carpetas_indexadas": int(len(nombres_persona)),
        "top_n": top_n,
        "n_consultas_ok": len(mejores_por_consulta),
        "consultas": salida_consultas,
        "consolidado": consolidado,
    }
