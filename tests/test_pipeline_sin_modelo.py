"""Auto-prueba del pipeline SIN insightface ni GPU.

Existe porque el codigo se escribe en una maquina sin NVIDIA y se ejecuta en
otra: sin esto, el primer bug tonto se descubriria hasta estar frente a la GPU.

Sustituye el modelo por un doble (FakeApp) que decide que rostros "ve" segun un
id codificado en el pixel (0,0) de la imagen, y ejercita el pipeline completo:
contrato de extraccion, casos borde, reintento con margen, persistencia,
harness, calibracion, dependencia, busqueda 1:N e historial.

Correr:  python tests/test_pipeline_sin_modelo.py
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Las env vars ANTES de importar cualquier cosa de facid: config.py las lee a
# nivel de modulo. Si el import ocurre antes, las pruebas escribirian en el
# out/ REAL del usuario.
TMP = Path(tempfile.mkdtemp(prefix="facid_test_"))
DATA = TMP / "data"
OUT = TMP / "out"
CORPUS = TMP / "corpus"
for d in (DATA, OUT, CORPUS):
    d.mkdir(parents=True)
os.environ["FACID_DATA"] = str(DATA)
os.environ["FACID_OUT"] = str(OUT)
os.environ["FACID_CORPUS"] = str(CORPUS)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from facid import config  # noqa: E402
from facid.busqueda import buscar, descubrir_corpus, indexar_corpus  # noqa: E402
from facid.calibrate import (  # noqa: E402
    barrido, calibrar, cargar_scores, clopper_pearson, d_prime, describir, eer, fmr_fnmr,
    histograma_ascii, punto_operacion, zona_traslape,
)
from facid.compare import compare, l2_normalize  # noqa: E402
from facid.decide import decide  # noqa: E402
from facid.dependencia import _clave_img, estructura, jackknife_por_persona  # noqa: E402
from facid.errors import ErrorCode, FacePolicy  # noqa: E402
from facid.extract import extract_embedding  # noqa: E402
from facid.harness import COLUMNAS_CSV, cargar_manifiesto, init_manifest, run_manifest  # noqa: E402
from facid.historial import CorpusDuplicado, HistorialStore  # noqa: E402
from facid.store import EmbeddingStore, asegurar_columna  # noqa: E402

FALLOS: list[str] = []
OKS = [0]


def check(cond: bool, msg: str) -> None:
    if cond:
        OKS[0] += 1
        print(f"  ok   {msg}")
    else:
        print(f"  FALLA {msg}")
        FALLOS.append(msg)


def cerca(a, b, tol: float = 1e-9) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


# --- dobles de prueba ----------------------------------------------------------

class FakeFace:
    def __init__(self, bbox, det_score: float, embedding):
        self.bbox = np.array(bbox, dtype=np.float32)  # [x1, y1, x2, y2], como insightface
        self.det_score = det_score
        self.embedding = None if embedding is None else np.asarray(embedding, dtype=np.float32)

    @property
    def normed_embedding(self):
        if self.embedding is None:
            return None
        return self.embedding / np.linalg.norm(self.embedding)


class FakeApp:
    """Devuelve rostros segun un id codificado en el pixel (0,0) de la imagen."""

    def __init__(self) -> None:
        self.por_id: dict[int, list[FakeFace]] = {}
        self.llamadas: list[tuple[int, tuple]] = []

    def get(self, img):
        id_img = int(img[0, 0, 0])
        self.llamadas.append((id_img, img.shape))
        # Copia: extract corrige el bbox in-place en el camino con margen.
        return copy.deepcopy(self.por_id.get(id_img, []))


def fake_runtime(app, *, rec_sha: str = "a" * 64, det_sha: str = "b" * 64,
                 provider: str = "CUDAExecutionProvider", det_size=(640, 640)):
    # Shas "a"/"b": el doble del API usa "c"/"e", para no colisionar en la llave
    # de cache si alguien corre ambos sobre la misma base.
    return SimpleNamespace(
        app=app, model_pack="buffalo_l", det_size=det_size,
        rec_model_file="w600k_r50.onnx", rec_model_sha256=rec_sha,
        det_model_file="det_10g.onnx", det_model_sha256=det_sha,
        provider_activo=provider, insightface_version="fake", onnxruntime_version="fake",
    )


APP = FakeApp()
RT = fake_runtime(APP)


def escribir_img(path: Path, id_img: int, lado: int = 96) -> Path:
    """Lienzo liso con el id en el canal B del pixel (0,0).

    OJO con los ids: escribir_img produce bytes IDENTICOS para el mismo id, y
    el sha256 es la llave de cache compartida por todo el archivo de pruebas.
    Reusar un id de otro test hace que este lea embeddings ajenos y lo rompa a
    distancia. Ids reservados: 1,2,3 -> [2]/[2b] · 5,6,7 -> [3] ·
    10-12, 20-21, 30-31, 40 -> [5] · 201-203 y 211-216 -> [7d].

    .png y no .jpg: el id va en un pixel, y JPEG es con perdida — el id no
    sobrevive la compresion y el fixture quedaria vacio.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((lado, lado, 3), 40, dtype=np.uint8)
    img[0, 0, 0] = id_img
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def emb_persona(semilla: int, ruido: float = 0.0, rng=None) -> np.ndarray:
    """Embedding sintetico: base por persona + ruido por foto, normalizado.

    El ruido se escala por 1/sqrt(512) para que `ruido` sea la norma del ruido
    RELATIVA a la del vector base (que es unitario). Sin esta correccion, un
    ruido de 0.5 por componente tiene norma ~11 y sepulta la identidad: los
    scores de match saldrian ~0 y el set no modelaria nada.
    """
    base = np.random.default_rng(semilla).standard_normal(512)
    base /= np.linalg.norm(base)
    if ruido:
        rng = rng or np.random.default_rng(semilla + 1000)
        base = base + rng.standard_normal(512) * ruido / np.sqrt(512)
    return (base / np.linalg.norm(base)).astype(np.float32)


def cara(emb, bbox=(10, 20, 60, 90), det: float = 0.9) -> FakeFace:
    return FakeFace(bbox, det, emb)


# --- [1] compare / decide ------------------------------------------------------

