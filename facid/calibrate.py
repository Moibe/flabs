"""Análisis de calibración sobre el CSV de scores. NO carga el modelo.

`facid calibrate` trabaja sólo con aritmética sobre el CSV: se puede correr en
cualquier máquina, aunque la extracción haya ocurrido en otra, sin insightface
ni onnxruntime instalados.

Convención, idéntica a decide.py:

    aceptar el par  <=>  score >= threshold
    FMR(t)  = fracción de pares NON-MATCH con score >= t   (falsa aceptación)
    FNMR(t) = fracción de pares MATCH     con score <  t   (falso rechazo)

Toda tasa sale con su intervalo Clopper-Pearson al 95%: "0 falsas aceptaciones
en 7 pares non-match" no es FMR = 0%, el intervalo llega hasta ~41%.
"""

from __future__ import annotations

import csv
import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

ALPHA = 0.05

OBJETIVOS_FMR = (0.10, 0.05, 0.01, 0.0)
OBJETIVOS_FNMR = (0.10, 0.05, 0.0)

# Rango del jackknife arriba del cual el set se declara fragil.
UMBRAL_FRAGILIDAD = 0.05

_VERDADERO = {"true", "1", "yes", "si", "sí", "t", "y"}


# --- intervalos --------------------------------------------------------------

def clopper_pearson(k: int, n: int, alpha: float = ALPHA) -> tuple[float, float]:
    """Intervalo binomial exacto para k exitos en n ensayos.

    Exacto en el sentido de conservador: la cobertura real es >= 1-alpha. Es
    el correcto para N chico, donde la aproximacion normal miente feo (y con
    k=0 directamente colapsa a [0,0], que seria una mentira grave aqui).
    """
    if n <= 0:
        return (0.0, 1.0)
    try:
        from scipy.stats import beta
    except ImportError:
        return _wilson(k, n)
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return (lo, hi)


def _wilson(k: int, n: int) -> tuple[float, float]:
    # Fallback sin scipy: menos exacto pero no colapsa en k=0.
    z = 1.959963984540054
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    medio = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centro - medio), min(1.0, centro + medio))


# --- carga -------------------------------------------------------------------

def _bool(v: Any) -> bool:
    return str(v).strip().lower() in _VERDADERO


def _float(v: Any) -> float | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def cargar_scores(csv_path: str | Path) -> dict[str, Any]:
    """Lee el CSV del harness.

    Sólo entran a las distribuciones las filas con pair_ok=True: un par sin
    score no es un score de 0, incluirlo contaminaria la distribucion con un
    fallo de deteccion. Esos quedan en `descartados`, contados aparte.
    """
    csv_path = Path(csv_path)
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        lector = csv.DictReader(f)
        columnas = list(lector.fieldnames or [])
        crudas = list(lector)

    faltan = {"img_a", "img_b", "same_person", "score"} - set(columnas)
    if faltan:
        raise ValueError(f"{csv_path.name}: faltan columnas {sorted(faltan)}")

    filas_match, filas_nonmatch, descartados = [], [], []
    for i, r in enumerate(crudas):
        fila = dict(r)
        fila["fila"] = i
        fila["same_person"] = _bool(r.get("same_person"))
        fila["score"] = _float(r.get("score"))
        ok = _bool(r["pair_ok"]) if "pair_ok" in columnas else fila["score"] is not None
        fila["pair_ok"] = ok and fila["score"] is not None
        if not fila["pair_ok"]:
            descartados.append(fila)
        elif fila["same_person"]:
            filas_match.append(fila)
        else:
            filas_nonmatch.append(fila)

    return {
        "csv": str(csv_path),
        "columnas": columnas,
        "n_filas": len(crudas),
        "filas_match": filas_match,
        "filas_nonmatch": filas_nonmatch,
        "descartados": descartados,
        "match": np.array([f["score"] for f in filas_match], dtype=np.float64),
        "nonmatch": np.array([f["score"] for f in filas_nonmatch], dtype=np.float64),
    }


def _providers_usados(datos: dict[str, Any]) -> dict[str, int] | None:
    """Cuántos lados de par salieron de cada provider. None si el CSV es viejo.

    Un CSV sin las columnas provider_a/provider_b sigue siendo analizable: el
    reporte simplemente no menciona el tema, en vez de adivinar.
    """
    if "provider_a" not in datos["columnas"] or "provider_b" not in datos["columnas"]:
        return None
    c: Counter = Counter()
    for f in (*datos["filas_match"], *datos["filas_nonmatch"]):
        for lado in ("provider_a", "provider_b"):
            v = (f.get(lado) or "").strip()
            if v:
                c[v] += 1
    return dict(c)


