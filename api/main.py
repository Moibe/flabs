"""Capa HTTP delgada sobre facid, para que el front pueda ver los resultados.

REGLA DE DEPENDENCIA, no negociable: este modulo importa `facid`; `facid` nunca
importa esto. La CLI no sabe que el API existe y sigue funcionando igual con el
API apagado, desinstalado o borrado. Aqui no vive ni una linea de logica de
calibracion: todo lo que se responde sale de llamar a las MISMAS funciones que
usa la CLI.

Consecuencia practica: si un numero del front no cuadra con el de la terminal,
es un bug de serializacion, nunca dos implementaciones que se separaron.

Solo lectura salvo los POST explicitos (generar manifiesto / correr una
corrida / mover una foto entre personas / subir fotos / registrar, renombrar
u olvidar un corpus externo / indexar ese corpus / detener esa indexacion /
buscar contra ese corpus / borrar una busqueda guardada). Escucha en
127.0.0.1 y nada mas: esto procesa fotos de personas que dieron
consentimiento para un experimento, no para exponer un puerto.

Arranque:  uvicorn api.main:app --host 127.0.0.1 --port 8007
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import facid  # noqa: E402
import facid.calibrate as cal  # noqa: E402
from facid import dependencia  # noqa: E402
from facid.config import DATA_DIR, OUT_DIR  # noqa: E402
from facid.harness import (  # noqa: E402
    EXTENSIONES, ManifestError, cargar_manifiesto, descubrir_personas, imagenes_unicas, init_manifest,
)
from facid.historial import CorpusDuplicado, HistorialStore  # noqa: E402

# Lo pesado (facid.runtime, facid.store, facid.busqueda: onnxruntime y 300 MB
# de modelo) se importa DENTRO de las funciones: asi arrancar uvicorn no carga
# nada y /health contesta en milisegundos.

app = FastAPI(
    title="facid api",  # <- firma de identidad que sondea web/scripts/dev.mjs
    version=facid.__version__,
    description="Capa de lectura sobre el PoC. La CLI es la fuente de verdad.",
)

# El dev server de Vite corre en otro puerto, y NO siempre en el mismo: si el
# configurado esta ocupado se mueve al siguiente (strictPort: false). Con una
# lista fija de origenes, ese corrimiento hace que el browser bloquee cada
# llamada por CORS, y en pantalla se ve igual que «el API esta apagada» — un
# rato perdido persiguiendo el error equivocado.
#
# Solo localhost/127.0.0.1: una pagina remota nunca tiene ese origen, asi que
# no puede llegarle a este API aunque conozca el puerto.
#
# Rangos: 5200-5299 (el puerto fijo de este proyecto y sus corrimientos),
# 4170-4199 y 5170-5199 (defaults de Vite dev/preview, por si alguien corre
# `vite dev` suelto). Solo http. Solo GET y POST: lo destructivo va por POST.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1):(52\d\d|41[7-9]\d|51[7-9]\d)$",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# El tipo se declara a mano y no se deja a `mimetypes`: en Windows .webp no esta
# registrado y sale como application/octet-stream, que el browser puede negarse
# a pintar dentro de un <img>.
TIPO_IMG = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".bmp": "image/bmp", ".webp": "image/webp"}
EXT_IMG = set(TIPO_IMG)
assert EXT_IMG == set(EXTENSIONES)

# Junto a data/, no junto al repo: asi FACID_DATA (las pruebas) se lleva
# tambien los manifiestos a su temporal.
MANIFESTS_DIR = DATA_DIR.parent / "manifests"


# =============================================================================
# Rutas: todo lo que viene del cliente se ancla dentro del repo. Sin esto,
# `?ruta=../../../etc/passwd` seria un lector de archivos arbitrario, y «es
# local» no es una defensa.
# =============================================================================

def _dentro(base: Path, rel: str) -> Path:
    """`base/rel`, SOLO si cae dentro de base. 400 si se escapa.

    resolve() ANTES de comparar (colapsa '..' y symlinks), e is_relative_to y
    no un startswith de strings. 400 y no 404: el escape es un error explicito
    del cliente, distinguible de "no existe".
    """
    destino = (base / rel).resolve()
    if not destino.is_relative_to(base.resolve()):
        raise HTTPException(400, f"ruta fuera de {base.name}/: {rel!r}")
    return destino


def _resolver_corpus(corpus_id: int, hist: HistorialStore) -> Path:
    """corpus_id -> Path, SOLO si esta en el registro. Es la unica forma en
    que estos endpoints resuelven una raiz de filesystem a partir de lo que
    manda el cliente: nunca se acepta una ruta cruda aqui, solo un id ya
    validado contra `corpus_registrados`. Sin esto, /api/corpus/foto con una
    ruta arbitraria seria un lector de archivos sin restriccion — la unica
    ruta cruda que SI se acepta de un cliente es al REGISTRAR un corpus
    nuevo (POST /api/corpus/registrar), y ahi se valida que exista como
    carpeta antes de aceptarla."""
    fila = hist.corpus_por_id(corpus_id)
    if fila is None:
        raise HTTPException(404, f"no existe el corpus registrado {corpus_id}")
    return Path(fila["ruta"])


def _resolver_foto(raw: str) -> str | None:
    """Ruta tal como viene en el CSV -> ruta relativa a data/ servible, o None.

    El CSV guarda la ruta relativa a la carpeta del MANIFIESTO
    (`../data/yo/01.jpg`). Se prueban bases plausibles en orden y se devuelve
    la primera que exista DENTRO de data/. El CSV es contenido semi-confiable:
    si el API devolviera su ruta tal cual, un `../../../Windows/win.ini`
    dentro del CSV convertiria el pipeline en exfiltracion. Falla cerrado.
    """
    if not raw:
        return None
    data = DATA_DIR.resolve()
    s = raw.replace("\\", "/")
    p = Path(s)
    # Derivadas de DATA_DIR y no de REPO, para que FACID_DATA siga funcionando.
    bases = [DATA_DIR.parent / "manifests", DATA_DIR.parent, DATA_DIR, REPO / "manifests", REPO]
    candidatos = [p] if p.is_absolute() else [b / p for b in bases]
    # Ultimo recurso: la cola despues del ultimo /data/. Cubre manifiestos con
    # rutas absolutas de otra maquina (extraer en la Ubuntu, analizar en la laptop).
    marca = f"/{DATA_DIR.name}/"
    i = s.rfind(marca)
    if i >= 0:
        candidatos.append(DATA_DIR / s[i + len(marca):])
    for c in candidatos:
        try:
            r = c.resolve()
        except OSError:
            continue
        if r.is_relative_to(data) and r.is_file():
            return r.relative_to(data).as_posix()
    return None


def _validar_persona(persona: str) -> str:
    # Es un NOMBRE DE CARPETA, no una ruta. Sin esto "../../" seria un destino
    # valido para el rename.
    if "/" in persona or "\\" in persona or persona in ("", ".", ".."):
        raise HTTPException(400, f"nombre de persona invalido: {persona!r}")
    return persona


def _a_ruta_de(base: Path, source_path: str | None) -> str | None:
    """Ruta absoluta (de SQLite) -> relativa a base, o None si ya no cae ahi."""
    if not source_path:
        return None
    try:
        return Path(source_path).relative_to(base).as_posix()
    except ValueError:
        try:
            return Path(source_path).resolve().relative_to(base.resolve()).as_posix()
        except (ValueError, OSError):
            return None


def _servir_imagen(destino: Path) -> FileResponse:
    if destino.suffix.lower() not in EXT_IMG:
        raise HTTPException(415, f"no es una imagen: {destino.name}")
    if not destino.is_file():
        raise HTTPException(404, f"no existe: {destino.name}")
    return FileResponse(destino, media_type=TIPO_IMG[destino.suffix.lower()])


# =============================================================================
# Modelo: uno por device, cargado una vez por proceso.
# =============================================================================

_runtimes: dict[str, Any] = {}
_runtimes_lock = threading.Lock()


def _runtime(device: str):
    """Carga (una sola vez) el runtime del device pedido.

    require_gpu=False: si se pide cuda y queda en CPU, el API sigue y lo
    REPORTA (/api/entorno lo marca) en vez de negarse a trabajar.
    """
    from facid.runtime import load_runtime

    with _runtimes_lock:
        rt = _runtimes.get(device)
        if rt is None:
            rt = load_runtime(device, require_gpu=False, verbose=True)
            _runtimes[device] = rt
        return rt


# =============================================================================
# Identidad y salud
# =============================================================================

@app.get("/")
def raiz() -> dict[str, str]:
    return {"name": app.title, "version": facid.__version__}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": facid.__version__}


# =============================================================================
# Labs / Calibracion: el set, los resultados, el entorno
# =============================================================================

@app.get("/api/personas")
def personas() -> dict[str, Any]:
    """Carpetas de data/ con sus fotos. No toca el modelo."""
    data = DATA_DIR.resolve()
    salida = []
    for persona, fotos in descubrir_personas(DATA_DIR).items():
        salida.append({
            "persona": persona,
            "fotos": [{"ruta": f.resolve().relative_to(data).as_posix(), "archivo": f.name} for f in fotos],
        })
    return {"data_dir": str(DATA_DIR), "personas": salida}


@app.get("/api/foto")
def foto(ruta: str) -> FileResponse:
    return _servir_imagen(_dentro(DATA_DIR, ruta))


@app.get("/api/csvs")
def csvs() -> dict[str, list[str]]:
    """CSVs de scores en out/, el mas reciente primero. Los sweep_* son SALIDA
    de calibrate, no entrada: no se listan."""
    if not OUT_DIR.is_dir():
        return {"csvs": []}
    archivos = [p for p in OUT_DIR.glob("*.csv") if not p.name.startswith("sweep_")]
    archivos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return {"csvs": [p.name for p in archivos]}


def _cargar_csv(nombre: str) -> dict[str, Any]:
    ruta = _dentro(OUT_DIR, nombre)
    if not ruta.is_file():
        raise HTTPException(404, f"no existe out/{nombre}")
    try:
        return cal.cargar_scores(ruta)
    except (ValueError, KeyError, UnicodeDecodeError) as e:
        raise HTTPException(422, f"{nombre} no es un CSV de scores valido: {e}") from e


def _par(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "fila": f["fila"],
        "img_a": f.get("img_a"),
        "img_b": f.get("img_b"),
        "foto_a": _resolver_foto(f.get("img_a") or ""),
        "foto_b": _resolver_foto(f.get("img_b") or ""),
        "same_person": f["same_person"],
        "score": f["score"],
        "pair_ok": f["pair_ok"],
        "notes": f.get("notes") or "",
        "det_score_a": cal._float(f.get("det_score_a")),
        "det_score_b": cal._float(f.get("det_score_b")),
        "error_a": f.get("error_a") or None,
        "error_b": f.get("error_b") or None,
        "face_selection_a": f.get("face_selection_a") or None,
        "face_selection_b": f.get("face_selection_b") or None,
        "provider_a": f.get("provider_a") or None,
        "provider_b": f.get("provider_b") or None,
    }


@app.get("/api/resultados")
def resultados(csv: str = "scores.csv") -> dict[str, Any]:
    """El analisis completo de un CSV, en JSON.

    NO llama a calibrate.calibrar(): esa escribe PNG + sweep CSV + reporte de
    texto como efecto secundario, y un GET no debe tener efectos secundarios.
    Se arma con las mismas primitivas. Mismo codigo, sin efectos secundarios.
    """
    ruta = _dentro(OUT_DIR, csv)
    if not ruta.is_file():
        # No es un error del API: es el estado inicial real (hay fotos pero
        # nadie ha corrido el pipeline). El front lo pinta como tal.
        return {"ok": False, "sin_datos": True, "csv": csv,
                "error": f"Todavia no existe out/{csv}: corre el pipeline primero."}
    datos = _cargar_csv(csv)
    m, nm = datos["match"], datos["nonmatch"]
    est = dependencia.estructura(datos["filas_match"], datos["filas_nonmatch"])
    filas = sorted([*datos["filas_match"], *datos["filas_nonmatch"], *datos["descartados"]], key=lambda f: f["fila"])
    return {
        "ok": True,
        "sin_datos": False,
        "csv": csv,
        "n_filas": datos["n_filas"],
        "pares": [_par(f) for f in filas],
        "match": cal.describir(m),
        "nonmatch": cal.describir(nm),
        "descartados": len(datos["descartados"]),
        "traslape": cal.zona_traslape(m, nm),
        "d_prime": cal.d_prime(m, nm),
        "eer": cal.eer(m, nm),
        "puntos": cal.puntos_de_operacion(m, nm),
        "barrido": cal.barrido(m, nm),
        "estructura": est,
        "fragilidad": dependencia.jackknife_por_persona(datos["filas_match"], datos["filas_nonmatch"], est),
        "providers": cal._providers_usados(datos),
        "fmr_minima_medible": (1.0 / nm.size) if nm.size else None,
    }


@app.get("/api/tasas")
def tasas(threshold: float, csv: str = "scores.csv") -> dict[str, Any]:
    """FMR/FNMR con su IC en un threshold exacto (Clopper-Pearson sale de scipy,
    no se reimplementa en TypeScript)."""
    if not -1.0 <= threshold <= 1.0:
        raise HTTPException(400, f"threshold fuera de [-1, 1]: {threshold}")
    datos = _cargar_csv(csv)
    return cal.fmr_fnmr(datos["match"], datos["nonmatch"], threshold)


@app.get("/api/entorno")
def entorno(device: str = Query("cpu", pattern="^(cuda|cpu)$")) -> dict[str, Any]:
    """`facid doctor` en JSON. CARGA EL MODELO: puede tardar."""
    try:
        rt = _runtime(device)
    except Exception as e:  # noqa: BLE001 — se reporta al front tal cual
        raise HTTPException(500, f"no se pudo cargar el modelo: {type(e).__name__}: {e}") from e
    fp = rt.fingerprint.to_dict()
    return {
        **fp,
        "pedido": device,
        "cayo_a_cpu": device == "cuda" and rt.provider_activo != "CUDAExecutionProvider",
        "rec_model_file": rt.rec_model_file,
        "det_model_file": rt.det_model_file,
    }


@app.get("/api/store")
def store() -> dict[str, Any]:
    from facid.store import EmbeddingStore

    with EmbeddingStore() as st:
        return st.resumen()


class PedidoManifiesto(BaseModel):
    salida: str = "mi_set.json"
    modo: str = Field("ancla", pattern="^(ancla|todos)$")
    excluir: list[str] = []


@app.post("/api/manifiesto")
def crear_manifiesto(p: PedidoManifiesto) -> dict[str, Any]:
    destino = _dentro(MANIFESTS_DIR, p.salida)
    if destino.suffix.lower() != ".json":
        raise HTTPException(400, "el manifiesto debe terminar en .json")
    r = init_manifest(DATA_DIR, destino, modo=p.modo, excluir=set(p.excluir) or None, verbose=False)
    return {**r, "manifiesto": destino.name}


# -----------------------------------------------------------------------------
# Job A — corrida de manifiesto.
#
# La corrida real (cargar ~300 MB de ONNX y extraer cada foto) puede tardar
# minutos con sets grandes, y un solo POST bloqueante no tiene forma de avisar
# progreso mientras tanto. Se lanza en un hilo aparte; este dict, detras de un
# lock, es el unico canal entre ese hilo y los GET que preguntan como va. Un
# dict global alcanza porque el uso real es UN usuario local corriendo UNA
# cosa a la vez, no una cola de trabajos concurrentes.
# -----------------------------------------------------------------------------
_corrida_lock = threading.Lock()
_corrida_estado: dict[str, Any] = {"en_curso": False, "etapa": "", "actual": 0, "total": 0,
                                   "archivo": "", "resultado": None, "error": None}


class PedidoCorrida(BaseModel):
    manifiesto: str = "mi_set.json"
    salida: str = "scores.csv"
    device: str = Field("cpu", pattern="^(cuda|cpu)$")
    face_policy: str = Field("strict", pattern="^(strict|largest)$")
    force: bool = False


@app.post("/api/corrida")
def correr(p: PedidoCorrida) -> dict[str, Any]:
    # Toda la validacion ocurre AQUI, sincrona, antes de arrancar el hilo: asi
    # los errores salen en la respuesta del POST y no perdidos en un hilo.
    man = _dentro(MANIFESTS_DIR, p.manifiesto)
    if not man.is_file():
        raise HTTPException(404, f"no existe manifests/{p.manifiesto}: generalo primero")
    salida = _dentro(OUT_DIR, p.salida)
    if salida.suffix.lower() != ".csv" or salida.name.startswith("sweep_"):
        raise HTTPException(400, "la salida debe ser un .csv que no empiece con sweep_")
    try:
        pares = cargar_manifiesto(man)
    except ManifestError as e:
        raise HTTPException(400, str(e)) from e
    total = len(imagenes_unicas(pares))

    with _corrida_lock:
        if _corrida_estado["en_curso"]:
            raise HTTPException(409, "ya hay una corrida en curso")
        _corrida_estado.update(en_curso=True, etapa="cargando_modelo", actual=0, total=total,
                               archivo="", resultado=None, error=None)

    def progreso(actual: int, total: int, archivo: str, etapa: str) -> None:
        with _corrida_lock:
            _corrida_estado.update(actual=actual, total=total, archivo=archivo, etapa=etapa)

    def trabajo() -> None:
        try:
            from facid.harness import run_manifest

            rt = _runtime(p.device)
            r = run_manifest(man, rt, salida, face_policy=p.face_policy, force=p.force,
                             verbose=False, on_progreso=progreso)
            with _corrida_lock:
                _corrida_estado.update(etapa="terminado", resultado={**r, "csv_nombre": salida.name})
        except Exception as e:  # noqa: BLE001
            with _corrida_lock:
                _corrida_estado.update(etapa="error", error=f"{type(e).__name__}: {e}")
        finally:
            with _corrida_lock:
                _corrida_estado["en_curso"] = False

    threading.Thread(target=trabajo, daemon=True, name="facid-corrida").start()
    with _corrida_lock:
        return dict(_corrida_estado)


@app.get("/api/corrida/estado")
def corrida_estado() -> dict[str, Any]:
    with _corrida_lock:
        return dict(_corrida_estado)  # copia, nunca la referencia viva


class PedidoMover(BaseModel):
    ruta: str
    persona: str


@app.post("/api/mover-foto")
def mover_foto(p: PedidoMover) -> dict[str, Any]:
    """Mueve DE VERDAD una foto a la carpeta de otra persona (rename en data/)."""
    origen = _dentro(DATA_DIR, p.ruta)
    persona = _validar_persona(p.persona)
    if origen.suffix.lower() not in EXT_IMG:
        raise HTTPException(415, f"no es una imagen: {origen.name}")
    if not origen.is_file():
        raise HTTPException(404, f"no existe: {p.ruta}")
    carpeta = _dentro(DATA_DIR, persona)
    destino = carpeta / origen.name
    data = DATA_DIR.resolve()
    if destino == origen:
        # Un no-op explicito es un resultado valido, no un error.
        return {"movido": False, "motivo": "ya esta en esa persona", "de": p.ruta, "a": p.ruta}
    if destino.exists():
        # Mejor fallar explicito que perder una foto porque dos personas usaban
        # el mismo nombre de archivo.
        raise HTTPException(409, f"ya existe {persona}/{origen.name}: renombra una de las dos primero")
    carpeta.mkdir(exist_ok=True)
    origen.rename(destino)
    return {"movido": True, "de": p.ruta, "a": destino.relative_to(data).as_posix()}


@app.post("/api/subir-fotos")
async def subir_fotos(persona: str = Form(...), archivos: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Arrastrar fotos -> data/<persona>/. En colision se agrega _2, _3...: es
    un dropbox de subida, no un rename explicito — preservar las tres fotos
    que arrastraste importa mas que el nombre exacto de cada una."""
    persona = _validar_persona(persona)
    # Un filename multipart malicioso se reduce a su basename.
    nombres = [Path(a.filename or "").name for a in archivos]
    for n in nombres:
        if Path(n).suffix.lower() not in EXT_IMG:
            raise HTTPException(415, f"no es una imagen: {n!r}")
    carpeta = _dentro(DATA_DIR, persona)
    carpeta.mkdir(parents=True, exist_ok=True)
    data = DATA_DIR.resolve()
    guardadas = []
    for archivo, nombre in zip(archivos, nombres):
        destino = carpeta / nombre
        k = 2
        while destino.exists():
            destino = carpeta / f"{Path(nombre).stem}_{k}{Path(nombre).suffix}"
            k += 1
        destino.write_bytes(await archivo.read())
        guardadas.append(destino.relative_to(data).as_posix())
    return {"persona": persona, "guardadas": guardadas}


