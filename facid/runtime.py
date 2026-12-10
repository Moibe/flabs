"""Carga del modelo y verificación del provider REAL.

El fallo que este módulo existe para detectar: pedir GPU, que la sesión se
cree sin error, y que onnxruntime corra en CPU en silencio. Pasa con hardware
nuevo (Blackwell / sm_120 con un onnxruntime-gpu < 1.22 o CUDA < 12.8: el
provider CUDA carga pero no tiene kernels), con `onnxruntime` y
`onnxruntime-gpu` instalados a la vez, o con libs de CUDA que no se encuentran.

Por eso NO se confía en `onnxruntime.get_available_providers()` — eso dice qué
está COMPILADO, no qué corre. Se interroga la sesión ONNX ya construida de
cada modelo.

Caer a CPU arruina el tiempo de corrida, NO la validez de la calibración (los
embeddings difieren ~1e-6 por orden de reducción en float32). Pero si se pidió
GPU, el usuario tiene que enterarse.
"""

from __future__ import annotations

import importlib.metadata
import platform
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from facid import __version__
from facid.config import ALLOWED_MODULES, DET_SIZE, MODEL_PACK, MODEL_ROOT
from facid.util import sha256_file


class ProviderError(RuntimeError):
    """Se pidió GPU y el modelo quedó corriendo en CPU (o no hay CUDA)."""


def preload_cuda_libs() -> list[str]:
    """Carga las .so de las ruedas `nvidia-*` (pip) ANTES de importar onnxruntime.

    Solo Linux. Así no hace falta exportar LD_LIBRARY_PATH cuando CUDA/cuDNN
    se instalaron como ruedas pip (setup.sh --cuda-pip).

    cublasLt antes que cublas, cublas antes que cudnn: si se cargan al revés
    el primer intento falla por símbolos sin resolver. Y aun en orden, una .so
    puede depender de otra que aún no se ha cargado: por eso 3 pasadas.
    """
    if not sys.platform.startswith("linux"):
        return []
    import ctypes
    import site

    raices: list[Path] = []
    for sp in [*site.getsitepackages(), site.getusersitepackages()]:
        nv = Path(sp) / "nvidia"
        if nv.is_dir():
            raices.extend(sorted(p for p in nv.glob("*/lib") if p.is_dir()))
    candidatos = [p for d in raices for p in sorted(d.glob("lib*.so*"))]
    if not candidatos:
        return []

    prioridad = ("cublasLt", "cublas", "cudart", "cufft", "curand", "cusparse", "cusolver", "cudnn")

    def rango(p: Path) -> int:
        for i, nombre in enumerate(prioridad):
            if p.name.startswith(f"lib{nombre}"):
                return i
        return len(prioridad)

    pendientes = sorted(candidatos, key=lambda p: (rango(p), p.name))
    cargadas: list[str] = []
    for _ in range(3):
        fallidas = []
        for p in pendientes:
            try:
                ctypes.CDLL(str(p), mode=ctypes.RTLD_GLOBAL)
                cargadas.append(p.name)
            except OSError:
                fallidas.append(p)
        pendientes = fallidas
        if not pendientes:
            break
    return cargadas


def _onnxruntime_package_name() -> str:
    """`onnxruntime` y `onnxruntime-gpu` importan los DOS como `onnxruntime`.

    Recorre las distribuciones instaladas para saber cuál es, y para detectar
    el caso patológico de tenerlos los dos en el mismo venv.
    """
    nombres = set()
    for dist in importlib.metadata.distributions():
        nombre = (dist.metadata.get("Name") or "").lower().replace("_", "-")
        if nombre.startswith("onnxruntime"):
            nombres.add(nombre)
    if {"onnxruntime", "onnxruntime-gpu"} <= nombres:
        return "AMBOS (onnxruntime + onnxruntime-gpu): cual gana depende del orden de instalacion"
    if "onnxruntime-gpu" in nombres:
        return "onnxruntime-gpu"
    if "onnxruntime" in nombres:
        return "onnxruntime"
    return ", ".join(sorted(nombres)) or "desconocido"


def _version(dist: str) -> str | None:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


