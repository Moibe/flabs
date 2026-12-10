"""Estructura de dependencia del set: qué tan independientes son (no) los pares.

Los intervalos Clopper-Pearson asumen que cada par es una observacion
independiente. En un set de verificacion facial eso es falso: los pares se
construyen combinando un puñado de fotos, y la foto ancla suele aparecer en
casi todos los pares match de su persona. Si esa foto salio mal, no arrastra un
par: arrastra todos los suyos, juntos.

Este modulo no arregla el intervalo (con 3-4 personas no hay forma honesta de
hacerlo). Hace algo mas util: mide y declara la dependencia.

- `estructura`: identidades deducidas de los propios pares por transitividad
  (union-find sobre los pares match), reuso de fotos, y contradicciones de
  etiquetado.
- `jackknife_por_persona`: quita a una persona completa y recalcula. Si al
  sacar a alguien el umbral se mueve mucho, el numero no describe tu sistema:
  describe a esa persona.
"""

from __future__ import annotations

import os
import string
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

import numpy as np

_HEX = set(string.hexdigits.lower())


class _UnionFind:
    def __init__(self) -> None:
        self.padre: dict[str, str] = {}

    def add(self, x: str) -> None:
        self.padre.setdefault(x, x)

    def find(self, x: str) -> str:
        self.add(x)
        raiz = x
        while self.padre[raiz] != raiz:
            raiz = self.padre[raiz]
        while self.padre[x] != raiz:  # compresion de caminos
            self.padre[x], x = raiz, self.padre[x]
        return raiz

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Determinista: la raiz es la menor, asi dos corridas dan lo mismo.
            if rb < ra:
                ra, rb = rb, ra
            self.padre[rb] = ra


def _clave_img(fila: dict[str, Any], lado: str) -> str:
    """Identidad de la foto de un lado del par: su sha256 si es creible, si no su ruta.

    Se valida el sha (>= 8 hex) antes de confiar en el: un CSV escrito a mano
    con la columna rellenada de cualquier cosa colapsaria fotos distintas en
    una sola clave, y el conteo de identidades saldria mal SIN avisar.
    """
    sha = (fila.get(f"sha256_{lado}") or "").strip().lower()
    if len(sha) >= 8 and set(sha) <= _HEX:
        return "sha:" + sha
    ruta = str(fila.get(f"img_{lado}") or "").replace("\\", "/")
    return "ruta:" + os.path.normcase(os.path.normpath(ruta)).replace("\\", "/")


def _persona_de_ruta(ruta: str) -> str:
    """El nombre de la persona sale de su carpeta: data/yo/01.jpg -> yo."""
    return PurePosixPath(str(ruta).replace("\\", "/")).parent.name or "?"


def _agrupar(filas_match, filas_nonmatch):
    uf = _UnionFind()
    ruta_de: dict[str, str] = {}
    pares = []  # (clave_a, clave_b, es_match, fila)
    for es_match, filas in ((True, filas_match), (False, filas_nonmatch)):
        for f in filas:
            ka, kb = _clave_img(f, "a"), _clave_img(f, "b")
            ruta_de.setdefault(ka, str(f.get("img_a", "")))
            ruta_de.setdefault(kb, str(f.get("img_b", "")))
            uf.add(ka)
            uf.add(kb)
            if es_match:
                uf.union(ka, kb)
            pares.append((ka, kb, es_match, f))

    miembros: dict[str, list[str]] = defaultdict(list)
    for k in ruta_de:
        miembros[uf.find(k)].append(k)

    # Nombre de cada identidad: la carpeta mas comun entre sus fotos. Si dos
    # identidades caen en la misma carpeta (justo el caso de una contradiccion
    # o de pares match que faltan), se desambigua con un sufijo.
    nombre_de_raiz: dict[str, str] = {}
    usados: Counter = Counter()
    for raiz in sorted(miembros, key=lambda r: sorted(ruta_de[k] for k in miembros[r])):
        carpetas = Counter(_persona_de_ruta(ruta_de[k]) for k in miembros[raiz])
        nombre = sorted(carpetas.items(), key=lambda x: (-x[1], x[0]))[0][0]
        usados[nombre] += 1
        nombre_de_raiz[raiz] = nombre if usados[nombre] == 1 else f"{nombre} ({usados[nombre]})"
    persona_de = {k: nombre_de_raiz[uf.find(k)] for k in ruta_de}
    return uf, ruta_de, pares, miembros, persona_de


def estructura(filas_match, filas_nonmatch) -> dict[str, Any]:
    uf, ruta_de, pares, miembros, persona_de = _agrupar(filas_match, filas_nonmatch)

    reuso: Counter = Counter()
    for ka, kb, _, _ in pares:
        reuso[ka] += 1
        if kb != ka:
            reuso[kb] += 1

    por_persona: dict[str, dict[str, int]] = defaultdict(lambda: {"pares_match": 0, "pares_nonmatch": 0})
    for ka, kb, es_match, _ in pares:
        tocadas = {persona_de[ka], persona_de[kb]}
        for p in tocadas:
            por_persona[p]["pares_match" if es_match else "pares_nonmatch"] += 1

    identidades = []
    for raiz, claves in miembros.items():
        nombre = persona_de[claves[0]]
        identidades.append({"persona": nombre, "fotos": len(claves), **por_persona[nombre]})
    identidades.sort(key=lambda d: d["persona"])

    contradicciones = [
        {"img_a": f.get("img_a"), "img_b": f.get("img_b"), "notes": f.get("notes", "")}
        for ka, kb, es_match, f in pares
        if not es_match and uf.find(ka) == uf.find(kb)
    ]

    mas_reusada = max(reuso.items(), key=lambda x: (x[1], x[0]))[0] if reuso else None
    return {
        "n_pares": len(pares),
        "n_match": sum(1 for p in pares if p[2]),
        "n_nonmatch": sum(1 for p in pares if not p[2]),
        "n_fotos": len(ruta_de),
        "n_identidades": len(miembros),
        "identidades": identidades,
        "reuso_max": reuso[mas_reusada] if mas_reusada else 0,
        "foto_mas_reusada": ruta_de.get(mas_reusada) if mas_reusada else None,
        "reuso_medio": (sum(reuso.values()) / len(reuso)) if reuso else 0.0,
        "contradicciones": contradicciones,
    }


def jackknife_por_persona(filas_match, filas_nonmatch, est: dict[str, Any],
                          objetivo_fmr: float = 0.0) -> list[dict[str, Any]]:
    """Por cada identidad: quitar TODOS sus pares y recalcular el punto de operación."""
    from facid.calibrate import punto_operacion  # ciclo roto a proposito

    _, _, pares, _, persona_de = _agrupar(filas_match, filas_nonmatch)
    salida = []
    for ident in est["identidades"]:
        nombre = ident["persona"]
        quedan = [(es_match, f["score"]) for ka, kb, es_match, f in pares
                  if persona_de[ka] != nombre and persona_de[kb] != nombre]
        m = np.array([s for es, s in quedan if es], dtype=float)
        nm = np.array([s for es, s in quedan if not es], dtype=float)
        p = punto_operacion(m, nm, objetivo_fmr=objetivo_fmr)
        salida.append({
            "persona": nombre,
            "pares_quitados": len(pares) - len(quedan),
            "n_match": int(m.size),
            "n_nonmatch": int(nm.size),
            "threshold": None if p is None else p["threshold"],
            "fmr": None if p is None else p["fmr"],
            "fnmr": None if p is None else p["fnmr"],
        })
    return salida
