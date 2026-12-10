"""Pruebas del API sin modelo ni GPU.

Cubre lo que el front consume de verdad: personas, fotos, resultados, tasas.
Y sobre todo el sandbox de rutas: si `?ruta=` se puede escapar de data/, el API
es un lector de archivos arbitrarios, y correr en localhost no arregla eso.

Correr:  python tests/test_api.py
"""

from __future__ import annotations

import csv
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # 1. el repo en sys.path

# 2. temporales, y las env vars ANTES de importar cualquier cosa de facid:
# facid/config.py las lee A NIVEL DE MODULO. Si `import api.main` ocurriera
# antes, estas pruebas apuntarian al data/ y out/ REALES del usuario:
# escribirian en su SQLite y servirian sus fotos.
TMP = Path(tempfile.mkdtemp(prefix="facid_api_"))
DATA = TMP / "data"
OUT = TMP / "out"
CORPUS = TMP / "corpus"
os.environ["FACID_DATA"] = str(DATA)
os.environ["FACID_OUT"] = str(OUT)
os.environ["FACID_CORPUS"] = str(CORPUS)

import warnings  # noqa: E402

warnings.filterwarnings("ignore", category=DeprecationWarning)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FALLOS: list[str] = []
OKS = [0]


def check(cond: bool, msg: str) -> None:
    if cond:
        OKS[0] += 1
        print(f"  ok   {msg}")
    else:
        print(f"  FALLA {msg}")
        FALLOS.append(msg)