def test_compare() -> None:
    print("\n[1] compare + decide")
    v = emb_persona(1)
    check(cerca(compare(v, v), 1.0, 1e-6), "compare(v, v) = 1.0")
    check(cerca(compare(v, -v), -1.0, 1e-6), "compare(v, -v) = -1.0")
    check(cerca(compare(v * 7.5, v), 1.0, 1e-6), "renormaliza: compare(7.5*v, v) = 1.0 (coseno, no producto punto)")
    w = emb_persona(2)
    s = compare(v, w)
    check(-1.0 <= s <= 1.0 and abs(s) < 0.3, f"dos personas aleatorias dan un score chico ({s:.3f})")
    try:
        compare(v, v[:128])
        check(False, "dims distintas -> ValueError")
    except ValueError:
        check(True, "dims distintas -> ValueError")
    try:
        l2_normalize(np.zeros(512))
        check(False, "norma 0 -> ValueError")
    except ValueError:
        check(True, "norma 0 -> ValueError")
    check(decide(0.5, 0.5) is True, "decide(0.5, 0.5) is True — el operador es >=")
    check(decide(0.4999, 0.5) is False, "decide(0.4999, 0.5) is False")
    try:
        decide(0.5, 1.5)
        check(False, "threshold fuera de [-1,1] -> ValueError")
    except ValueError:
        check(True, "threshold fuera de [-1,1] -> ValueError")


# --- [2] extract ------------------------------------------------------------------

def test_extract() -> None:
    print("\n[2] extract_embedding: contrato y casos borde")
    d = TMP / "extract"
    e1 = emb_persona(1)
    APP.por_id[1] = [cara(e1 * 3.0, bbox=(10, 20, 60, 90), det=0.91)]
    APP.por_id[2] = []
    APP.por_id[3] = [cara(emb_persona(3), bbox=(0, 0, 20, 20), det=0.99),   # chica, det alto
                     cara(emb_persona(4), bbox=(30, 30, 90, 95), det=0.70)]  # grande, det bajo

    r = extract_embedding(escribir_img(d / "uno.png", 1), RT)
    claves = {"embedding", "bbox", "det_score", "n_faces_detected", "error", "error_message",
              "face_selection", "all_det_scores", "image_sha256", "source_path", "margen_agregado",
              "exif_orientation_applied"}
    check(claves <= set(r), "el dict trae todas las claves del contrato")
    check(r["error"] is None and r["n_faces_detected"] == 1, "un rostro -> sin error, n=1")
    check(r["embedding"].shape == (512,) and cerca(np.linalg.norm(r["embedding"]), 1.0, 1e-5),
          "embedding 512-d unitario (aunque el modelo lo diera escalado)")
    check(r["bbox"] == [10.0, 20.0, 50.0, 70.0], f"bbox de [x1,y1,x2,y2] a [x,y,w,h]: {r['bbox']}")
    check(r["face_selection"] == "unico" and cerca(r["det_score"], 0.91, 1e-6), "face_selection 'unico', det_score")
    check(len(r["image_sha256"]) == 64 and r["margen_agregado"] == 0.0, "sha256 y margen_agregado=0.0")
    check(r["exif_orientation_applied"] is True, "ruta ASCII -> cv2.imread, respeta EXIF")

    r = extract_embedding(d / "no_existe.png", RT)
    check(r["error"] == ErrorCode.FILE_NOT_FOUND and r["image_sha256"] is None, "FILE_NOT_FOUND, sin sha256")

    corrupta = d / "corrupta.png"
    corrupta.write_bytes(b"esto no es un png")
    r = extract_embedding(corrupta, RT)
    check(r["error"] == ErrorCode.UNREADABLE_IMAGE and r["image_sha256"], "UNREADABLE_IMAGE, con sha256")
    check("exif_orientation_applied" not in r, "sin imagen leida no hay exif_orientation_applied")

    r = extract_embedding(escribir_img(d / "vacia.png", 2), RT)
    check(r["error"] == ErrorCode.NO_FACE and r["embedding"] is None, "NO_FACE")

    r = extract_embedding(escribir_img(d / "dos.png", 3), RT)
    check(r["error"] == ErrorCode.MULTIPLE_FACES and r["n_faces_detected"] == 2, "strict + 2 rostros -> MULTIPLE_FACES")
    check(r["all_det_scores"] == [0.99, 0.7], "MULTIPLE_FACES conserva todos los det_score")
    check(r["embedding"] is None, "...y no devuelve embedding: no adivina")

    r = extract_embedding(d / "dos.png", RT, face_policy=FacePolicy.LARGEST)
    check(r["error"] is None and r["face_selection"] == "mayor_area_de_2",
          "largest DEJA REGISTRADA la ambiguedad: face_selection = 'mayor_area_de_2'")
    check(cerca(r["det_score"], 0.70, 1e-6), "largest elige por AREA, no por det_score")

    try:
        extract_embedding(d / "uno.png", RT, face_policy="la_mas_bonita")
        check(False, "face_policy invalida -> ValueError (error de programacion, truena)")
    except ValueError:
        check(True, "face_policy invalida -> ValueError (error de programacion, truena)")

    # Nombre con espacios y acentos: asi salen los archivos reales del usuario.
    # NO se usa cv2.imwrite aqui: en Windows devuelve True pero NO crea el
    # archivo si la ruta tiene no-ASCII. Falla en silencio, y el fixture
    # quedaria incompleto sin que nada avise. imencode + write_bytes no tiene
    # ese problema.
    rara = escribir_img(d / "Captura de pantalla 2026 áé.png", 1)
    r = extract_embedding(rara, RT)
    check(r["error"] is None, "ruta con espacios y acentos se lee")
    if sys.platform == "win32":
        check(r["exif_orientation_applied"] is False,
              "en Windows esa ruta cae al fallback imdecode y lo REPORTA (no respeta EXIF)")


def test_reintento_con_margen() -> None:
    print("\n[2b] reintento con margen")
    d = TMP / "margen"

    class SoloConContexto:
        """Solo 've' la cara si la imagen trae mas contexto que el recorte original."""

        def __init__(self, lado_minimo: int) -> None:
            self.lado_minimo = lado_minimo
            self.llamadas: list[tuple] = []

        def get(self, img):
            self.llamadas.append(img.shape)
            if img.shape[0] > self.lado_minimo:
                return [cara(emb_persona(1), bbox=(10, 12, 80, 90), det=0.8)]
            return []

    img = escribir_img(d / "recorte.png", 1)
    app = SoloConContexto(96)
    r = extract_embedding(img, fake_runtime(app))
    check(r["error"] is None and r["margen_agregado"] == 0.5, "NO_FACE en el recorte -> se detecta con 50% de margen")
    check(app.llamadas[0] == (96, 96, 3), "el primer intento es sobre la imagen ORIGINAL")
    check(app.llamadas[1] == (192, 192, 3), "el segundo, con 48 px de borde replicado por lado")
    check(r["bbox"][:2] == [10 - 48, 12 - 48] and r["bbox"][2] == 70,
          f"el bbox vuelve a coordenadas de la imagen original: {r['bbox']}")

    app = SoloConContexto(200)
    r = extract_embedding(img, fake_runtime(app))
    check(r["margen_agregado"] == 1.0 and len(app.llamadas) == 3, "si 50% no alcanza, se prueba 100%")

    app = SoloConContexto(96)
    r = extract_embedding(img, fake_runtime(app), reintentar_con_margen=False)
    check(r["error"] == ErrorCode.NO_FACE and len(app.llamadas) == 1, "reintentar_con_margen=False lo apaga")

    grande = escribir_img(d / "grande.png", 1, lado=500)
    app = SoloConContexto(10_000)
    r = extract_embedding(grande, fake_runtime(app))
    check(r["error"] == ErrorCode.NO_FACE and len(app.llamadas) == 1,
          "una imagen de 500x500 NO se reintenta: arriba del limite el margen no aporta")