# =============================================================================
# Run / Corpus
# =============================================================================

def _corpus_publico(fila: dict[str, Any]) -> dict[str, Any]:
    return {**fila, "existe": os.path.isdir(fila["ruta"])}


@app.get("/api/corpus/registrados")
def corpus_registrados() -> dict[str, Any]:
    with HistorialStore() as h:
        return {"corpus": [_corpus_publico(c) for c in h.corpus_registrados()]}


class PedidoRegistrar(BaseModel):
    nombre: str
    ruta: str


@app.post("/api/corpus/registrar")
def registrar_corpus(p: PedidoRegistrar) -> dict[str, Any]:
    nombre = p.nombre.strip()
    if not nombre:
        raise HTTPException(400, "el nombre no puede ir vacio")
    # expanduser() y no resolve(): asi la ruta queda en la MISMA forma en que
    # descubrir_corpus() arma source_path (via os.scandir sobre esta raiz
    # literal), que es justo contra lo que despues hace prefix-match
    # cobertura(). Un resolve() aqui podria diferir en mayusculas/symlinks y
    # romper ese match en silencio.
    ruta = Path(p.ruta.strip()).expanduser()
    if not p.ruta.strip() or not ruta.is_dir():
        raise HTTPException(400, f"no existe la carpeta {p.ruta!r}")
    with HistorialStore() as h:
        try:
            cid = h.registrar_corpus(nombre, ruta)
        except CorpusDuplicado as e:
            raise HTTPException(409, str(e)) from e
        return _corpus_publico(h.corpus_por_id(cid))


