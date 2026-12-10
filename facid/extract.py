"""Etapa 1: imagen -> detección (SCRFD) -> alineación -> embedding 512-d (ArcFace).

`extract_embedding` nunca lanza por condiciones de los datos: devuelve un dict
con `error` (un ErrorCode) y deja que el harness lo registre y siga. Sólo truena
ante errores de programación (p. ej. una face_policy que no existe).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from facid.compare import l2_normalize
from facid.config import DEFAULT_FACE_POLICY
from facid.errors import DESCRIPCIONES, ErrorCode, FacePolicy
from facid.util import sha256_file

# Un detector de rostros necesita CONTEXTO alrededor de la cara: esta entrenado
# para encontrarla dentro de una escena, no para confirmar un recorte que ya
# viene pegado a la cara. Medido sobre este mismo pipeline, con el MISMO rostro
# y el mismo tamaño final, un recorte con 0-25% de margen da NO_FACE y con 50%
# se detecta sin problema.
#
# Eso hace fallar cualquier corpus de recortes ya hechos por otra herramienta
# (que detecto bien, pero sobre el cuadro completo). Rellenar el borde devuelve
# el contexto que el recorte quito. Sobre el corpus real, 9 de cada 10 caras
# solo existen gracias a este reintento.
MARGENES_REINTENTO = (0.5, 1.0)

# Arriba de esto la imagen ya trae contexto de sobra: si ahi no hay rostro,
# rellenar no lo va a inventar y solo cuesta dos detecciones mas por imagen.
LADO_MAX_PARA_REINTENTO = 400


def _resultado_vacio(path: Path | None) -> dict[str, Any]:
    return {
        "embedding": None,
        "bbox": None,
        "det_score": None,
        "n_faces_detected": 0,
        "error": None,
        "error_message": None,
        "face_selection": None,
        "all_det_scores": None,
        "image_sha256": None,
        "source_path": str(path) if path is not None else None,
        "margen_agregado": 0.0,
    }


def _fallar(res: dict[str, Any], codigo: str, detalle: str | None = None) -> dict[str, Any]:
    res["error"] = codigo
    res["error_message"] = detalle or DESCRIPCIONES.get(codigo, codigo)
    return res


def _leer_imagen(path: Path) -> tuple[np.ndarray | None, bool]:
    """(imagen BGR o None, si se respeto la orientacion EXIF).

    cv2.imread respeta la orientacion EXIF; cv2.imdecode NO. Importa: una foto
    de celular en vertical mal rotada suele terminar en NO_FACE, y el fallback
    lo dejaria pasar sin avisar. Por eso se reporta cual de los dos se uso.

    El fallback existe por Windows: cv2.imread no abre rutas con caracteres
    no-ASCII (devuelve None y solo deja un WARN en stderr). En ese caso se va
    directo al fallback: el resultado es el mismo, sin una linea de ruido por
    foto en una indexacion de miles.
    """
    ruta = str(path)
    if not (sys.platform == "win32" and not ruta.isascii()):
        img = cv2.imread(ruta, cv2.IMREAD_COLOR)
        if img is not None:
            return img, True
    try:
        buf = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None, False
    if buf.size == 0:
        return None, False
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    return img, False


def _detectar_con_margen(img: np.ndarray, runtime, margen: float):
    """Detecta sobre la imagen con un borde agregado de `margen` por lado.

    BORDER_REPLICATE y no relleno negro: una franja negra dura mete bordes
    artificiales fuertes justo donde el detector busca contornos. Replicar el
    pixel del borde es mas neutro.

    El bbox vuelve al sistema de la imagen ORIGINAL: el bbox que se persiste
    debe seguir siendo valido sobre el archivo real, no sobre un lienzo
    temporal que no existe en disco.
    """
    h, w = img.shape[:2]
    mx, my = int(w * margen), int(h * margen)
    grande = cv2.copyMakeBorder(img, my, my, mx, mx, cv2.BORDER_REPLICATE)
    faces = runtime.app.get(grande)
    for f in faces:
        f.bbox = np.asarray(f.bbox, dtype=np.float32) - np.array([mx, my, mx, my], np.float32)
    return faces


def _area(face) -> float:
    x1, y1, x2, y2 = (float(v) for v in np.asarray(face.bbox).ravel()[:4])
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def _bbox_xywh(face) -> list[float]:
    # El encargo pide [x, y, w, h]; insightface entrega [x1, y1, x2, y2].
    x1, y1, x2, y2 = (float(v) for v in np.asarray(face.bbox).ravel()[:4])
    return [round(x1, 2), round(y1, 2), round(x2 - x1, 2), round(y2 - y1, 2)]


def extract_embedding(
    image_path: str | Path,
    runtime,
    *,
    face_policy: str = DEFAULT_FACE_POLICY,
    reintentar_con_margen: bool = True,
) -> dict[str, Any]:
    """Extrae el embedding de UNA imagen.

    `runtime` es parametro para no re-cargar 300 MB de ONNX por imagen, y para
    que la huella del entorno sea la misma en toda la corrida.
    """
    if face_policy not in FacePolicy.TODAS:
        # Error de programacion, no de datos: truena.
        raise ValueError(f"face_policy invalida: {face_policy!r} (opciones: {FacePolicy.TODAS})")

    path = Path(image_path)
    res = _resultado_vacio(path)

    if not path.is_file():
        return _fallar(res, ErrorCode.FILE_NOT_FOUND, f"No existe: {path}")

    res["image_sha256"] = sha256_file(path)

    img, exif = _leer_imagen(path)
    if img is None or img.size == 0:
        return _fallar(res, ErrorCode.UNREADABLE_IMAGE)
    res["exif_orientation_applied"] = exif

    faces = list(runtime.app.get(img))
    if not faces and reintentar_con_margen and max(img.shape[:2]) <= LADO_MAX_PARA_REINTENTO:
        for margen in MARGENES_REINTENTO:
            faces = list(_detectar_con_margen(img, runtime, margen))
            if faces:
                res["margen_agregado"] = float(margen)
                break

    n = len(faces)
    res["n_faces_detected"] = n
    if n == 0:
        return _fallar(res, ErrorCode.NO_FACE)

    res["all_det_scores"] = [round(float(f.det_score), 6) for f in faces]

    if n == 1:
        cara = faces[0]
        res["face_selection"] = "unico"
    elif face_policy == FacePolicy.STRICT:
        return _fallar(
            res,
            ErrorCode.MULTIPLE_FACES,
            f"{n} rostros detectados (det_score: {res['all_det_scores']}). "
            "La politica 'strict' no adivina cual es el bueno.",
        )
    else:
        cara = max(faces, key=_area)
        res["face_selection"] = f"mayor_area_de_{n}"

    res["bbox"] = _bbox_xywh(cara)
    res["det_score"] = float(cara.det_score)

    emb = getattr(cara, "normed_embedding", None)
    if emb is None:
        emb = getattr(cara, "embedding", None)
    if emb is None:
        return _fallar(res, ErrorCode.INVALID_EMBEDDING, "El modelo no devolvio embedding.")
    emb = np.asarray(emb, dtype=np.float32).ravel()
    if emb.size == 0 or not np.all(np.isfinite(emb)):
        return _fallar(res, ErrorCode.INVALID_EMBEDDING)
    try:
        res["embedding"] = l2_normalize(emb)
    except ValueError as e:
        return _fallar(res, ErrorCode.INVALID_EMBEDDING, str(e))
    return res