# --- [3] store ----------------------------------------------------------------------

def test_store() -> None:
    print("\n[3] EmbeddingStore: llave de cache, politica, fallos, migracion, stat cache, WAL")
    d = TMP / "store"
    APP.por_id[5] = [cara(emb_persona(5))]
    APP.por_id[6] = [cara(emb_persona(6), bbox=(0, 0, 10, 10), det=0.95),
                     cara(emb_persona(66), bbox=(20, 20, 80, 80), det=0.85)]
    APP.por_id[7] = []
    f5 = escribir_img(d / "cinco.png", 5)
    f6 = escribir_img(d / "seis.png", 6)
    f7 = escribir_img(d / "siete.png", 7)

    with EmbeddingStore() as st:
        r1 = st.obtener(f5, RT)
        r2 = st.obtener(f5, RT)
        check(r1["origen"] == "nueva" and r2["origen"] == "cache", "segunda vez sale de cache")
        check(np.allclose(r1["embedding"], r2["embedding"]) and r1["bbox"] == r2["bbox"],
              "round-trip del embedding (.npy) y del bbox")
        check(r2["provider"] == "CUDAExecutionProvider", "la cache recuerda el provider que calculo el embedding")
        r3 = st.obtener(f5, fake_runtime(APP, rec_sha="d" * 64))
        check(r3["origen"] == "nueva", "cambiar el sha del modelo de reconocimiento invalida la cache")
        r4 = st.obtener(f5, fake_runtime(APP, det_size=(320, 320)))
        check(r4["origen"] == "nueva", "cambiar det_size invalida la cache")
        r5 = st.obtener(f5, fake_runtime(APP, provider="CPUExecutionProvider"))
        check(r5["origen"] == "cache" and r5["provider"] == "CUDAExecutionProvider",
              "cambiar de provider NO invalida la cache (y se sabe de cual salio)")

        a = st.obtener(f6, RT, face_policy=FacePolicy.STRICT)
        check(a["error"] == ErrorCode.MULTIPLE_FACES and a["origen"] == "nueva", "strict: MULTIPLE_FACES")
        b = st.obtener(f6, RT, face_policy=FacePolicy.LARGEST)
        check(b["error"] is None and b["origen"] == "nueva",
              "el fallo MULTIPLE_FACES de strict NO se reusa bajo largest")
        c = st.obtener(f6, RT, face_policy=FacePolicy.STRICT)
        check(c["error"] == ErrorCode.MULTIPLE_FACES and c["origen"] == "cache_fallo",
              "lo elegido con largest no se reusa bajo strict (debe volver a fallar), desde la cache de fallos")
        e = st.obtener(f6, RT, face_policy=FacePolicy.LARGEST)
        check(e["origen"] == "cache" and e["face_selection"] == "mayor_area_de_2", "bajo largest si sale de cache")

        antes = len(APP.llamadas)
        n1 = st.obtener(f7, RT, face_policy=FacePolicy.STRICT)
        en_medio = len(APP.llamadas)
        n2 = st.obtener(f7, RT, face_policy=FacePolicy.LARGEST)
        check(n1["error"] == ErrorCode.NO_FACE and en_medio - antes == 3, "NO_FACE (1 intento + 2 con margen)")
        check(n2["origen"] == "cache_fallo" and len(APP.llamadas) == en_medio,
              "cache de fallos: NO_FACE vale bajo otra politica y el detector no se vuelve a correr")
        f = st.obtener(f7, RT, force=True)
        check(f["origen"] == "nueva", "--force ignora la cache")
        res = st.resumen()
        check(res["embeddings"] >= 4 and res["fallos"] >= 2 and "NO_FACE" in res["fallos_por_error"],
              f"resumen(): {res['embeddings']} embeddings, {res['fallos']} fallos")

    # stat cache: (tamaño, mtime) iguales -> no se relee el archivo
    with EmbeddingStore() as st:
        ruta = escribir_img(d / "stat.png", 5)
        s1 = st.sha_de(ruta)
        fila = st.conn.execute("SELECT * FROM stat_cache WHERE source_path = ?", (str(ruta),)).fetchone()
        check(fila is not None and fila["sha256"] == s1, "sha_de() llena stat_cache")
        st.conn.execute("UPDATE stat_cache SET sha256 = 'marcado' WHERE source_path = ?", (str(ruta),))
        check(st.sha_de(ruta) == "marcado", "con (tamaño, mtime) iguales responde de stat_cache sin rehashear")
        time.sleep(0.01)  # para que mtime_ns cambie
        escribir_img(ruta, 6)
        check(st.sha_de(ruta) == hashlib.sha256(ruta.read_bytes()).hexdigest(),
              "si el archivo cambia, se rehashea")

    # migracion: una base vieja sin las columnas nuevas
    vieja = TMP / "vieja.sqlite"
    con = sqlite3.connect(vieja)
    con.executescript("""
        CREATE TABLE embeddings (id INTEGER PRIMARY KEY AUTOINCREMENT, image_sha256 TEXT NOT NULL,
            source_path TEXT NOT NULL, npy_path TEXT NOT NULL, embedding_dim INTEGER NOT NULL,
            det_score REAL NOT NULL, bbox_x REAL, bbox_y REAL, bbox_w REAL, bbox_h REAL,
            n_faces_detected INTEGER NOT NULL, face_policy TEXT NOT NULL, face_selection TEXT NOT NULL,
            all_det_scores TEXT, exif_applied INTEGER, model_pack TEXT NOT NULL, rec_model_file TEXT,
            rec_model_sha256 TEXT NOT NULL, det_model_file TEXT, det_model_sha256 TEXT,
            det_size TEXT NOT NULL, provider TEXT NOT NULL, insightface_version TEXT,
            onnxruntime_version TEXT, facid_version TEXT, created_at TEXT NOT NULL,
            UNIQUE (image_sha256, model_pack, rec_model_sha256, det_size));
        CREATE TABLE fallos (id INTEGER PRIMARY KEY AUTOINCREMENT, image_sha256 TEXT, source_path TEXT NOT NULL,
            error TEXT NOT NULL, error_message TEXT, n_faces_detected INTEGER, all_det_scores TEXT,
            face_policy TEXT, model_pack TEXT, det_size TEXT, created_at TEXT NOT NULL);
        INSERT INTO embeddings (image_sha256, source_path, npy_path, embedding_dim, det_score, n_faces_detected,
            face_policy, face_selection, model_pack, rec_model_sha256, det_size, provider, created_at)
            VALUES ('x', 'p', 'n', 512, 0.9, 1, 'strict', 'unico', 'buffalo_l', 'r', '640x640', 'CPU', 'hoy');
    """)
    con.commit()
    con.close()
    EmbeddingStore(vieja, TMP / "emb_vieja").close()
    st = EmbeddingStore(vieja, TMP / "emb_vieja")  # segunda vez: idempotente
    cols_e = {r[1] for r in st.conn.execute("PRAGMA table_info(embeddings)")}
    cols_f = {r[1] for r in st.conn.execute("PRAGMA table_info(fallos)")}
    check("margen_agregado" in cols_e and "rec_model_sha256" in cols_f, "migracion agrega las columnas que faltan")
    check(asegurar_columna(st.conn, "embeddings", "margen_agregado", "REAL") is False, "migracion idempotente")
    margen_viejo = st.conn.execute("SELECT margen_agregado FROM embeddings WHERE image_sha256 = 'x'").fetchone()[0]
    check(margen_viejo is None, "las filas viejas quedan en NULL (honesto: no sabemos si hizo falta margen)")
    st.close()

    # WAL: un escritor con la transaccion ABIERTA no bloquea a un lector
    escritor = sqlite3.connect(config.INDEX_DB, timeout=3.0)
    modo = escritor.execute("PRAGMA journal_mode").fetchone()[0]
    check(modo.lower() == "wal", f"journal_mode = {modo}")
    escritor.execute("BEGIN IMMEDIATE")
    escritor.execute("INSERT INTO stat_cache VALUES ('a-medias', 1, 1, 'x')")
    lector = sqlite3.connect(config.INDEX_DB, timeout=3.0)
    t0 = time.monotonic()
    try:
        n = lector.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
        dt = time.monotonic() - t0
        check(n >= 1 and dt < 1.0, f"un lector entra RAPIDO con una escritura a medias ({dt * 1000:.0f} ms)")
    except sqlite3.OperationalError as e:
        check(False, f"el lector quedo bloqueado: {e}")
    finally:
        escritor.rollback()
        escritor.close()
        lector.close()