class PedidoRenombrar(BaseModel):
    nombre: str


@app.post("/api/corpus/{corpus_id}/renombrar")
def renombrar_corpus(corpus_id: int, p: PedidoRenombrar) -> dict[str, Any]:
    nombre = p.nombre.strip()
    if not nombre:
        raise HTTPException(400, "el nombre no puede ir vacio")
    with HistorialStore() as h:
        if not h.renombrar_corpus(corpus_id, nombre):
            raise HTTPException(404, f"no existe el corpus registrado {corpus_id}")
        return _corpus_publico(h.corpus_por_id(corpus_id))


@app.post("/api/corpus/{corpus_id}/olvidar")
def olvidar_corpus(corpus_id: int) -> dict[str, Any]:
    """Lo quita del registro. NO borra lo indexado: volver a registrar la misma
    ruta recupera cobertura e historial intactos."""
    with HistorialStore() as h:
        if not h.olvidar_corpus(corpus_id):
            raise HTTPException(404, f"no existe el corpus registrado {corpus_id}")
    return {"olvidado": True, "id": corpus_id}


@app.get("/api/corpus/resumen")
def corpus_resumen(corpus_id: int) -> dict[str, Any]:
    """Conteo barato de carpetas. os.scandir, no Path.iterdir()+is_dir():
    is_dir() hace un stat POR CARPETA, mientras que scandir trae el tipo en la
    propia entrada del directorio. Con un corpus de ~47 mil carpetas esto era
    5.5s; con scandir, 0.225s."""
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h)
    if not raiz.is_dir():
        return {"existe": False, "corpus_dir": str(raiz), "n_carpetas": 0}
    with os.scandir(raiz) as it:
        n = sum(1 for e in it if e.is_dir() and not e.name.startswith("."))
    return {"existe": True, "corpus_dir": str(raiz), "n_carpetas": n}


