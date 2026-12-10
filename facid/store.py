"""Persistencia de embeddings: un .npy por embedding + índice SQLite.

La llave de caché es

    UNIQUE (image_sha256, model_pack, rec_model_sha256, det_size)

Todo lo que cambia el embedding entra en la llave: cambiar el modelo o el
det_size invalida lo guardado, a propósito.

Lo que deliberadamente NO entra:

- el **provider** (CUDA/CPU). El provider no invalida la cache (cambiar de
  device por una diferencia de 1e-6 seria peor), asi que un set mezclado es
  posible sin que nada avise. Por eso el provider viaja al CSV
  (provider_a/provider_b) y calibrate avisa si el set salio mezclado.
- la **face_policy**. Se filtra DESPUÉS del lookup: un embedding guardado con
  face_selection="unico" vale bajo cualquier política, pero uno guardado como
  "mayor_area_de_N" sólo vale si hoy también corres con `largest` — bajo
  `strict` esa imagen DEBE volver a fallar.

El vector no vive en la base: un BLOB de 2 KB por fila volvería lentas las
consultas de conteo, que son las frecuentes. La fila guarda `npy_path`.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from facid import __version__
from facid.config import DEFAULT_FACE_POLICY, EMBEDDINGS_DIR, INDEX_DB
from facid.errors import ErrorCode, FacePolicy
from facid.util import sha256_file, utc_now_iso

# Fallos donde el resultado NO depende de face_policy: cero rostros o un
# archivo corrupto siguen siendo lo mismo sin importar que politica este
# activa. MULTIPLE_FACES SI depende: bajo 'strict' falla, bajo 'largest' el
# mismo archivo podria tener exito.
_FALLOS_INDEPENDIENTES_DE_POLICY = (ErrorCode.NO_FACE, ErrorCode.UNREADABLE_IMAGE)

# 50 y no 500: entre commits la transaccion de escritura queda ABIERTA. Con
# lotes grandes eso son varios segundos de lock por lote.
LOTE_COMMIT = 50

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS embeddings (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    image_sha256        TEXT    NOT NULL,
    source_path         TEXT    NOT NULL,
    npy_path            TEXT    NOT NULL,
    embedding_dim       INTEGER NOT NULL,
    det_score           REAL    NOT NULL,
    bbox_x              REAL, bbox_y REAL, bbox_w REAL, bbox_h REAL,
    n_faces_detected    INTEGER NOT NULL,
    face_policy         TEXT    NOT NULL,
    face_selection      TEXT    NOT NULL,
    all_det_scores      TEXT,
    exif_applied        INTEGER,
    model_pack          TEXT    NOT NULL,
    rec_model_file      TEXT,
    rec_model_sha256    TEXT    NOT NULL,
    det_model_file      TEXT,
    det_model_sha256    TEXT,
    det_size            TEXT    NOT NULL,
    provider            TEXT    NOT NULL,
    insightface_version TEXT,
    onnxruntime_version TEXT,
    facid_version       TEXT,
    created_at          TEXT    NOT NULL,
    margen_agregado     REAL,
    UNIQUE (image_sha256, model_pack, rec_model_sha256, det_size)
);
CREATE INDEX IF NOT EXISTS ix_emb_sha ON embeddings (image_sha256);

CREATE TABLE IF NOT EXISTS fallos (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    image_sha256        TEXT,
    source_path         TEXT    NOT NULL,
    error               TEXT    NOT NULL,
    error_message       TEXT,
    n_faces_detected    INTEGER,
    all_det_scores      TEXT,
    face_policy         TEXT,
    model_pack          TEXT,
    det_size            TEXT,
    created_at          TEXT    NOT NULL,
    rec_model_sha256    TEXT
);
CREATE INDEX IF NOT EXISTS ix_fallos_sha ON fallos (image_sha256);

CREATE TABLE IF NOT EXISTS stat_cache (
    source_path TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    sha256      TEXT    NOT NULL
);
"""


def activar_wal(conn: sqlite3.Connection) -> None:
    """WAL + synchronous=NORMAL. La usan EmbeddingStore e HistorialStore.

    En el journal por defecto, una escritura abierta bloquea CUALQUIER
    lectura. Con una indexacion de horas escribiendo casi sin pausa — ademas
    por lotes, que mantiene la transaccion abierta a proposito — eso dejaba al
    API entero devolviendo "database is locked" en /cobertura y en el
    explorador. En WAL, lectores y escritor no se estorban.

    Es una propiedad del ARCHIVO, no de la conexion: basta con que alguien lo
    ponga una vez.

    synchronous=NORMAL: con WAL sigue siendo seguro ante caidas de la
    aplicacion, y evita un fsync por commit. Con lotes de miles de fotos ese
    fsync domina el tiempo.
    """
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")