# --- [4] calibracion -------------------------------------------------------------------

def test_calibracion_exacta() -> None:
    print("\n[4] calibracion: numeros verificados a mano")
    m = np.array([0.9, 0.8, 0.7, 0.4])
    nm = np.array([0.1, 0.2, 0.5, 0.3])

    r = fmr_fnmr(m, nm, 0.45)
    check(r["fmr"] == 0.25 and r["fnmr"] == 0.25, "t=0.45: FMR 1/4 (el 0.5), FNMR 1/4 (el 0.4)")
    r = fmr_fnmr(m, nm, 0.5)
    check(r["fmr"] == 0.25, "t=0.5: el non-match de 0.5 se ACEPTA (score >= t)")
    r = fmr_fnmr(m, nm, 0.51)
    check(r["fmr"] == 0.0 and r["fnmr"] == 0.25, "t=0.51: FMR 0, FNMR 1/4")

    lo, hi = clopper_pearson(0, 7)
    check(lo == 0.0 and hi > 0.30, f"0 errores en 7 pares NO es FMR 0: IC95 = [0, {hi:.3f}]")
    check(cerca(hi, 1 - 0.025 ** (1 / 7), 1e-6), "Clopper-Pearson exacto en k=0: 1 - (alpha/2)^(1/n)")
    check(clopper_pearson(7, 7)[1] == 1.0 and clopper_pearson(0, 0) == (0.0, 1.0), "casos limite k=n y n=0")

    z = zona_traslape(m, nm)
    check(z["hay_traslape"] and z["zona"] == [0.4, 0.5], f"zona de traslape [0.4, 0.5]: {z['zona']}")
    check(z["match_en_zona"] == 1 and z["nonmatch_en_zona"] == 1, "1 match y 1 non-match dentro de la zona")

    e = eer(m, nm)
    check(cerca(e["eer"], 0.25) and cerca(e["threshold"], 0.45), f"EER = 25% en t=0.45 ({e['threshold']})")

    p = punto_operacion(m, nm, objetivo_fmr=0.0)
    check(cerca(p["threshold"], 0.6) and p["fmr"] == 0 and p["fnmr"] == 0.25,
          "FMR<=0%: el t MAS CHICO que lo cumple = punto medio 0.5..0.7 = 0.6")
    check(p["resolucion"] == 0.25 and p["resolucion_insuficiente"] is False, "resolucion 1/n = 0.25")
    p = punto_operacion(m, nm, objetivo_fmr=0.01)
    check(p["resolucion_insuficiente"] is True, "pedir FMR<=1% con 4 non-match es extrapolar: se marca")
    p = punto_operacion(m, nm, objetivo_fnmr=0.0)
    check(cerca(p["threshold"], 0.4) and p["fnmr"] == 0 and p["fmr"] == 0.25,
          "FNMR<=0%: el t MAS GRANDE que lo cumple = 0.4")

    z = zona_traslape([0.9, 0.6], [0.4, 0.1])
    check(z["hay_traslape"] is False and cerca(z["threshold_libre_de_error"], 0.5),
          "sin traslape -> threshold_libre_de_error = 0.5 (punto medio de la brecha)")

    b = barrido(m, nm)
    check(len(b) == 101 and b[0]["threshold"] == 0.0 and b[-1]["threshold"] == 1.0, "barrido 0.00 -> 1.00, 101 pasos")
    check(all(b[i]["fmr"] >= b[i + 1]["fmr"] for i in range(100)), "FMR no-creciente en t")
    check(all(b[i]["fnmr"] <= b[i + 1]["fnmr"] for i in range(100)), "FNMR no-decreciente en t")

    dp = d_prime(m, nm)
    check(dp is not None and dp > 1.0, f"d' = {dp:.2f}")
    dsc = describir(m)
    check(dsc["n"] == 4 and cerca(dsc["min"], 0.4) and cerca(dsc["mediana"], 0.75), "describir()")
    check(describir([]) == {"n": 0}, "describir([]) no truena")
    check("M" in histograma_ascii(m, nm) and "n" in histograma_ascii(m, nm), "histograma ASCII")


# --- [5] harness end to end -------------------------------------------------------------