@app.get("/api/corpus/foto")
def corpus_foto(corpus_id: int, ruta: str) -> FileResponse:
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h)
    return _servir_imagen(_dentro(raiz, ruta))  # defensa en profundidad


# -----------------------------------------------------------------------------
# Job B — indexado de corpus. Mismo patron que la corrida, dict mas rico.
# -----------------------------------------------------------------------------
_indexar_lock = threading.Lock()
_indexar_estado: dict[str, Any] = {
    "en_curso": False, "etapa": "",
    # Para que el front pueda decir «indexando ‹nombre›» aunque el usuario
    # haya cambiado mientras tanto el corpus activo en el selector.
    "corpus_id": None, "corpus_nombre": None,
    "actual": 0, "total": 0, "archivo": "",
    # Desglose del avance: sin esto, el contador corriendo de 1 a 85k se ve
    # igual esté saltando cache o extrayendo de verdad. Y de lo nuevo, cuanto
    # salio con rostro y cuanto no.
    "en_cache": 0, "nuevas": 0, "nuevas_ok": 0, "nuevas_fallidas": 0,
    "resultado": None, "error": None,
}

# Indexar y buscar compiten por el mismo CPU (ambos usan el modelo de
# reconocimiento). "set" = indexar puede avanzar; "clear" = pausado. Arranca
# en "set" (nada que pausar todavia). /api/corpus/buscar lo limpia antes de
# trabajar y lo repone al terminar, para que una busqueda dispare una pausa
# en vez de quedarse muerta de hambre esperando su turno de CPU.
_permiso_indexar = threading.Event()
_permiso_indexar.set()