def lienzo(path: Path, color: int, ext: str | None = None, lado: int = 48) -> Path:
    """Lienzo liso. imencode + write_bytes y NO cv2.imwrite: en Windows imwrite
    devuelve True pero no crea el archivo si la ruta trae no-ASCII."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((lado, lado, 3), color, dtype=np.uint8)
    img[0, 0, 0] = color
    ok, buf = cv2.imencode(ext or path.suffix, img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


CSV_COLUMNAS = ["img_a", "img_b", "same_person", "score", "det_score_a", "det_score_b", "notes", "pair_ok",
                "error_a", "error_b", "n_faces_a", "n_faces_b", "face_selection_a", "face_selection_b",
                "sha256_a", "sha256_b", "provider_a", "provider_b"]


def preparar_fixture() -> None:
    lienzo(DATA / "yo" / "01.jpg", 10)
    lienzo(DATA / "yo" / "02.jpg", 20)
    lienzo(DATA / "yo" / "03.jpg", 30)
    lienzo(DATA / "yo" / "Captura de pantalla 2026 áé.png", 40)  # asi salen los archivos reales
    lienzo(DATA / "familiar" / "01.jpg", 50)
    lienzo(DATA / "familiar" / "02.jpg", 60)
    lienzo(DATA / "familiar" / "03.webp", 70)
    lienzo(DATA / "otra_1" / "01.jpg", 80)
    (DATA / "yo" / "notas.txt").write_text("no soy una foto", encoding="utf-8")  # señuelo de extension
    (TMP / "secreto.txt").write_text("NO DEBERIAS LEER ESTO", encoding="utf-8")  # objetivo del escape

    # El CSV con las 18 columnas del harness y rutas como las escribe un
    # manifiesto en manifests/. Scores elegidos para verificarse a mano.
    cuda = "CUDAExecutionProvider"
    filas = [
        ("../data/yo/01.jpg", "../data/yo/02.jpg", True, 0.8421, "misma sesion"),
        ("../data/yo/01.jpg", "../data/yo/03.jpg", True, 0.5312, "luz distinta"),
        ("../data/familiar/01.jpg", "../data/familiar/02.jpg", True, 0.7800, ""),
        ("../data/yo/01.jpg", "../data/familiar/01.jpg", False, 0.4126, "hermanos"),
        ("../data/yo/01.jpg", "../data/otra_1/01.jpg", False, 0.2040, ""),
        ("../data/familiar/01.jpg", "../data/otra_1/01.jpg", False, 0.0381, ""),
    ]
    OUT.mkdir(parents=True)
    with open(OUT / "scores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNAS)
        w.writeheader()
        for a, b, same, s, notes in filas:
            w.writerow({"img_a": a, "img_b": b, "same_person": str(same).lower(), "score": f"{s:.6f}",
                        "det_score_a": "0.81", "det_score_b": "0.79", "notes": notes, "pair_ok": "true",
                        "n_faces_a": 1, "n_faces_b": 1, "face_selection_a": "unico", "face_selection_b": "unico",
                        "sha256_a": "", "sha256_b": "", "provider_a": cuda, "provider_b": cuda})
        # El descartado: y su img_b apunta FUERA de data/ (contenido semi-confiable).
        w.writerow({"img_a": "../data/familiar/03.webp", "img_b": "../secreto.txt", "same_person": "true",
                    "score": "", "det_score_a": "0.7", "det_score_b": "", "notes": "", "pair_ok": "false",
                    "error_a": "", "error_b": "NO_FACE", "n_faces_a": 1, "n_faces_b": 0,
                    "provider_a": cuda, "provider_b": ""})
    (OUT / "sweep_fmr_fnmr.csv").write_text("threshold,fmr,fnmr\n0.0,1,0\n", encoding="utf-8")  # señuelo

    lienzo(CORPUS / "candidato_a" / "1.jpg", 110)
    lienzo(CORPUS / "candidato_a" / "2.jpg", 120)
    lienzo(CORPUS / "candidato_b" / "1.jpg", 130)
    lienzo(CORPUS / "candidato_b" / "sin_cara.png", 99)


preparar_fixture()  # 3. fixture en disco: _bootstrap_corpus_default necesita que CORPUS exista

from facid import config  # noqa: E402
from facid.historial import HistorialStore  # noqa: E402

import api.main as api_main  # noqa: E402  (despues del fixture y de las env vars)
from api.main import app  # noqa: E402

cli = TestClient(app)


# --- doble del runtime -------------------------------------------------------------

class _Cara:
    def __init__(self, emb) -> None:
        self.bbox = np.array([2, 2, 40, 40], np.float32)
        self.det_score = 0.88
        self.embedding = emb

    @property
    def normed_embedding(self):
        return self.embedding / np.linalg.norm(self.embedding)


class FakeApp:
    """Un rostro por imagen salvo el id 99 (pixel B (0,0)); embedding sembrado por el color."""

    def get(self, img):
        if int(img[0, 0, 0]) == 99:
            return []
        rng = np.random.default_rng(int(img.mean()))
        return [_Cara(rng.standard_normal(512).astype(np.float32))]


# Shas "c"/"e": el doble del pipeline usa "a"/"b", para no colisionar en la
# llave de cache si alguien corre ambos sobre la misma base.
FAKE_RT = SimpleNamespace(
    app=FakeApp(), model_pack="buffalo_l", det_size=(640, 640), rec_model_file="w600k_r50.onnx",
    rec_model_sha256="c" * 64, det_model_file="det_10g.onnx", det_model_sha256="e" * 64,
    provider_activo="CPUExecutionProvider", insightface_version="fake", onnxruntime_version="fake",
)


def esperar(ruta: str, timeout: float = 20.0) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        e = cli.get(ruta).json()
        if not e["en_curso"]:
            return e
        time.sleep(0.05)
    return cli.get(ruta).json()


# --- secciones -------------------------------------------------------------------------

def api_1() -> None:
    print("\n[api-1] identidad y salud")
    r = cli.get("/health")
    check(r.status_code == 200 and r.json()["status"] == "ok", "/health -> status ok")
    import facid

    r = cli.get("/").json()
    check(r["name"] == "facid api" and r["version"] == facid.__version__,
          "/ expone name='facid api' (lo que sondea dev.mjs) y facid.__version__")


def api_2() -> None:
    print("\n[api-2] personas")
    r = cli.get("/api/personas").json()
    personas = {p["persona"]: p for p in r["personas"]}
    check(set(personas) == {"yo", "familiar", "otra_1"}, "3 personas")
    n = sum(len(p["fotos"]) for p in personas.values())
    check(n == 8, f"8 fotos ({n})")
    rutas = [f["ruta"] for p in personas.values() for f in p["fotos"]]
    check(not any(r.endswith(".txt") for r in rutas), "notas.txt ignorado")
    check(all(not Path(r).is_absolute() and "\\" not in r for r in rutas), "rutas relativas a data/, con '/'")


def api_3() -> None:
    print("\n[api-3] /api/foto y el sandbox")
    r = cli.get("/api/foto", params={"ruta": "yo/01.jpg"})
    check(r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
          and r.content == (DATA / "yo" / "01.jpg").read_bytes(), "200 + content-type + los bytes exactos")
    check(cli.get("/api/foto", params={"ruta": "yo/nada.jpg"}).status_code == 404, "404 si no existe")
    check(cli.get("/api/foto", params={"ruta": "yo/notas.txt"}).status_code == 415, "415 si no es imagen")
    r = cli.get("/api/foto", params={"ruta": "familiar/03.webp"})
    check(r.status_code == 200 and r.headers["content-type"] == "image/webp",
          ".webp con content-type exacto (en Windows mimetypes no lo conoce)")
    r = cli.get("/api/foto", params={"ruta": "yo/Captura de pantalla 2026 áé.png"})
    check(r.status_code == 200, "nombre con espacios y acentos")
    escapes = [
        "../secreto.txt",
        "../../secreto.txt",
        "yo/../../secreto.txt",
        str(TMP / "secreto.txt"),
        "yo/../../../../../../Windows/win.ini",
        "../data_hermano/x.jpg",
    ]
    for e in escapes:
        r = cli.get("/api/foto", params={"ruta": e})
        check(r.status_code == 400, f"escape {e!r} -> 400")
    r = cli.get("/api/foto?ruta=%2e%2e%2fsecreto.txt")
    check(r.status_code == 400, "escape url-encoded -> 400")
    if sys.platform == "win32":
        check(cli.get("/api/foto", params={"ruta": "..\\secreto.txt"}).status_code == 400,
              "escape con backslash (Windows) -> 400")


def api_4() -> None:
    print("\n[api-4] /api/csvs")
    r = cli.get("/api/csvs").json()["csvs"]
    check("scores.csv" in r, "lista scores.csv")
    check(not any(c.startswith("sweep_") for c in r), "excluye sweep_* (son salida, no entrada)")


def api_5() -> None:
    print("\n[api-5] /api/resultados")
    d = cli.get("/api/resultados", params={"csv": "scores.csv"}).json()
    check(d["ok"] is True and d["match"]["n"] == 3 and d["nonmatch"]["n"] == 3, "3 match + 3 non-match")
    check(d["descartados"] == 1, "1 descartado (NO_FACE): no entra como score 0")
    ok = [p for p in d["pares"] if p["pair_ok"]]
    servibles = all(p["foto_a"] and p["foto_b"]
                    and cli.get("/api/foto", params={"ruta": p["foto_a"]}).status_code == 200
                    and cli.get("/api/foto", params={"ruta": p["foto_b"]}).status_code == 200 for p in ok)
    check(len(ok) == 6 and servibles, "las rutas de los 6 pares resuelven a fotos servibles")
    malo = next(p for p in d["pares"] if not p["pair_ok"])
    check(malo["foto_b"] is None and malo["foto_a"] == "familiar/03.webp",
          "una ruta del CSV fuera de data/ resuelve a None: falla cerrado, no exfiltra")
    check(d["estructura"]["n_identidades"] == 3, "n_identidades == 3")
    check(len(d["barrido"]) == 101, "barrido de 101 pasos")
    check(d["eer"] is not None and d["eer"]["eer"] == 0.0, "EER (set separable: 0)")
    check(len(d["fragilidad"]) == 3, "fragilidad: una fila por persona")
    check(d["providers"] == {"CUDAExecutionProvider": 12}, f"providers {d['providers']}")
    check(abs(d["fmr_minima_medible"] - 1 / 3) < 1e-9, "fmr_minima_medible = 1/3")
    check(any(p["etiqueta"] == "FMR <= 1%" and p["resolucion_insuficiente"] for p in d["puntos"]),
          "FMR <= 1% con 3 non-match se marca como resolucion insuficiente")
    check(cli.get("/api/resultados", params={"csv": "../data/yo/01.jpg"}).status_code == 400, "400 sandbox a out/")
    r = cli.get("/api/resultados", params={"csv": "no_existe.csv"}).json()
    check(r["ok"] is False and r["sin_datos"] is True, "CSV inexistente -> estado inicial (ok=false, sin_datos)")


def api_6() -> None:
    print("\n[api-6] /api/tasas, a mano")
    t = cli.get("/api/tasas", params={"threshold": 0.45}).json()
    check(t["fmr"] == 0 and t["fnmr"] == 0, "t=0.45 -> 0/0")
    check(t["fmr_ic"][0] == 0 and t["fmr_ic"][1] > 0.6, "...y aun asi el IC de la FMR llega arriba de 60% (n=3)")
    t = cli.get("/api/tasas", params={"threshold": 0.40}).json()
    check(abs(t["fmr"] - 1 / 3) < 1e-9, "t=0.40 -> el par de hermanos (0.4126) se cuela: FMR 33%")
    t = cli.get("/api/tasas", params={"threshold": 0.60}).json()
    check(abs(t["fnmr"] - 1 / 3) < 1e-9, "t=0.60 -> el par de luz distinta (0.5312) se rechaza: FNMR 33%")
    check(cli.get("/api/tasas", params={"threshold": 5}).status_code == 400, "threshold=5 -> 400")


def api_7() -> None:
    print("\n[api-7] el API no contamina la CLI")
    # Se lee el FUENTE: inspeccionar sys.modules solo probaria el orden de
    # importacion de ESTA ejecucion, no la propiedad estructural.
    modulos = sorted((RAIZ / "facid").glob("*.py"))
    for m in modulos:
        fuente = m.read_text(encoding="utf-8")
        check("import api" not in fuente and "from api" not in fuente and "fastapi" not in fuente,
              f"facid/{m.name} no importa api/ ni fastapi")
    lineas = (RAIZ / "requirements.txt").read_text(encoding="utf-8").lower().splitlines()
    reqs = [ln.split("#")[0].strip() for ln in lineas if ln.split("#")[0].strip()]
    check(not any(r.startswith(("fastapi", "uvicorn")) for r in reqs),
          "fastapi/uvicorn no estan en requirements.txt de la raiz")


def api_8() -> None:
    print("\n[api-8] CORS")
    permitidos = ["http://localhost:5200", "http://127.0.0.1:5200", "http://localhost:5201",
                  "http://localhost:5299", "http://localhost:5173", "http://127.0.0.1:4173",
                  "http://localhost:4199", "http://localhost:5199"]
    negados = ["https://localhost:5200",           # esquema
               "http://localhost.evil.com:5200",   # sufijo pegado al hostname
               "http://evil.com:5200",
               "http://localhost:5300",            # fuera del rango 52xx
               "http://localhost:8007",
               "http://192.168.1.5:5200"]
    for o in permitidos:
        r = cli.get("/health", headers={"Origin": o})
        check(r.headers.get("access-control-allow-origin") == o, f"permitido {o}")
    for o in negados:
        r = cli.get("/health", headers={"Origin": o})
        check("access-control-allow-origin" not in r.headers, f"negado {o}")
    r = cli.options("/api/csvs", headers={"Origin": "http://localhost:5200", "Access-Control-Request-Method": "DELETE"})
    check(r.status_code == 400, "preflight de DELETE negado: solo GET y POST")


def api_9() -> None:
    print("\n[api-9] mover-foto")
    r = cli.post("/api/mover-foto", json={"ruta": "yo/03.jpg", "persona": "familiar"})
    check(r.status_code == 200 and r.json()["movido"] and r.json()["a"] == "familiar/03.jpg",
          "rename real yo/03.jpg -> familiar/03.jpg")
    check((DATA / "familiar" / "03.jpg").is_file() and not (DATA / "yo" / "03.jpg").exists(), "...en disco")
    r = cli.post("/api/mover-foto", json={"ruta": "familiar/03.jpg", "persona": "yo"})
    check(r.status_code == 200 and (DATA / "yo" / "03.jpg").is_file(), "y de regreso")
    r = cli.post("/api/mover-foto", json={"ruta": "yo/01.jpg", "persona": "yo"})
    check(r.status_code == 200 and r.json()["movido"] is False, "misma persona -> 200 no-op explicito")
    antes = (DATA / "familiar" / "02.jpg").read_bytes()
    r = cli.post("/api/mover-foto", json={"ruta": "yo/02.jpg", "persona": "familiar"})
    check(r.status_code == 409 and (DATA / "familiar" / "02.jpg").read_bytes() == antes
          and (DATA / "yo" / "02.jpg").is_file(), "colision -> 409 sin pisar ninguna de las dos")
    for persona in ("a/b", "..", "", "x\\y"):
        r = cli.post("/api/mover-foto", json={"ruta": "yo/01.jpg", "persona": persona})
        check(r.status_code == 400, f"persona {persona!r} -> 400")
    r = cli.post("/api/mover-foto", json={"ruta": "../secreto.txt", "persona": "yo"})
    check(r.status_code == 400 and (TMP / "secreto.txt").is_file(), "escape -> 400 y secreto.txt intacto")


def api_10() -> None:
    print("\n[api-10] subir-fotos")
    r = cli.post("/api/subir-fotos", data={"persona": "nuevo"},
                 files=[("archivos", ("foto1.jpg", b"A" * 10, "image/jpeg"))])
    check(r.status_code == 200 and r.json()["guardadas"] == ["nuevo/foto1.jpg"], "multipart -> data/nuevo/foto1.jpg")
    r = cli.post("/api/subir-fotos", data={"persona": "nuevo"},
                 files=[("archivos", ("foto1.jpg", b"B" * 20, "image/jpeg"))])
    check(r.json()["guardadas"] == ["nuevo/foto1_2.jpg"], "colision -> foto1_2.jpg")
    check((DATA / "nuevo" / "foto1.jpg").stat().st_size == 10 and (DATA / "nuevo" / "foto1_2.jpg").stat().st_size == 20,
          "sin sobreescribir la original")
    r = cli.post("/api/subir-fotos", data={"persona": "nuevo"},
                 files=[("archivos", ("../../malo.jpg", b"C", "image/jpeg"))])
    check(r.status_code == 200 and r.json()["guardadas"] == ["nuevo/malo.jpg"] and not (TMP / "malo.jpg").exists(),
          "un filename malicioso se reduce a su basename")
    r = cli.post("/api/subir-fotos", data={"persona": "../x"}, files=[("archivos", ("a.jpg", b"x", "image/jpeg"))])
    check(r.status_code == 400, "persona invalida -> 400")
    r = cli.post("/api/subir-fotos", data={"persona": "nuevo"}, files=[("archivos", ("a.txt", b"x", "text/plain"))])
    check(r.status_code == 415, "extension no imagen -> 415")
    shutil.rmtree(DATA / "nuevo")


def api_11() -> int:
    print("\n[api-11] registro de corpus")
    reg = cli.get("/api/corpus/registrados").json()["corpus"]
    check(len(reg) == 1 and reg[0]["ruta"] == str(config.CORPUS_DIR) and reg[0]["existe"],
          "bootstrap: la ruta registrada es BYTE A BYTE la de config.CORPUS_DIR")
    cid = reg[0]["id"]
    r = cli.post("/api/corpus/registrar", json={"nombre": "otro nombre", "ruta": str(CORPUS)})
    check(r.status_code == 409, "misma ruta -> 409 aunque cambie el nombre")
    r = cli.post("/api/corpus/registrar", json={"nombre": "x", "ruta": str(TMP / "no_existe")})
    check(r.status_code == 400, "ruta inexistente -> 400")
    r = cli.post("/api/corpus/registrar", json={"nombre": "  ", "ruta": str(CORPUS)})
    check(r.status_code == 400, "nombre vacio -> 400")
    (TMP / "corpus2" / "alguien").mkdir(parents=True)
    lienzo(TMP / "corpus2" / "alguien" / "1.jpg", 140)
    r = cli.post("/api/corpus/registrar", json={"nombre": "segundo", "ruta": str(TMP / "corpus2")})
    check(r.status_code == 200 and r.json()["nombre"] == "segundo", "registrar un segundo corpus")
    cid2 = r.json()["id"]
    r = cli.post(f"/api/corpus/{cid2}/renombrar", json={"nombre": "renombrado"})
    check(r.status_code == 200 and r.json()["nombre"] == "renombrado", "renombrar")
    check(cli.post(f"/api/corpus/{cid2}/renombrar", json={"nombre": ""}).status_code == 400, "renombrar vacio -> 400")
    check(cli.post("/api/corpus/9999/renombrar", json={"nombre": "x"}).status_code == 404, "renombrar id inexistente -> 404")
    check(cli.post(f"/api/corpus/{cid2}/olvidar").status_code == 200, "olvidar")
    check(cli.get("/api/corpus/resumen", params={"corpus_id": cid2}).status_code == 404,
          "un id olvidado da 404: NO cae a otra ruta")
    r = cli.get("/api/corpus/foto", params={"corpus_id": cid2, "ruta": "alguien/1.jpg"})
    check(r.status_code == 404, "...tampoco sirve sus fotos")
    check(cli.post(f"/api/corpus/{cid2}/olvidar").status_code == 404, "olvidar dos veces -> 404")
    return cid


def api_12(cid: int) -> None:
    print("\n[api-12] corpus: resumen y fotos")
    r = cli.get("/api/corpus/resumen", params={"corpus_id": cid}).json()
    check(r["existe"] and r["n_carpetas"] == 2, "n_carpetas == 2")
    r = cli.get("/api/corpus/foto", params={"corpus_id": cid, "ruta": "candidato_a/1.jpg"})
    check(r.status_code == 200 and r.headers["content-type"] == "image/jpeg", "sirve una foto del corpus")
    check(cli.get("/api/corpus/foto", params={"corpus_id": cid, "ruta": "../secreto.txt"}).status_code == 400,
          "escape del corpus -> 400")
    check(cli.get("/api/corpus/foto", params={"corpus_id": cid, "ruta": "candidato_a/9.jpg"}).status_code == 404, "404")


def api_13(cid: int) -> None:
    print("\n[api-13] indexar, cobertura, fotos del corpus, buscar e historial")
    api_main._runtimes["cpu"] = FAKE_RT  # sin modelo: el doble entra por la cache de runtimes

    check(cli.post("/api/corpus/indexar/detener").status_code == 409, "detener sin nada corriendo -> 409")
    check(cli.post("/api/corpus/indexar", json={"corpus_id": 999}).status_code == 404,
          "indexar un corpus inexistente -> 404 SINCRONO")
    r = cli.post("/api/corpus/indexar", json={"corpus_id": cid, "device": "cpu"})
    check(r.status_code == 200 and r.json()["en_curso"] is True, "indexar arranca en un hilo")
    e = esperar("/api/corpus/indexar/estado")
    check(e["etapa"] == "terminado" and e["error"] is None and e["resultado"]["fotos_vistas"] == 4,
          f"termina: {e['etapa']} {e['error']}")
    check(e["nuevas_ok"] == 3 and e["nuevas_fallidas"] == 1 and e["corpus_nombre"] == "corpus",
          "desglose nuevas/con rostro/sin rostro y el nombre del corpus")

    c = cli.get("/api/corpus/cobertura", params={"corpus_id": cid}).json()
    check(c["con_rostro"] == 3 and c["sin_rostro"] == 1 and c["procesadas"] == 4, "cobertura 3 + 1 = 4")
    check(c["total_corpus"] == 4 and c["sin_procesar"] == 0, "denominador de la ultima corrida completa")

    r = cli.get("/api/corpus/fotos", params={"corpus_id": cid, "estado": "sin_rostro"}).json()
    check(r["total"] == 1 and r["fotos"][0]["ruta"] == "candidato_b/sin_cara.png", "filtro sin_rostro")
    r = cli.get("/api/corpus/fotos", params={"corpus_id": cid, "persona": "candidato_a", "limite": 1}).json()
    check(r["total"] == 2 and len(r["fotos"]) == 1 and r["fotos"][0]["persona"] == "candidato_a",
          "paginacion: total del filtro, no de la pagina")
    r = cli.get("/api/corpus/fotos", params={"corpus_id": cid, "offset": 1, "limite": 1}).json()
    check(r["total"] == 4 and r["fotos"][0]["ruta"] == "candidato_a/2.jpg", "offset")
    check(cli.get("/api/corpus/fotos", params={"corpus_id": cid, "estado": "bogus"}).status_code == 422,
          "estado invalido -> 422")
    check(cli.get("/api/corpus/fotos", params={"corpus_id": cid, "persona": ".."}).status_code == 400,
          "persona con '..' -> 400")
    p = cli.get("/api/corpus/personas", params={"corpus_id": cid}).json()["personas"]
    check([x["persona"] for x in p] == ["candidato_a", "candidato_b"], "desglose por carpeta")

    r = cli.post("/api/corpus/buscar", json={"corpus_id": cid, "persona": "otra_1", "umbral": 0.181, "top_n": 2})
    check(r.status_code == 200, f"buscar sincrono ({r.status_code})")
    b = r.json()
    check(b["n_indexado"] == 3 and len(b["consultas"]) == 1 and len(b["consultas"][0]["coincidencias"]) == 2,
          "compara contra lo indexado, top_n por consulta")
    check(b["consultas"][0]["ruta"] == "otra_1/01.jpg", "la ruta de la consulta vuelve relativa a data/")
    check(api_main._permiso_indexar.is_set(), "el permiso de indexar se repone al terminar")
    check(cli.post("/api/corpus/buscar", json={"corpus_id": cid, "persona": "nadie"}).status_code == 400,
          "sin fotos de referencia -> 400")
    bid = b["id"]

    # Una busqueda de otro corpus, para probar el filtro
    with HistorialStore() as h:
        h.guardar_busqueda("yo", TMP / "corpus2", 0.2, {"consultas": [], "consolidado": []})
    lista = cli.get("/api/busquedas", params={"corpus_id": cid}).json()["busquedas"]
    check([x["id"] for x in lista] == [bid], "historial filtrado por corpus_dir exacto")
    check(len(cli.get("/api/busquedas").json()["busquedas"]) == 2, "sin filtro: todas")
    rel = cli.get(f"/api/busquedas/{bid}").json()
    check({"consultas", "consolidado", "n_indexado"} <= set(rel)
          and rel["consultas"][0]["coincidencias"][0]["ruta"] == b["consultas"][0]["coincidencias"][0]["ruta"],
          "relectura por id con la MISMA forma que buscar()")
    check(cli.post(f"/api/busquedas/{bid}/borrar").status_code == 200, "borrar")
    check(cli.post(f"/api/busquedas/{bid}/borrar").status_code == 404, "borrar otra vez -> 404, sin efectos")
    check(cli.get(f"/api/busquedas/{bid}").status_code == 404, "ya no existe")

    # Labs de punta a punta con el doble: manifiesto -> corrida -> resultados
    r = cli.post("/api/manifiesto", json={"salida": "mi_set.json", "modo": "ancla", "excluir": ["yo/02.jpg"]})
    check(r.status_code == 200 and r.json()["excluidas"] == 1 and r.json()["manifiesto"] == "mi_set.json",
          "manifiesto con excluir= del picker")
    check(cli.post("/api/manifiesto", json={"salida": "../fuera.json"}).status_code == 400, "manifiesto fuera -> 400")
    check(cli.post("/api/corrida", json={"manifiesto": "no_existe.json"}).status_code == 404, "corrida sin manifiesto -> 404")
    r = cli.post("/api/corrida", json={"manifiesto": "mi_set.json", "salida": "corrida.csv", "device": "cpu"})
    check(r.status_code == 200 and r.json()["total"] > 0, "la corrida conoce el total desde el POST")
    e = esperar("/api/corrida/estado")
    check(e["etapa"] == "terminado" and e["resultado"]["csv_nombre"] == "corrida.csv", f"corrida: {e['etapa']} {e['error']}")
    d = cli.get("/api/resultados", params={"csv": "corrida.csv"}).json()
    check(d["ok"] and d["match"]["n"] + d["nonmatch"]["n"] == e["resultado"]["pares_ok"],
          "el CSV de la corrida se analiza con los mismos numeros")


def main() -> int:
    api_1()
    api_2()
    api_3()
    api_4()
    api_5()
    api_6()
    api_7()
    api_8()
    api_9()
    api_10()
    cid = api_11()
    api_12(cid)
    api_13(cid)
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