def _set_e2e() -> Path:
    rng = np.random.default_rng(7)
    a = emb_persona(100)
    b_propio = emb_persona(200)
    # B parecido a A a proposito: es el caso que rompe thresholds.
    b = 0.45 * a + 0.55 * b_propio
    b = b / np.linalg.norm(b)
    c = emb_persona(300)

    def ruidosa(base):
        v = base + rng.standard_normal(512) * 0.6 / np.sqrt(512)
        return v / np.linalg.norm(v)

    fotos = {"ana": [10, 11, 12], "beto": [20, 21], "cris": [30, 31, 40]}
    bases = {"ana": a, "beto": b, "cris": c}
    for persona, ids in fotos.items():
        for i in ids:
            APP.por_id[i] = [] if i == 40 else [cara(ruidosa(bases[persona]))]
            escribir_img(DATA / persona / f"{i:02d}.png", i)

    def r(persona, i):
        return f"../data/{persona}/{i:02d}.png"

    pares = [
        (r("ana", 10), r("ana", 11), True, "misma sesion"),
        (r("ana", 10), r("ana", 12), True, "luz distinta"),
        (r("beto", 20), r("beto", 21), True, ""),
        (r("cris", 30), r("cris", 31), True, ""),
        (r("cris", 30), r("cris", 40), True, "la 40 no tiene cara"),
        (r("ana", 10), r("beto", 20), False, "hermanos — el caso que rompe el threshold"),
        (r("ana", 10), r("cris", 30), False, ""),
        (r("beto", 20), r("cris", 30), False, ""),
        (r("ana", 12), r("beto", 21), False, ""),
        (r("ana", 11), r("cris", 31), False, ""),
    ]
    man = TMP / "manifests" / "e2e.json"
    man.parent.mkdir(parents=True, exist_ok=True)
    man.write_text(json.dumps([{"img_a": x, "img_b": y, "same_person": s, "notes": n} for x, y, s, n in pares]),
                   encoding="utf-8")
    return man


def test_harness_end_to_end() -> None:
    print("\n[5] harness: manifiesto -> CSV -> calibracion")
    man = _set_e2e()
    progreso: list[tuple] = []
    csv1 = OUT / "e2e.csv"
    r = run_manifest(man, RT, csv1, verbose=False, on_progreso=lambda *a: progreso.append(a))
    check(r["pares"] == 10 and r["pares_ok"] == 9 and r["descartados"] == 1, "10 pares, 9 con score, 1 descartado")
    check(r["imagenes_unicas"] == 8, "8 imagenes unicas: cada una se extrae UNA vez")
    check(sum(1 for p in progreso if p[3] == "extraccion") == 8 and progreso[-1][3] == "comparacion",
          "progreso: 8 avisos de extraccion y UN solo aviso de comparacion al final")
    check(progreso[0][1] == 8, "el total se conoce desde el primer aviso")

    with open(csv1, newline="", encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
        cab = list(filas[0].keys())
    check(cab[:7] == ["img_a", "img_b", "same_person", "score", "det_score_a", "det_score_b", "notes"],
          "las 7 primeras columnas son EXACTAMENTE las del encargo")
    check(cab == COLUMNAS_CSV and len(cab) == 18, "18 columnas en total")
    mala = [f for f in filas if f["pair_ok"] == "false"]
    check(len(mala) == 1 and mala[0]["score"] == "" and mala[0]["error_b"] == ErrorCode.NO_FACE,
          "el par fallido tiene score VACIO (no 0) y el error registrado")
    check(filas[0]["provider_a"] == "CUDAExecutionProvider" and filas[0]["sha256_a"], "auditoria: provider y sha256")

    csv2 = OUT / "e2e_2.csv"
    r2 = run_manifest(man, RT, csv2, verbose=False)
    check(r2["en_cache"] == 8 and r2["nuevas"] == 0, "segunda corrida: todo de cache (incluido el fallo)")
    with open(csv2, newline="", encoding="utf-8") as f:
        filas2 = list(csv.DictReader(f))
    check([f["score"] for f in filas] == [f["score"] for f in filas2],
          "la segunda corrida desde cache reproduce los scores EXACTOS")

    datos = cargar_scores(csv1)
    check(datos["match"].size == 4 and datos["nonmatch"].size == 5 and len(datos["descartados"]) == 1,
          "cargar_scores: 4 match, 5 non-match, 1 descartado")
    res = calibrar(csv1, OUT / "cal_e2e", verbose=False)
    for nombre in ("reporte", "sweep", "histograma"):
        check(res["archivos"][nombre] and Path(res["archivos"][nombre]).is_file(), f"calibrar escribe {nombre}")
    with open(res["archivos"]["sweep"], newline="", encoding="utf-8") as f:
        sweep = list(csv.DictReader(f))
    check(len(sweep) == 101, "sweep_fmr_fnmr.csv con 101 filas")
    fmr = [float(s["fmr"]) for s in sweep]
    fnmr = [float(s["fnmr"]) for s in sweep]
    check(all(fmr[i] >= fmr[i + 1] for i in range(100)), "FMR monotona no-creciente")
    check(all(fnmr[i] <= fnmr[i + 1] for i in range(100)), "FNMR monotona no-decreciente")
    texto = Path(res["archivos"]["reporte"]).read_text(encoding="utf-8")
    for seccion in ("0) COMPOSICION DEL SET", "1) MISMA PERSONA", "2) PERSONAS DISTINTAS", "3) TRASLAPE",
                    "4) PUNTOS DE OPERACION", "FRAGILIDAD", "5) BARRIDO"):
        check(seccion in texto, f"el reporte trae '{seccion}'")


# --- [6] dependencia ----------------------------------------------------------------------

def _fila(a: str, b: str, score: float, same: bool) -> dict:
    sha = lambda n: hashlib.sha256(n.encode()).hexdigest()  # noqa: E731
    return {"img_a": f"data/{a}.jpg", "img_b": f"data/{b}.jpg", "score": score, "same_person": same,
            "sha256_a": sha(a), "sha256_b": sha(b), "notes": ""}


def test_dependencia() -> None:
    print("\n[6] dependencia: identidades por transitividad, reuso, contradicciones, jackknife")
    # Fotos: ana/a1..a3, beto/b1..b2, cris/c1..c2, dani/d1..d2
    m = [
        _fila("ana/a1", "ana/a2", 0.80, True),
        _fila("ana/a2", "ana/a3", 0.65, True),  # a1~a3 solo por transitividad
        _fila("beto/b1", "beto/b2", 0.70, True),
        _fila("cris/c1", "cris/c2", 0.50, True),
        _fila("dani/d1", "dani/d2", 0.85, True),
    ]
    nm = [
        _fila("ana/a1", "beto/b1", 0.55, False),
        _fila("beto/b1", "cris/c1", 0.45, False),
        _fila("ana/a1", "cris/c1", 0.35, False),
        _fila("ana/a1", "dani/d1", 0.10, False),
        _fila("cris/c1", "dani/d1", 0.30, False),
        _fila("beto/b2", "dani/d2", 0.35, False),
        _fila("ana/a1", "ana/a3", 0.20, False),  # contradiccion de etiquetado
    ]
    est = estructura(m, nm)
    check(est["n_identidades"] == 4, f"4 identidades deducidas por transitividad ({est['n_identidades']})")
    check([i["persona"] for i in est["identidades"]] == ["ana", "beto", "cris", "dani"],
          "el nombre de cada identidad sale de su carpeta")
    check(est["reuso_max"] == 5 and est["foto_mas_reusada"].endswith("a1.jpg"), "reuso_max = 5 (la foto a1)")
    check(len(est["contradicciones"]) == 1, "detecta 1 contradiccion: non-match entre dos fotos de ana")
    check(est["n_fotos"] == 9 and est["n_pares"] == 12, "9 fotos, 12 pares")

    jk = jackknife_por_persona(m, nm, est)
    ts = [j["threshold"] for j in jk]
    esperado = [0.475, 0.425, 0.600, 0.600]
    check(all(cerca(t, e, 1e-9) for t, e in zip(ts, esperado)), f"jackknife verificado a mano: {ts}")
    rango = max(ts) - min(ts)
    check(cerca(rango, 0.175, 1e-9), "rango 0.175 > 0.05: el set es fragil")

    # El reporte lo dice en voz alta
    p = TMP / "dep.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["img_a", "img_b", "same_person", "score", "notes", "pair_ok",
                                          "sha256_a", "sha256_b"])
        w.writeheader()
        for r in m + nm:
            w.writerow({**r, "same_person": str(r["same_person"]).lower(), "pair_ok": "true"})
    res = calibrar(p, TMP / "cal_dep", verbose=False)
    texto = Path(res["archivos"]["reporte"]).read_text(encoding="utf-8")
    check("fragil" in texto and "CONTRADICCIONES" in texto, "el reporte avisa fragilidad y contradicciones")

    falso = {"img_a": "data/x/1.jpg", "img_b": "data/y/2.jpg", "sha256_a": "cualquier cosa", "sha256_b": "abc"}
    check(_clave_img(falso, "a").startswith("ruta:") and _clave_img(falso, "b").startswith("ruta:"),
          "un sha256 invalido (no hex o < 8) no se usa como identidad: cae a la ruta")