# "set" = alguien pidio detener la indexacion en curso. Se limpia al arrancar
# cada job nuevo (si no, un stop viejo mataria la siguiente corrida antes de
# que empiece). OJO: polaridad INVERSA a _permiso_indexar, y es correcto.
_cancelar_indexar = threading.Event()


class PedidoIndexar(BaseModel):
    corpus_id: int
    limite_carpetas: int | None = None
    limite_por_carpeta: int | None = None
    device: str = Field("cpu", pattern="^(cuda|cpu)$")
    face_policy: str = Field("strict", pattern="^(strict|largest)$")


@app.post("/api/corpus/indexar")
def indexar(p: PedidoIndexar) -> dict[str, Any]:
    with HistorialStore() as h:
        raiz = _resolver_corpus(p.corpus_id, h)  # 404 SINCRONO, no perdido en el hilo
        nombre = h.corpus_por_id(p.corpus_id)["nombre"]
    if not raiz.is_dir():
        raise HTTPException(404, f"la carpeta del corpus ya no existe: {raiz}")

    with _indexar_lock:
        if _indexar_estado["en_curso"]:
            raise HTTPException(409, "ya hay una indexacion en curso")
        _cancelar_indexar.clear()
        _indexar_estado.update(en_curso=True, etapa="cargando_modelo", corpus_id=p.corpus_id,
                               corpus_nombre=nombre, actual=0, total=0, archivo="", en_cache=0,
                               nuevas=0, nuevas_ok=0, nuevas_fallidas=0, resultado=None, error=None)

    def progreso(e: dict[str, Any]) -> None:  # <- recibe UN dict, no 4 args como la corrida
        with _indexar_lock:
            _indexar_estado.update(e)

    def trabajo() -> None:
        # El try envuelve TODO, incluido abrir el historial. Cuando el `with
        # HistorialStore()` quedaba fuera, un fallo al abrirlo (p.ej. "database
        # is locked") mataba el hilo sin pasar por el finally: en_curso se
        # quedaba en true para siempre, la pantalla decia "Cargando el
        # modelo…" indefinidamente y el candado rechazaba cualquier corrida
        # nueva con 409. Un error al arrancar tiene que verse como un error,
        # no como un trabajo eterno.
        try:
            from facid.busqueda import indexar_corpus

            # El historial se abre DENTRO del hilo: sqlite3 no comparte
            # conexiones entre hilos, y esta es la unica que escribe corridas.
            with HistorialStore() as hist:
                cid = hist.iniciar_corrida("indexado", raiz, limite_carpetas=p.limite_carpetas,
                                           limite_por_carpeta=p.limite_por_carpeta, corpus_id=p.corpus_id)
                try:
                    rt = _runtime(p.device)
                    r = indexar_corpus(raiz, rt, limite_carpetas=p.limite_carpetas,
                                       limite_por_carpeta=p.limite_por_carpeta, face_policy=p.face_policy,
                                       on_progreso=progreso, pausable=_permiso_indexar,
                                       cancelable=_cancelar_indexar)
                except Exception as e:
                    hist.terminar_corrida(cid, error=f"{type(e).__name__}: {e}")
                    raise
                hist.terminar_corrida(cid, r)
            with _indexar_lock:
                _indexar_estado.update(etapa="detenido" if r["detenido"] else "terminado", resultado=r)
        except Exception as e:  # noqa: BLE001
            with _indexar_lock:
                _indexar_estado.update(etapa="error", error=f"{type(e).__name__}: {e}")
        finally:
            with _indexar_lock:
                _indexar_estado["en_curso"] = False

    threading.Thread(target=trabajo, daemon=True, name="facid-indexar").start()
    with _indexar_lock:
        return dict(_indexar_estado)