def conectar(db_path: str | Path) -> sqlite3.Connection:
    # timeout=30: ya no hay un solo escritor (CLI indexando + API buscando +
    # historial). Sin esto, cualquiera de los dos revienta al instante con
    # "database is locked" en vez de esperar su turno.
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    activar_wal(conn)
    return conn


def asegurar_columna(conn: sqlite3.Connection, tabla: str, columna: str, tipo: str) -> bool:
    """Migración idempotente: agrega la columna si falta. True si la agregó.

    Las filas viejas quedan en NULL, que es honesto: de esas no sabemos el
    valor porque se escribieron antes de que existiera la columna.
    """
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tabla})")}
    if columna in cols:
        return False
    conn.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")
    return True


def det_size_str(det_size) -> str:
    w, h = det_size
    return f"{int(w)}x{int(h)}"


class EmbeddingStore:
    """Responde '¿ya tengo el embedding de esta imagen, con este modelo?'."""

    def __init__(self, db_path: str | Path = INDEX_DB, emb_dir: str | Path = EMBEDDINGS_DIR):
        self.db_path = Path(db_path)
        self.emb_dir = Path(emb_dir)
        self.emb_dir.mkdir(parents=True, exist_ok=True)
        self.conn = conectar(self.db_path)
        self.conn.executescript(_ESQUEMA)
        # Migraciones de bases creadas antes de que existieran estas columnas.
        asegurar_columna(self.conn, "embeddings", "margen_agregado", "REAL")
        asegurar_columna(self.conn, "fallos", "rec_model_sha256", "TEXT")
        self.conn.commit()
        self._sin_commit = 0

    # --- ciclo de vida -------------------------------------------------------

    def __enter__(self) -> "EmbeddingStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def commit(self) -> None:
        self.conn.commit()
        self._sin_commit = 0

    def close(self) -> None:
        try:
            self.conn.commit()
        finally:
            self.conn.close()

    def _escribio(self) -> None:
        self._sin_commit += 1
        if self._sin_commit >= LOTE_COMMIT:
            self.commit()

    # --- stat cache ----------------------------------------------------------

    def sha_de(self, ruta: Path) -> str:
        """sha256 de la imagen, sin releerla si (tamaño, mtime) no cambiaron.

        Recorrer un corpus grande ya indexado costaba leer y hashear CADA
        archivo solo para descubrir que ya estaba en cache — decenas de miles
        de lecturas completas de disco por corrida. Un stat() cuesta
        microsegundos y responde lo mismo en la practica.
        """
        ruta = Path(ruta)
        st = ruta.stat()
        clave = str(ruta)
        fila = self.conn.execute(
            "SELECT size, mtime_ns, sha256 FROM stat_cache WHERE source_path = ?", (clave,)
        ).fetchone()
        if fila is not None and fila["size"] == st.st_size and fila["mtime_ns"] == st.st_mtime_ns:
            return fila["sha256"]
        sha = sha256_file(ruta)
        self.conn.execute(
            "INSERT OR REPLACE INTO stat_cache (source_path, size, mtime_ns, sha256) VALUES (?, ?, ?, ?)",
            (clave, st.st_size, st.st_mtime_ns, sha),
        )
        self._escribio()
        return sha

    # --- lectura -------------------------------------------------------------

    def buscar(
        self, image_sha256: str, model_pack: str, rec_model_sha256: str, det_size, face_policy: str
    ) -> sqlite3.Row | None:
        fila = self.conn.execute(
            "SELECT * FROM embeddings WHERE image_sha256 = ? AND model_pack = ? "
            "AND rec_model_sha256 = ? AND det_size = ?",
            (image_sha256, model_pack, rec_model_sha256, _ds(det_size)),
        ).fetchone()
        if fila is None:
            return None
        # Filtro post-lookup por politica (ver docstring del modulo).
        if face_policy == FacePolicy.STRICT and fila["face_selection"] != "unico":
            return None
        if not Path(fila["npy_path"]).is_file():
            return None  # alguien borro out/embeddings: se re-extrae y se reescribe
        return fila

    def buscar_fallo(
        self, image_sha256: str, model_pack: str, rec_model_sha256: str, det_size, face_policy: str
    ) -> sqlite3.Row | None:
        """Un fallo ya conocido para esta imagen con este modelo, si aplica a la política.

        Evita volver a correr el detector (y sus dos reintentos con margen)
        sobre imagenes que ya se sabe que fallan: en un corpus de 100k fotos
        es la diferencia entre horas y minutos al reindexar.
        """
        marcas = ",".join("?" for _ in _FALLOS_INDEPENDIENTES_DE_POLICY)
        return self.conn.execute(
            "SELECT * FROM fallos WHERE image_sha256 = ? AND model_pack = ? "
            "AND rec_model_sha256 = ? AND det_size = ? "
            f"AND (error IN ({marcas}) OR face_policy = ?) "
            "ORDER BY id DESC LIMIT 1",
            (image_sha256, model_pack, rec_model_sha256, _ds(det_size), *_FALLOS_INDEPENDIENTES_DE_POLICY, face_policy),
        ).fetchone()

    def cargar_embedding(self, fila: sqlite3.Row) -> np.ndarray:
        return np.load(fila["npy_path"]).astype(np.float32)

    # --- escritura -----------------------------------------------------------

    def _npy_para(self, sha: str, rec_sha: str, det: str) -> Path:
        # Subcarpeta por los 2 primeros hex: cientos de miles de archivos en
        # un solo directorio vuelven lento cualquier listado.
        return self.emb_dir / sha[:2] / f"{sha}_{rec_sha[:12]}_{det}.npy"

    def guardar(self, resultado: dict[str, Any], runtime, face_policy: str) -> Path:
        emb = resultado["embedding"]
        if emb is None:
            raise ValueError("guardar() requiere un resultado con embedding; usa registrar_fallo()")
        det = det_size_str(runtime.det_size)
        npy = self._npy_para(resultado["image_sha256"], runtime.rec_model_sha256, det)
        npy.parent.mkdir(parents=True, exist_ok=True)
        np.save(npy, np.asarray(emb, dtype=np.float32))
        bbox = resultado.get("bbox") or [None, None, None, None]
        exif = resultado.get("exif_orientation_applied")
        self.conn.execute(
            """INSERT OR REPLACE INTO embeddings (
                image_sha256, source_path, npy_path, embedding_dim, det_score,
                bbox_x, bbox_y, bbox_w, bbox_h, n_faces_detected, face_policy,
                face_selection, all_det_scores, exif_applied, model_pack,
                rec_model_file, rec_model_sha256, det_model_file, det_model_sha256,
                det_size, provider, insightface_version, onnxruntime_version,
                facid_version, created_at, margen_agregado
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                resultado["image_sha256"],
                resultado["source_path"],
                str(npy),
                int(np.asarray(emb).size),
                float(resultado["det_score"]),
                *bbox,
                int(resultado["n_faces_detected"]),
                face_policy,
                resultado["face_selection"],
                json.dumps(resultado.get("all_det_scores")),
                None if exif is None else int(bool(exif)),
                runtime.model_pack,
                runtime.rec_model_file,
                runtime.rec_model_sha256,
                runtime.det_model_file,
                runtime.det_model_sha256,
                det,
                runtime.provider_activo,
                getattr(runtime, "insightface_version", None),
                getattr(runtime, "onnxruntime_version", None),
                __version__,
                utc_now_iso(),
                float(resultado.get("margen_agregado") or 0.0),
            ),
        )
        self._escribio()
        return npy

    def registrar_fallo(self, resultado: dict[str, Any], runtime, face_policy: str) -> None:
        if not resultado.get("image_sha256"):
            return  # FILE_NOT_FOUND: sin contenido no hay llave de cache
        det = det_size_str(runtime.det_size)
        # Un fallo vigente por (imagen, modelo, politica): el ultimo manda.
        self.conn.execute(
            "DELETE FROM fallos WHERE image_sha256 = ? AND model_pack = ? AND det_size = ? "
            "AND rec_model_sha256 IS ? AND face_policy = ?",
            (resultado["image_sha256"], runtime.model_pack, det, runtime.rec_model_sha256, face_policy),
        )
        self.conn.execute(
            """INSERT INTO fallos (image_sha256, source_path, error, error_message,
                n_faces_detected, all_det_scores, face_policy, model_pack, det_size,
                created_at, rec_model_sha256)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                resultado["image_sha256"],
                resultado["source_path"],
                resultado["error"],
                resultado.get("error_message"),
                resultado.get("n_faces_detected"),
                json.dumps(resultado.get("all_det_scores")),
                face_policy,
                runtime.model_pack,
                det,
                utc_now_iso(),
                runtime.rec_model_sha256,
            ),
        )
        self._escribio()

    # --- el camino de todos: cache o extraccion -------------------------------

    def obtener(
        self,
        ruta: str | Path,
        runtime,
        *,
        face_policy: str = DEFAULT_FACE_POLICY,
        force: bool = False,
        reintentar_con_margen: bool = True,
    ) -> dict[str, Any]:
        """Resultado con la forma de extract_embedding, de cache si se puede.

        Agrega dos claves: `origen` ("cache" | "cache_fallo" | "nueva") y
        `provider` (el que calculó ESE embedding, que puede no ser el de hoy).
        """
        from facid.extract import extract_embedding  # cv2 solo cuando hace falta

        ruta = Path(ruta)
        if ruta.is_file() and not force:
            sha = self.sha_de(ruta)
            llave = (sha, runtime.model_pack, runtime.rec_model_sha256, runtime.det_size)
            fila = self.buscar(*llave, face_policy)
            if fila is not None:
                return self._desde_fila(fila, ruta)
            fallo = self.buscar_fallo(*llave, face_policy)
            if fallo is not None:
                return _desde_fallo(fallo, ruta)

        res = extract_embedding(ruta, runtime, face_policy=face_policy, reintentar_con_margen=reintentar_con_margen)
        if res["embedding"] is not None:
            self.guardar(res, runtime, face_policy)
        elif res["error"]:
            self.registrar_fallo(res, runtime, face_policy)
        res["origen"] = "nueva"
        res["provider"] = runtime.provider_activo
        return res

    def _desde_fila(self, fila: sqlite3.Row, ruta: Path) -> dict[str, Any]:
        bbox = [fila["bbox_x"], fila["bbox_y"], fila["bbox_w"], fila["bbox_h"]]
        res = {
            "embedding": self.cargar_embedding(fila),
            "bbox": None if bbox[0] is None else bbox,
            "det_score": fila["det_score"],
            "n_faces_detected": fila["n_faces_detected"],
            "error": None,
            "error_message": None,
            "face_selection": fila["face_selection"],
            "all_det_scores": _json(fila["all_det_scores"]),
            "image_sha256": fila["image_sha256"],
            "source_path": str(ruta),
            "margen_agregado": fila["margen_agregado"],
            "origen": "cache",
            "provider": fila["provider"],
        }
        if fila["exif_applied"] is not None:
            res["exif_orientation_applied"] = bool(fila["exif_applied"])
        return res

    # --- resumen -------------------------------------------------------------

    def resumen(self) -> dict[str, Any]:
        c = self.conn
        uno = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "db": str(self.db_path),
            "embeddings_dir": str(self.emb_dir),
            "embeddings": uno("SELECT COUNT(*) FROM embeddings"),
            "fallos": uno("SELECT COUNT(*) FROM fallos"),
            "stat_cache": uno("SELECT COUNT(*) FROM stat_cache"),
            "fallos_por_error": {
                r[0]: r[1] for r in c.execute("SELECT error, COUNT(*) FROM fallos GROUP BY error ORDER BY 2 DESC")
            },
            "por_provider": {
                r[0]: r[1] for r in c.execute("SELECT provider, COUNT(*) FROM embeddings GROUP BY provider")
            },
            "por_margen": {
                ("sin_dato" if r[0] is None else f"{r[0]:g}"): r[1]
                for r in c.execute("SELECT margen_agregado, COUNT(*) FROM embeddings GROUP BY margen_agregado")
            },
            "por_modelo": [
                {"model_pack": r[0], "rec_model_sha256": r[1], "det_size": r[2], "n": r[3]}
                for r in c.execute(
                    "SELECT model_pack, rec_model_sha256, det_size, COUNT(*) FROM embeddings "
                    "GROUP BY model_pack, rec_model_sha256, det_size"
                )
            ],
        }


def _ds(det_size) -> str:
    return det_size if isinstance(det_size, str) else det_size_str(det_size)


def _json(texto: str | None):
    if not texto:
        return None
    try:
        return json.loads(texto)
    except ValueError:
        return None


def _desde_fallo(fila: sqlite3.Row, ruta: Path) -> dict[str, Any]:
    return {
        "embedding": None,
        "bbox": None,
        "det_score": None,
        "n_faces_detected": fila["n_faces_detected"] or 0,
        "error": fila["error"],
        "error_message": fila["error_message"],
        "face_selection": None,
        "all_det_scores": _json(fila["all_det_scores"]),
        "image_sha256": fila["image_sha256"],
        "source_path": str(ruta),
        "margen_agregado": 0.0,
        "origen": "cache_fallo",
        "provider": None,
    }
