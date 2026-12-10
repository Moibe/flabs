"""Etapa 2: par de embeddings -> score crudo (similitud coseno).

Este módulo NO sabe qué es un threshold y no debe aprenderlo. Devuelve un
número en [-1, 1] y nada más; la decisión sí/no vive en decide.py. Esa
separación es lo que permite recalibrar sin reprocesar imágenes.
"""

from __future__ import annotations

import numpy as np

EMBEDDING_DIM = 512


def l2_normalize(v: np.ndarray) -> np.ndarray:
    """Vector unitario. ValueError si la norma es 0 o no es finita."""
    v = np.asarray(v, dtype=np.float32).ravel()
    norma = float(np.linalg.norm(v))
    if not np.isfinite(norma) or norma == 0.0:
        raise ValueError(f"No se puede normalizar un vector con norma {norma}")
    return v / norma


def compare(a: np.ndarray, b: np.ndarray) -> float:
    """Similitud coseno entre dos embeddings, en [-1, 1].

    Renormaliza SIEMPRE, aunque los persistidos ya vengan unitarios: si
    alguien pasa un vector crudo el resultado debe seguir siendo coseno y no
    un producto punto con escala arbitraria. El clamp amarra el redondeo de
    float32 dentro del rango teórico.
    """
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        raise ValueError(f"Embeddings de forma distinta: {a.shape} vs {b.shape}")
    if a.size == 0:
        raise ValueError("Embedding vacío")
    score = float(np.dot(l2_normalize(a), l2_normalize(b)))
    return max(-1.0, min(1.0, score))
