"""Etapa 3: score + umbral -> decisión. La ÚNICA capa que conoce un umbral.

Ninguna función de comparación debe hornear un umbral adentro — el umbral es el
resultado del experimento, no una constante. Por eso aquí se recibe como
parámetro, siempre.

Contrato compartido con calibrate.fmr_fnmr (cambiarlo en un lugar y no en el
otro rompe la correspondencia entre las tasas reportadas y el comportamiento
real del sistema):

    aceptar el par  <=>  score >= threshold
"""

from __future__ import annotations


def decide(score: float, threshold: float) -> bool:
    if not (-1.0 <= threshold <= 1.0):
        raise ValueError(f"Threshold fuera de rango [-1,1]: {threshold}")
    return float(score) >= float(threshold)