# --- [7] manifiestos ------------------------------------------------------------------------

def test_init_manifest() -> None:
    print("\n[7] init-manifest")
    d = TMP / "data_init"
    for persona, n in (("a", 3), ("b", 2), ("c", 1)):
        (d / persona).mkdir(parents=True)
        for i in range(1, n + 1):
            (d / persona / f"{i}.jpg").write_bytes(b"x")
    (d / "a" / "notas.txt").write_text("no soy foto")
    (d / "a" / ".gitkeep").write_text("")
    sal = TMP / "manifests" / "init.json"

    r = init_manifest(d, sal, verbose=False)
    check(r["match"] == 3, "ancla: match = (3-1) + (2-1) + (1-1) = 3")
    check(r["nonmatch"] == 3, "ancla: non-match = C(3,2) = 3 (anclas entre si)")
    check(any(a["codigo"] == "sin_pares_match" and "'c'" in a["detalle"] for a in r["avisos"]),
          "avisa sin_pares_match para la persona con una sola foto")
    datos = json.loads(sal.read_text(encoding="utf-8"))
    check(all("\\" not in p["img_a"] and p["img_a"].startswith("../data_init/") for p in datos),
          "rutas relativas al manifiesto, con '/'")
    pares = cargar_manifiesto(sal)
    check(all(p["ruta_a"].is_file() and p["ruta_b"].is_file() for p in pares),
          "cargar_manifiesto resuelve las rutas relativas al propio archivo")
    texto1 = sal.read_text(encoding="utf-8")
    init_manifest(d, sal, verbose=False)
    check(sal.read_text(encoding="utf-8") == texto1, "correrlo dos veces produce el mismo manifiesto")

    r = init_manifest(d, sal, modo="todos", verbose=False)
    check(r["match"] == 4 and r["nonmatch"] == 11, "todos: match = C(3,2)+C(2,2) = 4, non-match = 6+3+2 = 11")

    r = init_manifest(d, sal, excluir={"a/1.jpg"}, verbose=False)
    datos = json.loads(sal.read_text(encoding="utf-8"))
    check(r["excluidas"] == 1 and r["match"] == 2, "excluir= del picker saca la foto de la corrida")
    check(all("a/1.jpg" not in p["img_a"] + p["img_b"] for p in datos), "...y no aparece en ningun par")

    malo = TMP / "manifests" / "malo.json"
    malo.write_text(json.dumps([{"img_a": "x.jpg", "img_b": "y.jpg"}]), encoding="utf-8")
    from facid.harness import ManifestError
    try:
        cargar_manifiesto(malo)
        check(False, "same_person faltante -> ManifestError")
    except ManifestError:
        check(True, "same_person faltante -> ManifestError")


def test_descubrir_corpus() -> None:
    print("\n[7b] descubrir_corpus")
    for carpeta, n in (("zeta", 2), ("alfa", 3), ("beta_%x", 1)):
        (CORPUS / carpeta).mkdir(parents=True, exist_ok=True)
        for i in range(n):
            (CORPUS / carpeta / f"{i}.jpg").write_bytes(b"x")
    (CORPUS / "suelta.jpg").write_bytes(b"x")
    (CORPUS / "alfa" / "leeme.txt").write_text("x")

    d = descubrir_corpus(CORPUS)
    check(d["existe"] and d["n_carpetas"] == 3 and d["n_fotos"] == 6, "3 carpetas, 6 fotos (ignora sueltas y .txt)")
    check([c for c, _ in d["carpetas"]] == ["alfa", "beta_%x", "zeta"], "orden alfabetico: reproducible entre corridas")
    d = descubrir_corpus(CORPUS, limite_carpetas=2, limite_por_carpeta=1)
    check(d["n_carpetas"] == 2 and d["n_fotos"] == 2 and d["n_carpetas_total"] == 3, "limites acotan carpetas y fotos")
    d = descubrir_corpus(CORPUS, limite_carpetas=0, limite_por_carpeta=0)
    check(d["n_fotos"] == 6, "0 = SIN LIMITE (no 'las primeras cero carpetas', que dejaba el corpus vacio en silencio)")
    check(descubrir_corpus(TMP / "no_existe")["existe"] is False, "corpus inexistente -> existe=False, no truena")
    fotos = d["carpetas"][0][1]
    check(fotos[0].startswith(str(CORPUS) + os.sep), "source_path se arma sobre la raiz LITERAL")