# --- estadistica descriptiva ---------------------------------------------------

def describir(v) -> dict[str, Any]:
    v = np.asarray(v, dtype=np.float64)
    if v.size == 0:
        return {"n": 0}
    return {
        "n": int(v.size),
        "min": float(v.min()),
        "max": float(v.max()),
        "media": float(v.mean()),
        "mediana": float(np.median(v)),
        "std": float(v.std(ddof=1)) if v.size > 1 else 0.0,
        "p25": float(np.percentile(v, 25)),
        "p75": float(np.percentile(v, 75)),
    }


def fmr_fnmr(match, nonmatch, t: float) -> dict[str, Any]:
    match = np.asarray(match, dtype=np.float64)
    nonmatch = np.asarray(nonmatch, dtype=np.float64)
    fa = int((nonmatch >= t).sum())  # mismo operador que decide.decide
    fr = int((match < t).sum())
    nm, m = int(nonmatch.size), int(match.size)
    return {
        "threshold": float(t),
        "fmr": fa / nm if nm else None,
        "fnmr": fr / m if m else None,
        "falsas_aceptaciones": fa,
        "falsos_rechazos": fr,
        "n_nonmatch": nm,
        "n_match": m,
        "fmr_ic": list(clopper_pearson(fa, nm)),
        "fnmr_ic": list(clopper_pearson(fr, m)),
    }


def barrido(match, nonmatch, inicio: float = 0.0, fin: float = 1.0, paso: float = 0.01) -> list[dict]:
    n = int(round((fin - inicio) / paso))
    return [fmr_fnmr(match, nonmatch, round(inicio + i * paso, 10)) for i in range(n + 1)]


def _candidatos(match, nonmatch) -> np.ndarray:
    """Thresholds candidatos: los valores observados, los puntos medios entre
    contiguos, y un poco más allá de cada extremo.

    El barrido de 0.01 es para la tabla que pide el handoff; para elegir el
    punto de operacion se usa esta rejilla, que no se salta ningun cruce.
    """
    todos = np.unique(np.concatenate([np.asarray(match, float), np.asarray(nonmatch, float)]))
    if todos.size == 0:
        return todos
    medios = (todos[:-1] + todos[1:]) / 2
    eps = 1e-6
    extremos = [max(-1.0, todos[0] - eps), min(1.0, todos[-1] + eps)]
    return np.unique(np.concatenate([todos, medios, extremos]))


def eer(match, nonmatch) -> dict[str, Any] | None:
    """Equal Error Rate: el threshold donde FMR y FNMR quedan más cerca."""
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    if match.size == 0 or nonmatch.size == 0:
        return None
    mejor = None
    for t in _candidatos(match, nonmatch):
        r = fmr_fnmr(match, nonmatch, float(t))
        dif = abs(r["fmr"] - r["fnmr"])
        if mejor is None or dif < mejor[0] - 1e-12:
            mejor = (dif, r)
    r = mejor[1]
    return {**r, "eer": (r["fmr"] + r["fnmr"]) / 2}


def zona_traslape(match, nonmatch) -> dict[str, Any]:
    """Dónde se enciman las dos distribuciones, o qué tan ancha es la brecha."""
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    if match.size == 0 or nonmatch.size == 0:
        return {"hay_traslape": None, "zona": None, "ancho": None, "match_en_zona": 0,
                "nonmatch_en_zona": 0, "brecha": None, "threshold_libre_de_error": None}
    lo, hi = float(match.min()), float(nonmatch.max())
    if hi >= lo:
        return {
            "hay_traslape": True,
            "zona": [lo, hi],
            "ancho": hi - lo,
            "match_en_zona": int(((match >= lo) & (match <= hi)).sum()),
            "nonmatch_en_zona": int(((nonmatch >= lo) & (nonmatch <= hi)).sum()),
            "brecha": None,
            "threshold_libre_de_error": None,
        }
    return {
        "hay_traslape": False,
        "zona": None,
        "ancho": None,
        "match_en_zona": 0,
        "nonmatch_en_zona": 0,
        "brecha": [hi, lo],
        "threshold_libre_de_error": (hi + lo) / 2,
    }