@app.get("/api/corpus/indexar/estado")
def indexar_estado() -> dict[str, Any]:
    with _indexar_lock:
        return dict(_indexar_estado)


@app.post("/api/corpus/indexar/detener")
def indexar_detener() -> dict[str, Any]:
    with _indexar_lock:
        if not _indexar_estado["en_curso"]:
            raise HTTPException(409, "no hay ninguna indexacion en curso")
        _cancelar_indexar.set()
        return dict(_indexar_estado)


class PedidoBuscar(BaseModel):
    corpus_id: int
    persona: str
    fotos: list[str] | None = None  # rutas relativas a data/; default: todas las de la persona
    umbral: float | None = None
    top_n: int = Field(15, ge=1, le=200)
    device: str = Field("cpu", pattern="^(cuda|cpu)$")
    face_policy: str = Field("strict", pattern="^(strict|largest)$")


@app.post("/api/corpus/buscar")
def buscar_en_corpus(p: PedidoBuscar) -> dict[str, Any]:
    """SINCRONO: compara contra lo ya indexado. Solo extrae las pocas fotos de
    referencia; nada del corpus que no se haya indexado antes."""
    persona = _validar_persona(p.persona)
    with HistorialStore() as h:
        raiz = _resolver_corpus(p.corpus_id, h)
    if p.fotos:
        consultas = [_dentro(DATA_DIR, f) for f in p.fotos]
    else:
        consultas = descubrir_personas(DATA_DIR).get(persona, [])
    consultas = [c for c in consultas if c.is_file()]
    if not consultas:
        raise HTTPException(400, f"no hay fotos de referencia de {persona!r} en data/")

    from facid.busqueda import buscar

    _permiso_indexar.clear()
    try:
        rt = _runtime(p.device)
        res = buscar(consultas, raiz, rt, face_policy=p.face_policy, top_n=p.top_n)
    finally:
        # Se repone SIEMPRE, exito o error, para no dejar la indexacion pausada
        # para siempre si esto revienta.
        _permiso_indexar.set()

    data = DATA_DIR.resolve()
    for q in res["consultas"]:
        q["ruta"] = _a_ruta_de(data, q["ruta"])
    with HistorialStore() as h:
        bid = h.guardar_busqueda(persona, raiz, p.umbral, res, corpus_id=p.corpus_id)
        guardada = h.busqueda(bid)
    return {**res, "id": bid, "persona": persona, "umbral": p.umbral, "corpus_id": p.corpus_id,
            "creada_en": guardada["creada_en"] if guardada else None}