def test_buscar_consolidado() -> None:
    print("\n[7d] indexar + buscar: consolidado por persona")
    corpus = TMP / "corpus_busqueda"

    def e(*pesos_por_eje, resto: int):
        v = np.zeros(512, np.float32)
        for eje, peso in pesos_por_eje:
            v[eje] = peso
        v[resto] = np.sqrt(max(0.0, 1 - float(np.sum(v ** 2))))
        return v

    # Consultas ortonormales: el score contra cada una es la componente en su eje.
    for i, eje in ((201, 0), (202, 1), (203, 2)):
        APP.por_id[i] = [cara(e((eje, 1.0), resto=500))]
        escribir_img(TMP / "consultas" / f"q{i}.png", i)
    corpus_ids = {
        ("parejo", 211): e((0, .30), (1, .30), (2, .30), resto=10),   # parejo con las tres
        ("parejo", 212): e((0, .20), (1, .20), (2, .20), resto=11),
        ("pico", 213): e((0, .35), (1, .05), (2, .02), resto=12),     # un solo acierto alto
        ("otro1", 214): e((1, .10), resto=13),
        ("otro2", 215): e((1, .08), (2, .08), resto=14),
        ("otro2", 216): None,                                         # sin rostro
    }
    for (persona, i), emb in corpus_ids.items():
        APP.por_id[i] = [] if emb is None else [cara(emb)]
        escribir_img(corpus / persona / f"{i}.png", i)

    eventos: list[dict] = []
    r = indexar_corpus(corpus, RT, on_progreso=eventos.append)
    check(r["fotos_vistas"] == 6 and r["indexadas_ok"] == 5 and r["fallidas"] == 1, "indexa 6 fotos: 5 con rostro, 1 sin")
    check(r["nuevas"] == 6 and r["nuevas_ok"] == 5 and r["nuevas_fallidas"] == 1, "desglose de lo nuevo")
    check(eventos[0]["etapa"] == "descubriendo" and eventos[-1]["etapa"] == "terminado", "etapas del progreso")
    r = indexar_corpus(corpus, RT)
    check(r["en_cache"] == 6 and r["nuevas"] == 0, "reindexar: todo sale de cache (incluido el fallo)")

    cancel = threading.Event()
    cancel.set()
    r = indexar_corpus(corpus, RT, cancelable=cancel)
    check(r["detenido"] is True and r["procesadas"] == 0, "cancelable ya puesto: se detiene antes de la primera foto")

    permiso = threading.Event()  # clear = pausado
    eventos = []
    hilo = threading.Thread(target=lambda: eventos.append(("fin", indexar_corpus(
        corpus, RT, pausable=permiso, on_progreso=eventos.append))))
    hilo.start()
    time.sleep(0.3)
    pausado = any(isinstance(x, dict) and x["etapa"] == "pausado" for x in eventos)
    permiso.set()
    hilo.join(timeout=5)
    check(pausado and not hilo.is_alive() and eventos[-1][0] == "fin",
          "pausable limpio pausa ENTRE fotos; al ponerlo, sigue y termina")

    qs = [TMP / "consultas" / f"q{i}.png" for i in (201, 202, 203)]
    b = buscar(qs, corpus, RT, top_n=2)
    check(b["n_indexado"] == 5 and b["n_carpetas_indexadas"] == 4, "compara contra las 5 fotos indexadas de 4 personas")
    check(all(len(q["coincidencias"]) == 2 for q in b["consultas"]), "top_n por consulta")
    q2 = b["consultas"][1]
    check("pico" not in [c["persona"] for c in q2["coincidencias"]], "'pico' no entra en el top-2 de la consulta 2...")
    pico = next(p for p in b["consolidado"] if p["persona"] == "pico")
    check(len(pico["por_consulta"]) == 3 and cerca(pico["por_consulta"]["q202.png"], 0.05, 1e-5),
          "...pero el consolidado se arma ANTES de recortar: trae su score contra las 3")
    check([p["persona"] for p in b["consolidado"]] == ["parejo", "pico"],
          "ordenado por PROMEDIO: 'parejo' (0.30 x3) antes que 'pico' (0.35 / 0.05 / 0.02)")
    for p in b["consolidado"]:
        vals = list(p["por_consulta"].values())
        check(cerca(p["promedio"], np.mean(vals), 1e-6) and cerca(p["mejor"], max(vals), 1e-6),
              f"{p['persona']}: promedio = media(por_consulta), mejor = max")
    proms = [p["promedio"] for p in b["consolidado"]]
    check(proms == sorted(proms, reverse=True), "verificado con la regla, no con una lista fija")
    parejo = b["consolidado"][0]
    check(parejo["mejor_ruta"] == "parejo/211.png" and parejo["n_fotos_corpus"] == 2,
          "mejor_ruta y n_fotos_corpus por persona")
    check(all(c.get("ruta") == f"{c['persona']}/{c['archivo']}" for q in b["consultas"] for c in q["coincidencias"]),
          "cada coincidencia trae su 'ruta' (para que el historial la guarde)")

    with HistorialStore() as h:
        bid = h.guardar_busqueda("yo", corpus, 0.18, b)
        rel = h.busqueda(bid)
        check(set(b) <= set(rel), "releer una busqueda devuelve la MISMA forma que buscar()")
        check(rel["consultas"][0]["coincidencias"][0]["ruta"] == b["consultas"][0]["coincidencias"][0]["ruta"],
              "coincidencias.ruta se guarda (ya no queda NULL)")
        cob = h.cobertura(corpus)
        check(cob["con_rostro"] == 5 and cob["sin_rostro"] == 1 and cob["procesadas"] == 6,
              f"cobertura desde SQLite: {cob['con_rostro']} con rostro, {cob['sin_rostro']} sin")
        check(cob["total_corpus"] is None, "sin corrida registrada no hay denominador (no se inventa)")
        pag = h.fotos_corpus(corpus, estado="sin_rostro")
        check(pag["total"] == 1 and pag["fotos"][0]["source_path"].endswith("216.png"), "fotos_corpus filtra sin rostro")
        pag = h.fotos_corpus(corpus, persona="parejo", limite=1)
        check(pag["total"] == 2 and len(pag["fotos"]) == 1, "fotos_corpus: total del FILTRO, no de la pagina")
        per = {p["persona"]: p for p in h.personas_corpus(corpus)}
        check(per["otro2"]["con_rostro"] == 1 and per["otro2"]["sin_rostro"] == 1, "desglose por carpeta")