def d_prime(match, nonmatch) -> float | None:
    """Separación entre distribuciones en unidades de su dispersión."""
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    if match.size < 2 or nonmatch.size < 2:
        return None
    den = math.sqrt((match.var(ddof=1) + nonmatch.var(ddof=1)) / 2)
    if den == 0:
        return None
    return float(abs(match.mean() - nonmatch.mean()) / den)


def punto_operacion(match, nonmatch, *, objetivo_fmr: float | None = None,
                    objetivo_fnmr: float | None = None) -> dict[str, Any] | None:
    """El threshold que cumple un objetivo de error, sobre la rejilla fina.

    FMR es no-creciente en t y FNMR es no-decreciente, asi que: objetivo de
    FMR -> el t MAS CHICO que lo cumple (el que menos rechaza a cambio);
    objetivo de FNMR -> el t MAS GRANDE.

    `resolucion_insuficiente`: con n pares non-match, la FMR observable mas
    chica distinta de cero es 1/n. Pedir menos que eso no es una medicion, es
    una extrapolacion — y aqui se dice en voz alta.
    """
    if (objetivo_fmr is None) == (objetivo_fnmr is None):
        raise ValueError("Pide exactamente un objetivo: objetivo_fmr u objetivo_fnmr")
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    if match.size == 0 or nonmatch.size == 0:
        return None
    cands = _candidatos(match, nonmatch)
    if objetivo_fmr is not None:
        tipo, objetivo, n = "fmr", float(objetivo_fmr), nonmatch.size
        validos = [t for t in cands if (nonmatch >= t).sum() / nonmatch.size <= objetivo + 1e-12]
        t = min(validos) if validos else None
    else:
        tipo, objetivo, n = "fnmr", float(objetivo_fnmr), match.size
        validos = [t for t in cands if (match < t).sum() / match.size <= objetivo + 1e-12]
        t = max(validos) if validos else None
    if t is None:
        return None
    resolucion = 1.0 / n
    return {
        **fmr_fnmr(match, nonmatch, float(t)),
        "objetivo": tipo,
        "valor_objetivo": objetivo,
        "resolucion": resolucion,
        "resolucion_insuficiente": bool(0 < objetivo < resolucion),
    }


def puntos_de_operacion(match, nonmatch) -> list[dict[str, Any]]:
    """EER + los objetivos literales del reporte, con etiqueta legible."""
    puntos = []
    e = eer(match, nonmatch)
    if e is not None:
        puntos.append({**e, "etiqueta": "EER", "objetivo": "eer", "valor_objetivo": None,
                       "resolucion_insuficiente": False})
    for obj in OBJETIVOS_FMR:
        p = punto_operacion(match, nonmatch, objetivo_fmr=obj)
        if p is not None:
            puntos.append({**p, "etiqueta": f"FMR <= {obj:.0%}"})
    for obj in OBJETIVOS_FNMR:
        p = punto_operacion(match, nonmatch, objetivo_fnmr=obj)
        if p is not None:
            puntos.append({**p, "etiqueta": f"FNMR <= {obj:.0%}"})
    return puntos


# --- graficas ----------------------------------------------------------------

def histograma_ascii(match, nonmatch, bins: int = 24, ancho: int = 46) -> str:
    """Histograma en mariposa: non-match a la izquierda, match a la derecha."""
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    todos = np.concatenate([match, nonmatch])
    if todos.size == 0:
        return "(sin datos)"
    lo, hi = float(todos.min()), float(todos.max())
    if hi - lo < 1e-9:
        lo, hi = lo - 0.05, hi + 0.05
    bordes = np.linspace(lo, hi, bins + 1)
    cm, _ = np.histogram(match, bordes)
    cn, _ = np.histogram(nonmatch, bordes)
    mitad = ancho // 2
    tope = max(int(cm.max()), int(cn.max()), 1)
    escala = lambda c: int(round(c / tope * mitad))  # noqa: E731
    lineas = [f"{'non-match (n)':>{mitad + 6}} | score |  match (M)"]
    for i in range(bins - 1, -1, -1):
        izq = ("n" * escala(cn[i])).rjust(mitad)
        der = "M" * escala(cm[i])
        etq_i = f"{cn[i]:>3}" if cn[i] else "   "
        etq_d = f"{cm[i]:<3}" if cm[i] else ""
        lineas.append(f"{etq_i} {izq} |{bordes[i]:+.3f}| {der} {etq_d}".rstrip())
    return "\n".join(lineas)