@app.get("/api/corpus/cobertura")
def cobertura(corpus_id: int) -> dict[str, Any]:
    """De SQLite, no del disco: responde al instante aunque haya una indexacion corriendo."""
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h)
        return {**h.cobertura(raiz), "corpus_id": corpus_id}


@app.get("/api/corpus/fotos")
def corpus_fotos(
    corpus_id: int,
    estado: str = Query("todas", pattern="^(todas|con_rostro|sin_rostro)$"),
    persona: str | None = None,
    solo_con_margen: bool = False,
    offset: int = Query(0, ge=0),
    limite: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    if persona:
        _validar_persona(persona)
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h)
        pag = h.fotos_corpus(raiz, estado=estado, persona=persona or None, solo_con_margen=solo_con_margen,
                             offset=offset, limite=limite)
    fotos = []
    for f in pag["fotos"]:
        ruta = _a_ruta_de(raiz, f.pop("source_path"))
        if ruta is None:
            continue  # ya no cae dentro del corpus: se omite
        partes = ruta.split("/")
        fotos.append({**f, "ruta": ruta, "persona": partes[0], "archivo": partes[-1]})
    return {**pag, "fotos": fotos}


@app.get("/api/corpus/personas")
def corpus_personas(corpus_id: int) -> dict[str, Any]:
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h)
        return {"corpus_id": corpus_id, "personas": h.personas_corpus(raiz)}