def test_historial() -> None:
    print("\n[7c] historial")
    db = TMP / "hist_solo.sqlite"  # una base SIN las tablas de EmbeddingStore
    with HistorialStore(db) as h:
        cob = h.cobertura(CORPUS)
        check(cob["con_rostro"] == 0 and cob["procesadas"] == 0,
              "cobertura responde 0 en vez de tronar si faltan las tablas de EmbeddingStore")
        reg = h.corpus_registrados()
        check(len(reg) == 1 and reg[0]["ruta"] == str(config.CORPUS_DIR),
              "bootstrap: config.CORPUS_DIR queda registrado, BYTE A BYTE")

        abierta = h.iniciar_corrida("indexado", CORPUS)
        check(h.ultima_corrida(CORPUS) is None, "una corrida ABIERTA no cuenta como ultima (podria no terminar)")
        h.terminar_corrida(abierta, {"carpetas_vistas": 3, "fotos_vistas": 6, "indexadas_ok": 6})
        check(h.ultima_corrida(CORPUS)["id"] == abierta, "terminada, si cuenta")

        lim = h.iniciar_corrida("indexado", CORPUS, limite_carpetas=1)
        h.terminar_corrida(lim, {"carpetas_vistas": 1, "fotos_vistas": 2})
        check(h.ultima_corrida_sin_limites(CORPUS)["id"] == abierta,
              "una corrida con limites NO es el denominador: vio 2 fotos, no el corpus")
        otro = h.iniciar_corrida("indexado", TMP / "otro_corpus")
        h.terminar_corrida(otro, {"fotos_vistas": 999})
        check(h.ultima_corrida_sin_limites(CORPUS)["fotos_vistas"] == 6,
              "el denominador de un corpus no sale de la corrida de OTRO")

        resultado = {"n_indexado": 30, "n_carpetas_indexadas": 3, "consultas": [
            {"consulta": "q1.jpg", "error": None, "coincidencias": [
                {"persona": f"p{i}", "archivo": f"{i}.jpg", "ruta": f"p{i}/{i}.jpg", "score": 0.5 - i * 0.03,
                 "orden": i + 1} for i in range(20)]},
            {"consulta": "q2.jpg", "error": "NO_FACE", "coincidencias": []},
        ], "consolidado": [{"persona": "p0", "mejor": 0.5, "promedio": 0.5, "n_consultas": 1, "n_fotos_corpus": 1,
                            "mejor_ruta": "p0/0.jpg", "por_consulta": {"q1.jpg": 0.5}, "orden": 1}]}
        bid = h.guardar_busqueda("yo", CORPUS, 0.45, resultado)
        b = h.busqueda(bid)
        check(len(b["consultas"][0]["coincidencias"]) == 20,
              "guarda TODO el ranking, no solo lo que pasa el umbral (aqui solo 2 de 20 lo pasan)")
        check(b["consultas"][1]["error"] == "NO_FACE", "una consulta fallida se conserva con su error")
        check(h.busquedas(corpus_dir=CORPUS)[0]["mejor_persona"] == "p0", "resumen del historial")
        check(h.busquedas(corpus_dir=TMP / "otro_corpus") == [], "historial filtrado por corpus_dir exacto")
        check(h.borrar_busqueda(bid) is True and h.borrar_busqueda(bid) is False, "borrar: True y luego False")

        cid = h.registrar_corpus("otro", TMP / "otro_corpus")
        try:
            h.registrar_corpus("otro con otro nombre", TMP / "otro_corpus")
            check(False, "misma ruta -> CorpusDuplicado")
        except CorpusDuplicado:
            check(True, "misma ruta -> CorpusDuplicado (aunque cambie el nombre)")
        check(h.renombrar_corpus(cid, "renombrado") and h.corpus_por_id(cid)["nombre"] == "renombrado", "renombrar")
        check(h.olvidar_corpus(cid) and h.corpus_por_id(cid) is None, "olvidar lo quita del registro")
        check(h.corridas(corpus_dir=TMP / "otro_corpus")[0]["id"] == otro, "...pero NO borra su historial")
        cid2 = h.registrar_corpus("otro", TMP / "otro_corpus")
        check(h.corridas(corpus_dir=TMP / "otro_corpus")[0]["corpus_id"] == cid2,
              "volver a registrar la MISMA ruta recupera su historial intacto")


# --- [8] provider en el reporte -------------------------------------------------------------

def _csv_providers(path: Path, providers: list[tuple[str, str]] | None) -> Path:
    filas = []
    scores = [(0.8, True), (0.7, True), (0.6, True), (0.3, False), (0.2, False), (0.1, False)]
    for i, (s, same) in enumerate(scores):
        fila = {"img_a": f"../data/p{i}/a.jpg", "img_b": f"../data/p{i if same else i + 10}/b.jpg",
                "same_person": "true" if same else "false", "score": f"{s:.6f}", "det_score_a": "0.9",
                "det_score_b": "0.9", "notes": ""}
        if providers is not None:
            fila.update(pair_ok="true", provider_a=providers[i][0], provider_b=providers[i][1])
        filas.append(fila)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)
    return path


def test_provider_en_reporte() -> None:
    print("\n[8] provider en el reporte")
    cuda = "CUDAExecutionProvider"
    cpu = "CPUExecutionProvider"
    r = calibrar(_csv_providers(TMP / "p_uno.csv", [(cuda, cuda)] * 6), TMP / "cal_p1", verbose=False)
    t = Path(r["archivos"]["reporte"]).read_text(encoding="utf-8")
    check(r["providers"] == {cuda: 12} and "NO salieron todos" not in t, "un solo provider: sin alarma")

    mezcla = [(cuda, cuda)] * 4 + [(cuda, cpu), (cpu, cpu)]
    r = calibrar(_csv_providers(TMP / "p_mix.csv", mezcla), TMP / "cal_p2", verbose=False)
    t = Path(r["archivos"]["reporte"]).read_text(encoding="utf-8")
    check("NO salieron todos del mismo provider" in t, "mezclado: avisa")
    check("--force" in t and f"{cuda}: 9" in t and f"{cpu}: 3" in t, "...dice como homogeneizar y cuenta los lados")

    r = calibrar(_csv_providers(TMP / "p_viejo.csv", None), TMP / "cal_p3", verbose=False)
    t = Path(r["archivos"]["reporte"]).read_text(encoding="utf-8")
    check(r["providers"] is None and "provider" not in t.lower(),
          "CSV viejo sin las columnas: sigue calibrando y no menciona el tema, en vez de adivinar")


def main() -> int:
    test_compare()
    test_extract()
    test_reintento_con_margen()
    test_store()
    test_calibracion_exacta()
    test_dependencia()
    test_init_manifest()
    test_descubrir_corpus()
    test_buscar_consolidado()
    test_historial()
    test_harness_end_to_end()
    test_provider_en_reporte()
    if FALLOS:
        print(f"\n{len(FALLOS)} de {OKS[0] + len(FALLOS)} aserciones FALLARON:")
        for f in FALLOS:
            print(f"  - {f}")
        return 1
    print(f"\nTodo bien: {OKS[0]} aserciones.")
    return 0


if __name__ == "__main__":
    codigo = main()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(codigo)