@dataclass
class EnvFingerprint:
    """Todo lo que puede afectar la reproducibilidad de un embedding."""

    facid_version: str
    python_version: str
    platform: str
    numpy_version: str | None
    insightface_version: str | None
    onnxruntime_version: str | None
    onnxruntime_paquete: str
    providers_compilados: list[str]
    providers_pedidos: list[str]
    providers_activos: dict[str, list[str]]
    provider_activo: str
    device: str
    model_pack: str
    model_dir: str
    modelos: dict[str, str] = field(default_factory=dict)  # archivo .onnx -> sha256
    det_size: list[int] = field(default_factory=lambda: list(DET_SIZE))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FaceRuntime:
    app: Any
    fingerprint: EnvFingerprint

    def _archivo(self, task: str) -> str | None:
        modelo = getattr(self.app, "models", {}).get(task)
        archivo = getattr(modelo, "model_file", None)
        return Path(archivo).name if archivo else None

    @property
    def model_pack(self) -> str:
        return self.fingerprint.model_pack

    @property
    def det_size(self) -> tuple[int, int]:
        return tuple(self.fingerprint.det_size)  # type: ignore[return-value]

    @property
    def rec_model_file(self) -> str | None:
        return self._archivo("recognition")

    @property
    def rec_model_sha256(self) -> str | None:
        return self.fingerprint.modelos.get(self.rec_model_file or "")

    @property
    def det_model_file(self) -> str | None:
        return self._archivo("detection")

    @property
    def det_model_sha256(self) -> str | None:
        return self.fingerprint.modelos.get(self.det_model_file or "")

    @property
    def provider_activo(self) -> str:
        return self.fingerprint.provider_activo

    @property
    def insightface_version(self) -> str | None:
        return self.fingerprint.insightface_version

    @property
    def onnxruntime_version(self) -> str | None:
        return self.fingerprint.onnxruntime_version


def load_runtime(device: str = "cuda", require_gpu: bool | None = None, verbose: bool = True) -> FaceRuntime:
    """Carga el pack y verifica en qué provider quedó REALMENTE cada modelo.

    `require_gpu` (default: True si device == "cuda"): si se pidió GPU y algún
    modelo quedó en CPU, truena con ProviderError en vez de seguir lento sin
    avisar. `--allow-cpu-fallback` en la CLI lo pone en False.
    """
    if device not in ("cuda", "cpu"):
        raise ValueError(f"device invalido: {device!r} (cuda | cpu)")
    if require_gpu is None:
        require_gpu = device == "cuda"

    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    precargadas = preload_cuda_libs() if device == "cuda" else []
    if precargadas:
        log(f"[runtime] libs CUDA precargadas desde ruedas pip: {len(precargadas)}")

    import onnxruntime as ort
    from insightface.app import FaceAnalysis

    compilados = list(ort.get_available_providers())
    if device == "cuda":
        pedidos = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        if "CUDAExecutionProvider" not in compilados:
            msg = (
                f"Se pidio CUDA pero este onnxruntime ({_onnxruntime_package_name()}) no lo trae "
                f"compilado: {compilados}. Instala onnxruntime-gpu (y desinstala onnxruntime), "
                "o corre con --device cpu a sabiendas."
            )
            if require_gpu:
                raise ProviderError(msg)
            log(f"[runtime] AVISO: {msg}")
    else:
        pedidos = ["CPUExecutionProvider"]

    model_dir = Path(MODEL_ROOT) / "models" / MODEL_PACK
    log(f"[runtime] cargando {MODEL_PACK} desde {model_dir} ({device})...")
    app = FaceAnalysis(
        name=MODEL_PACK,
        root=str(MODEL_ROOT),
        allowed_modules=list(ALLOWED_MODULES),
        providers=pedidos,
    )
    app.prepare(ctx_id=0 if device == "cuda" else -1, det_size=DET_SIZE)

    # El chequeo que importa: la sesion YA construida, modelo por modelo.
    activos: dict[str, list[str]] = {}
    for taskname, modelo in app.models.items():
        sess = getattr(modelo, "session", None)
        if sess is not None:
            activos[taskname] = list(sess.get_providers())

    principal = (activos.get("recognition") or activos.get("detection") or ["?"])[0]
    if device == "cuda":
        en_cpu = [t for t, provs in activos.items() if not provs or provs[0] != "CUDAExecutionProvider"]
        if en_cpu:
            msg = (
                f"Se pidio GPU y {en_cpu} quedaron en {[activos[t][:1] for t in en_cpu]}. "
                "Caer a CPU arruina el tiempo de corrida, NO la validez de la calibracion; "
                "pero si esperabas GPU, el setup no quedo bien."
            )
            if require_gpu:
                raise ProviderError(msg)
            log(f"[runtime] AVISO: {msg}")

    # La etiqueta del pack puede mentir, el hash no: se hashean TODOS los .onnx.
    modelos = {p.name: sha256_file(p) for p in sorted(model_dir.glob("*.onnx"))}

    fp = EnvFingerprint(
        facid_version=__version__,
        python_version=platform.python_version(),
        platform=platform.platform(),
        numpy_version=_version("numpy"),
        insightface_version=_version("insightface"),
        onnxruntime_version=getattr(ort, "__version__", None),
        onnxruntime_paquete=_onnxruntime_package_name(),
        providers_compilados=compilados,
        providers_pedidos=pedidos,
        providers_activos=activos,
        provider_activo=principal,
        device=device,
        model_pack=MODEL_PACK,
        model_dir=str(model_dir),
        modelos=modelos,
        det_size=list(DET_SIZE),
    )
    rt = FaceRuntime(app=app, fingerprint=fp)
    log(f"[runtime] provider activo: {principal}  (por modelo: {activos})")
    return rt