@app.get("/api/busquedas")
def busquedas(limite: int = Query(20, ge=1, le=200), corpus_id: int | None = None) -> dict[str, Any]:
    """Historial. Filtra por corpus_dir EXACTO, no por corpus_id: las filas
    anteriores al registro tienen corpus_id NULL pero si corpus_dir."""
    with HistorialStore() as h:
        raiz = _resolver_corpus(corpus_id, h) if corpus_id is not None else None
        return {"busquedas": h.busquedas(limite, raiz)}


@app.get("/api/busquedas/{busqueda_id}")
def busqueda(busqueda_id: int) -> dict[str, Any]:
    """Relee del SQLite con la MISMA FORMA que buscar(), para que el front pinte
    un historial y una busqueda recien hecha con el mismo codigo."""
    with HistorialStore() as h:
        b = h.busqueda(busqueda_id)
    if b is None:
        raise HTTPException(404, f"no existe la busqueda {busqueda_id}")
    return b


@app.post("/api/busquedas/{busqueda_id}/borrar")
def borrar_busqueda(busqueda_id: int) -> dict[str, Any]:
    with HistorialStore() as h:
        if not h.borrar_busqueda(busqueda_id):
            raise HTTPException(404, f"no existe la busqueda {busqueda_id}")
    return {"borrada": True, "id": busqueda_id}