def histograma_png(match, nonmatch, destino: str | Path, t_eer: float | None = None) -> Path | None:
    """PNG con las dos distribuciones y la zona de traslape. None sin matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    match = np.asarray(match, float)
    nonmatch = np.asarray(nonmatch, float)
    todos = np.concatenate([match, nonmatch])
    if todos.size == 0:
        return None
    lo, hi = float(todos.min()), float(todos.max())
    if hi - lo < 1e-9:
        lo, hi = lo - 0.05, hi + 0.05
    bordes = np.linspace(lo, hi, 23)
    cm, _ = np.histogram(match, bordes)
    cn, _ = np.histogram(nonmatch, bordes)
    ancho = (bordes[1] - bordes[0]) * 0.42
    centros = (bordes[:-1] + bordes[1:]) / 2

    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=120)
    # Barras AGRUPADAS, no superpuestas: el traslape es el resultado y mezclar
    # colores lo vuelve ilegible justo donde importa.
    ax.bar(centros - ancho / 2, cm, width=ancho, color="#0d9488", label=f"misma persona (n={match.size})")
    ax.bar(centros + ancho / 2, cn, width=ancho, color="#ea580c", label=f"personas distintas (n={nonmatch.size})",
           hatch="//", edgecolor="white", linewidth=0)
    z = zona_traslape(match, nonmatch)
    if z["hay_traslape"]:
        ax.axvspan(z["zona"][0], z["zona"][1], color="#888888", alpha=0.18, label="zona de traslape")
    if t_eer is not None:
        ax.axvline(t_eer, color="#222222", linestyle="--", linewidth=1, label=f"EER t={t_eer:.3f}")
    ax.set_xlabel("score (similitud coseno)")
    ax.set_ylabel("pares")
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino)
    plt.close(fig)
    return destino


# --- el reporte ----------------------------------------------------------------

def _pct(x: float | None) -> str:
    return "  n/a" if x is None else f"{x:6.1%}"


def _ic(ic) -> str:
    return f"[{ic[0]:5.1%}, {ic[1]:5.1%}]"


def _bloque_describir(d: dict[str, Any]) -> list[str]:
    if not d.get("n"):
        return ["   (sin pares)"]
    return [
        f"   n={d['n']}   rango [{d['min']:.4f}, {d['max']:.4f}]",
        f"   media {d['media']:.4f}   mediana {d['mediana']:.4f}   std {d['std']:.4f}",
        f"   p25 {d['p25']:.4f}   p75 {d['p75']:.4f}",
    ]


def _seccion_providers(providers: dict[str, int] | None) -> list[str]:
    if providers is None or not providers:
        return []  # CSV viejo: no se adivina
    if len(providers) == 1:
        (p, n), = providers.items()
        return [f"   Todos los embeddings salieron del mismo provider: {p} ({n} lados de par)."]
    detalle = ", ".join(f"{p}: {n}" for p, n in sorted(providers.items(), key=lambda x: -x[1]))
    return [
        "   AVISO: los embeddings NO salieron todos del mismo provider",
        f"   ({detalle} lados de par).",
        "   En una cara nitida da igual (~1e-6); en una borrosa o chica el detector puede",
        "   recortar distinto y mover el score. Pasa sin mas al extraer en GPU y luego correr",
        "   con --device cpu: lo guardado sale de cache y solo lo nuevo se recalcula.",
        "   Para homogeneizar: run-manifest --force con un solo --device.",
    ]


def _reporte(nombre: str, datos: dict[str, Any], analisis: dict[str, Any], barr: list[dict]) -> str:
    raya = "=" * 72
    L: list[str] = [raya, f"CALIBRACION — {nombre}", raya, ""]
    est = analisis["estructura"]
    m, nm = analisis["match"], analisis["nonmatch"]

    L.append("0) COMPOSICION DEL SET")
    L.append(
        f"   {est['n_pares']} pares ({est['n_match']} match, {est['n_nonmatch']} non-match) "
        f"sobre {est['n_fotos']} fotos de {est['n_identidades']} identidades."
    )
    if analisis["descartados"]:
        errores = Counter()
        for f in datos["descartados"]:
            for lado in ("error_a", "error_b"):
                if f.get(lado):
                    errores[f[lado]] += 1
        L.append(f"   {analisis['descartados']} par(es) descartado(s) por fallo de extraccion {dict(errores)}:")
        L.append("   no entran como score 0, se cuentan aparte.")
    if est["reuso_max"]:
        L.append(
            f"   La foto mas reusada aparece en {est['reuso_max']} pares ({est['foto_mas_reusada']}): "
            "si salio mal, no arrastra un par, arrastra todos los suyos."
        )
    L.append("   Los intervalos de abajo suponen pares independientes. NO lo son (comparten fotos),")
    L.append("   asi que son OPTIMISTAS: el real es mas ancho. Manda N personas, no M pares.")
    if est["contradicciones"]:
        L.append(f"   CONTRADICCIONES DE ETIQUETADO: {len(est['contradicciones'])}")
        for c in est["contradicciones"]:
            L.append(f"     same_person=false entre {c['img_a']} y {c['img_b']}, pero tus pares match")
            L.append("     los conectan como la misma persona. Es un error de captura: corrigelo.")
    L.extend(_seccion_providers(analisis["providers"]))
    L.append("")

    L.append("1) MISMA PERSONA (match)")
    L.extend(_bloque_describir(m))
    L.append("")
    L.append("2) PERSONAS DISTINTAS (non-match)")
    L.extend(_bloque_describir(nm))
    L.append("")

    L.append("3) TRASLAPE")
    z = analisis["traslape"]
    if z["hay_traslape"] is None:
        L.append("   Hacen falta pares de los dos tipos para hablar de traslape.")
    elif z["hay_traslape"]:
        L.append(
            f"   Zona de traslape [{z['zona'][0]:.4f}, {z['zona'][1]:.4f}] (ancho {z['ancho']:.4f}): "
            f"caen {z['match_en_zona']} match y {z['nonmatch_en_zona']} non-match."
        )
        L.append("   Ningun threshold separa este set sin errores: hay que elegir cual error pagar.")
    else:
        L.append(
            f"   Sin traslape: brecha ({z['brecha'][0]:.4f}, {z['brecha'][1]:.4f}); "
            f"threshold libre de error en este set = {z['threshold_libre_de_error']:.4f}."
        )
        L.append("   Ojo: separacion limpia con N chico casi siempre significa que al set le faltan")
        L.append("   casos dificiles, no que el sistema sea perfecto.")
    if analisis["d_prime"] is not None:
        L.append(f"   d' = {analisis['d_prime']:.2f}")
    L.append("")
    L.append(histograma_ascii(datos["match"], datos["nonmatch"]))
    L.append("")

    L.append("4) PUNTOS DE OPERACION   (IC 95% Clopper-Pearson)")
    L.append(f"   {'objetivo':<13} {'threshold':>9}   {'FMR':>6} {'IC95':<16}  {'FNMR':>6} {'IC95':<16}")
    hay_asterisco = False
    for p in analisis["puntos"]:
        marca = " (*)" if p.get("resolucion_insuficiente") else ""
        hay_asterisco |= bool(marca)
        L.append(
            f"   {p['etiqueta'] + marca:<13} {p['threshold']:>9.4f}   {_pct(p['fmr'])} {_ic(p['fmr_ic']):<16}  "
            f"{_pct(p['fnmr'])} {_ic(p['fnmr_ic']):<16}"
        )
    if m.get("n") and nm.get("n"):
        L.append(
            f"   Resolucion del set: con {nm['n']} pares non-match la FMR mas chica medible distinta de 0 "
            f"es 1/{nm['n']} = {1 / nm['n']:.1%}."
        )
    if hay_asterisco:
        L.append("   (*) objetivo mas fino que la resolucion: no es una medicion, es una extrapolacion.")
    L.append("   0 errores observados no es 0% de error: mira el extremo alto del intervalo.")
    L.append("")

    L.append("   FRAGILIDAD — jackknife por persona (threshold de FMR <= 0% sin cada una)")
    frag = analisis["fragilidad"]
    ts = [f["threshold"] for f in frag if f["threshold"] is not None]
    for f in frag:
        t = "   sin dato" if f["threshold"] is None else f"{f['threshold']:.4f}"
        L.append(f"     sin {f['persona']!r:<20} -> {t}   (quita {f['pares_quitados']} pares)")
    if len(ts) >= 2:
        rango = max(ts) - min(ts)
        L.append(f"   rango del threshold: {rango:.4f}")
        if rango > UMBRAL_FRAGILIDAD:
            L.append(
                f"   El set es fragil (rango > {UMBRAL_FRAGILIDAD}): el resultado lo esta decidiendo una "
                "persona en particular, no tu sistema."
            )
        else:
            L.append("   Estable: quitar a cualquier persona mueve poco el threshold.")
    else:
        L.append("   Hacen falta al menos 2 personas con pares restantes para medir fragilidad.")
    L.append("")

    L.append("5) BARRIDO 0.00 -> 1.00   (cada 0.05 aqui; el CSV completo va a disco)")
    L.append(f"   {'t':>5}  {'FMR':>6} {'IC95':<16}  {'FNMR':>6} {'IC95':<16}")
    for r in barr:
        if abs(r["threshold"] * 100 % 5) < 1e-6 or abs(r["threshold"] * 100 % 5 - 5) < 1e-6:
            L.append(
                f"   {r['threshold']:5.2f}  {_pct(r['fmr'])} {_ic(r['fmr_ic']):<16}  {_pct(r['fnmr'])} {_ic(r['fnmr_ic']):<16}"
            )
    L.append("")
    L.append("Para afirmar algo mas fino hacen falta mas PERSONAS, no mas pares: pares sacados de las")
    L.append("mismas fotos angostan los intervalos sin agregar evidencia.")
    return "\n".join(L) + "\n"


def analizar(datos: dict[str, Any]) -> dict[str, Any]:
    """Todo el análisis, sin escribir nada a disco."""
    from facid.dependencia import estructura, jackknife_por_persona  # ciclo roto a proposito

    m, nm = datos["match"], datos["nonmatch"]
    est = estructura(datos["filas_match"], datos["filas_nonmatch"])
    return {
        "match": describir(m),
        "nonmatch": describir(nm),
        "descartados": len(datos["descartados"]),
        "traslape": zona_traslape(m, nm),
        "d_prime": d_prime(m, nm),
        "eer": eer(m, nm),
        "puntos": puntos_de_operacion(m, nm),
        "estructura": est,
        "fragilidad": jackknife_por_persona(datos["filas_match"], datos["filas_nonmatch"], est),
        "providers": _providers_usados(datos),
    }


def calibrar(csv_path: str | Path, out_dir: str | Path, *, paso: float = 0.01, verbose: bool = True) -> dict[str, Any]:
    """El entregable de la CLI: reporte de texto + barrido CSV + histograma PNG."""
    csv_path = Path(csv_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    datos = cargar_scores(csv_path)
    analisis = analizar(datos)
    barr = barrido(datos["match"], datos["nonmatch"], paso=paso)

    texto = _reporte(csv_path.name, datos, analisis, barr)
    reporte = out_dir / "reporte_calibracion.txt"
    reporte.write_text(texto, encoding="utf-8")

    sweep = out_dir / "sweep_fmr_fnmr.csv"
    with open(sweep, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["threshold", "fmr", "fnmr", "falsas_aceptaciones", "falsos_rechazos", "n_nonmatch",
                    "n_match", "fmr_ic_lo", "fmr_ic_hi", "fnmr_ic_lo", "fnmr_ic_hi"])
        for r in barr:
            w.writerow([f"{r['threshold']:.4f}",
                        "" if r["fmr"] is None else f"{r['fmr']:.6f}",
                        "" if r["fnmr"] is None else f"{r['fnmr']:.6f}",
                        r["falsas_aceptaciones"], r["falsos_rechazos"], r["n_nonmatch"], r["n_match"],
                        f"{r['fmr_ic'][0]:.6f}", f"{r['fmr_ic'][1]:.6f}",
                        f"{r['fnmr_ic'][0]:.6f}", f"{r['fnmr_ic'][1]:.6f}"])

    e = analisis["eer"]
    png = histograma_png(datos["match"], datos["nonmatch"], out_dir / "histograma.png",
                         t_eer=e["threshold"] if e else None)
    if verbose:
        print(texto)
        print(f"Escrito: {reporte}\n         {sweep}" + (f"\n         {png}" if png else
                                                         "\n         (sin histograma.png: falta matplotlib)"))
    return {**analisis, "barrido": barr, "archivos": {
        "reporte": str(reporte), "sweep": str(sweep), "histograma": str(png) if png else None}}
