"""Historial: corridas de indexado, búsquedas guardadas, corpus registrados y cobertura.

Vive en el MISMO index.sqlite que EmbeddingStore, pero separado
conceptualmente. EmbeddingStore responde '¿ya tengo el embedding de esta
imagen?'. Esto responde otra pregunta: '¿que he hecho hasta ahora?'.
Mezclarlas haria que la tabla de embeddings cargue con dos responsabilidades.

Antes de esto, lo hecho vivia SOLO en memoria del proceso del API. Sin esto, un
reinicio dejaba la pantalla en blanco aunque el trabajo siguiera en disco.

No hay llaves foraneas, a proposito: corridas.corpus_dir y
busquedas.corpus_dir son strings sueltos. Por eso "olvidar" un corpus no pierde
nada: volver a registrar la MISMA ruta recupera cobertura e historial intactos.
corpus_id existe como conveniencia, pero el filtro real es por corpus_dir
exacto (las filas anteriores al registro tienen corpus_id NULL).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from facid.config import CORPUS_DIR, INDEX_DB
from facid.store import asegurar_columna, conectar
from facid.util import utc_now_iso

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS corridas (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo               TEXT    NOT NULL,
    corpus_dir         TEXT,
    limite_carpetas    INTEGER,
    limite_por_carpeta INTEGER,
    carpetas_vistas    INTEGER,
    fotos_vistas       INTEGER,
    indexadas_ok       INTEGER,
    fallidas           INTEGER,
    en_cache           INTEGER,
    nuevas             INTEGER,
    detenido           INTEGER,
    error              TEXT,
    iniciada_en        TEXT    NOT NULL,
    terminada_en       TEXT
);

CREATE TABLE IF NOT EXISTS busquedas (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    persona              TEXT    NOT NULL,
    corpus_dir           TEXT,
    umbral               REAL,
    n_indexado           INTEGER,
    n_carpetas_indexadas INTEGER,
    creada_en            TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_busquedas_fecha ON busquedas (creada_en DESC);

CREATE TABLE IF NOT EXISTS coincidencias (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    busqueda_id  INTEGER NOT NULL,
    consulta     TEXT    NOT NULL,
    error        TEXT,
    persona      TEXT,
    archivo      TEXT,
    ruta         TEXT,
    score        REAL,
    orden        INTEGER
);
CREATE INDEX IF NOT EXISTS ix_coinc_busqueda ON coincidencias (busqueda_id);

CREATE TABLE IF NOT EXISTS consolidado (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    busqueda_id     INTEGER NOT NULL,
    persona         TEXT    NOT NULL,
    mejor           REAL,
    promedio        REAL,
    n_consultas     INTEGER,
    n_fotos_corpus  INTEGER,
    mejor_ruta      TEXT,
    por_consulta    TEXT,
    orden           INTEGER
);
CREATE INDEX IF NOT EXISTS ix_consol_busqueda ON consolidado (busqueda_id);
"""

_ESQUEMA_REGISTRO = """
CREATE TABLE IF NOT EXISTS corpus_registrados (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre     TEXT    NOT NULL,
    ruta       TEXT    NOT NULL UNIQUE,
    creado_en  TEXT    NOT NULL
);
"""


class CorpusDuplicado(ValueError):
    """Ya hay un corpus registrado con esa ruta."""


def prefijo_corpus(corpus_dir: str | Path) -> str:
    """El prefijo contra el que se hace prefix-match de source_path."""
    return str(corpus_dir).rstrip("\\/") + os.sep


def _dict(fila: sqlite3.Row | None) -> dict[str, Any] | None:
    return None if fila is None else dict(fila)


class HistorialStore:
    def __init__(self, db_path: str | Path = INDEX_DB):
        self.db_path = Path(db_path)
        self.conn = conectar(self.db_path)
        self.conn.executescript(_ESQUEMA)
        asegurar_columna(self.conn, "corridas", "corpus_id", "INTEGER")
        asegurar_columna(self.conn, "busquedas", "corpus_id", "INTEGER")
        existia = self._existe_tabla("corpus_registrados")
        self.conn.executescript(_ESQUEMA_REGISTRO)
        if not existia:
            self._bootstrap_corpus_default()
        self.conn.commit()

    def __enter__(self) -> "HistorialStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.conn.commit()
        finally:
            self.conn.close()

    def _existe_tabla(self, nombre: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (nombre,)
        ).fetchone() is not None

    # --- registro de corpus --------------------------------------------------

    def _bootstrap_corpus_default(self) -> None:
        """La primera vez que existe el registro, da de alta config.CORPUS_DIR.

        Antes del multi-corpus habia UN corpus implicito, y las corridas y
        busquedas de entonces lo guardan como string. El str(CORPUS_DIR) de
        aqui tiene que ser BYTE A BYTE el mismo que ya esta en esas filas:
        ambos salen de la misma expresion de config.py (expanduser(), sin
        resolve()). Solo se registra si la carpeta existe.
        """
        ruta = str(CORPUS_DIR)
        if not os.path.isdir(ruta):
            return
        cur = self.conn.execute(
            "INSERT INTO corpus_registrados (nombre, ruta, creado_en) VALUES (?, ?, ?)",
            (Path(ruta).name or ruta, ruta, utc_now_iso()),
        )
        cid = cur.lastrowid
        for tabla in ("corridas", "busquedas"):
            self.conn.execute(f"UPDATE {tabla} SET corpus_id = ? WHERE corpus_dir = ? AND corpus_id IS NULL",
                              (cid, ruta))

    def corpus_registrados(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM corpus_registrados ORDER BY id")]

    def corpus_por_id(self, corpus_id: int) -> dict[str, Any] | None:
        return _dict(self.conn.execute("SELECT * FROM corpus_registrados WHERE id = ?", (corpus_id,)).fetchone())

    def corpus_por_ruta(self, ruta: str | Path) -> dict[str, Any] | None:
        return _dict(self.conn.execute("SELECT * FROM corpus_registrados WHERE ruta = ?", (str(ruta),)).fetchone())

    def registrar_corpus(self, nombre: str, ruta: str | Path) -> int:
        ruta = str(ruta)
        try:
            cur = self.conn.execute(
                "INSERT INTO corpus_registrados (nombre, ruta, creado_en) VALUES (?, ?, ?)",
                (nombre, ruta, utc_now_iso()),
            )
        except sqlite3.IntegrityError as e:
            raise CorpusDuplicado(f"ya hay un corpus registrado con la ruta {ruta!r}") from e
        cid = cur.lastrowid
        # Lo hecho antes sobre esta misma ruta (o antes de que existiera el
        # registro) se vuelve a ligar: olvidar y volver a registrar no pierde nada.
        for tabla in ("corridas", "busquedas"):
            self.conn.execute(f"UPDATE {tabla} SET corpus_id = ? WHERE corpus_dir = ?", (cid, ruta))
        self.conn.commit()
        return cid

    def renombrar_corpus(self, corpus_id: int, nombre: str) -> bool:
        cur = self.conn.execute("UPDATE corpus_registrados SET nombre = ? WHERE id = ?", (nombre, corpus_id))
        self.conn.commit()
        return cur.rowcount > 0

    def olvidar_corpus(self, corpus_id: int) -> bool:
        """Lo quita del registro. NO borra nada de lo indexado ni del historial."""
        cur = self.conn.execute("DELETE FROM corpus_registrados WHERE id = ?", (corpus_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # --- corridas ------------------------------------------------------------

    def iniciar_corrida(self, tipo: str, corpus_dir: str | Path | None, *, limite_carpetas: int | None = None,
                        limite_por_carpeta: int | None = None, corpus_id: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO corridas (tipo, corpus_dir, limite_carpetas, limite_por_carpeta, iniciada_en, corpus_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (tipo, None if corpus_dir is None else str(corpus_dir), limite_carpetas or None,
             limite_por_carpeta or None, utc_now_iso(), corpus_id),
        )
        self.conn.commit()
        return cur.lastrowid

    def terminar_corrida(self, corrida_id: int, resultado: dict[str, Any] | None = None,
                         error: str | None = None) -> None:
        r = resultado or {}
        self.conn.execute(
            """UPDATE corridas SET carpetas_vistas = ?, fotos_vistas = ?, indexadas_ok = ?, fallidas = ?,
                   en_cache = ?, nuevas = ?, detenido = ?, error = ?, terminada_en = ? WHERE id = ?""",
            (r.get("carpetas_vistas"), r.get("fotos_vistas"), r.get("indexadas_ok"), r.get("fallidas"),
             r.get("en_cache"), r.get("nuevas"), None if not r else int(bool(r.get("detenido"))),
             error, utc_now_iso(), corrida_id),
        )
        self.conn.commit()

    def corridas(self, limite: int = 20, corpus_dir: str | Path | None = None) -> list[dict[str, Any]]:
        if corpus_dir is None:
            filas = self.conn.execute("SELECT * FROM corridas ORDER BY id DESC LIMIT ?", (limite,))
        else:
            filas = self.conn.execute("SELECT * FROM corridas WHERE corpus_dir = ? ORDER BY id DESC LIMIT ?",
                                      (str(corpus_dir), limite))
        return [dict(r) for r in filas]

    def ultima_corrida(self, corpus_dir: str | Path | None = None) -> dict[str, Any] | None:
        """La ultima corrida TERMINADA. Una abierta no cuenta: podria no terminar nunca."""
        sql = "SELECT * FROM corridas WHERE terminada_en IS NOT NULL"
        args: tuple = ()
        if corpus_dir is not None:
            sql += " AND corpus_dir = ?"
            args = (str(corpus_dir),)
        return _dict(self.conn.execute(sql + " ORDER BY id DESC LIMIT 1", args).fetchone())

    def ultima_corrida_sin_limites(self, corpus_dir: str | Path) -> dict[str, Any] | None:
        """La ultima corrida que recorrio el corpus COMPLETO: el denominador honesto.

        Una corrida limitada a 3 carpetas vio 12 fotos, y presentarlo como el
        total del corpus es simplemente falso. Y sin el filtro por corpus_dir,
        indexar un segundo corpus haria que el denominador del PRIMERO se
        calculara con el tamaño del segundo.
        """
        return _dict(self.conn.execute(
            "SELECT * FROM corridas WHERE terminada_en IS NOT NULL AND corpus_dir = ? "
            "AND COALESCE(limite_carpetas, 0) = 0 AND COALESCE(limite_por_carpeta, 0) = 0 "
            "AND fotos_vistas IS NOT NULL ORDER BY id DESC LIMIT 1",
            (str(corpus_dir),),
        ).fetchone())

    # --- busquedas -----------------------------------------------------------

    def guardar_busqueda(self, persona: str, corpus_dir: str | Path, umbral: float | None,
                         resultado: dict[str, Any], corpus_id: int | None = None) -> int:
        """Guarda TODO el ranking, no solo lo que pasa el umbral: el umbral se
        puede mover despues y la busqueda vieja tiene que poder responder."""
        c = self.conn
        cur = c.execute(
            "INSERT INTO busquedas (persona, corpus_dir, umbral, n_indexado, n_carpetas_indexadas, creada_en, "
            "corpus_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (persona, str(corpus_dir), umbral, resultado.get("n_indexado"), resultado.get("n_carpetas_indexadas"),
             utc_now_iso(), corpus_id),
        )
        bid = cur.lastrowid
        for q in resultado.get("consultas", []):
            if q.get("error") or not q.get("coincidencias"):
                # Una fila por consulta sin coincidencias, para no perderla.
                c.execute("INSERT INTO coincidencias (busqueda_id, consulta, error, orden) VALUES (?, ?, ?, 0)",
                          (bid, q["consulta"], q.get("error")))
                continue
            c.executemany(
                "INSERT INTO coincidencias (busqueda_id, consulta, error, persona, archivo, ruta, score, orden) "
                "VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
                [(bid, q["consulta"], m["persona"], m["archivo"], m.get("ruta") or f"{m['persona']}/{m['archivo']}",
                  m["score"], m["orden"]) for m in q["coincidencias"]],
            )
        c.executemany(
            "INSERT INTO consolidado (busqueda_id, persona, mejor, promedio, n_consultas, n_fotos_corpus, "
            "mejor_ruta, por_consulta, orden) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(bid, p["persona"], p["mejor"], p["promedio"], p["n_consultas"], p["n_fotos_corpus"],
              p["mejor_ruta"], json.dumps(p["por_consulta"], ensure_ascii=False), p["orden"])
             for p in resultado.get("consolidado", [])],
        )
        c.commit()
        return bid

    def busquedas(self, limite: int = 20, corpus_dir: str | Path | None = None) -> list[dict[str, Any]]:
        sql = """SELECT b.*,
                   (SELECT COUNT(DISTINCT consulta) FROM coincidencias c WHERE c.busqueda_id = b.id) AS n_consultas,
                   (SELECT persona FROM consolidado k WHERE k.busqueda_id = b.id ORDER BY orden LIMIT 1) AS mejor_persona,
                   (SELECT promedio FROM consolidado k WHERE k.busqueda_id = b.id ORDER BY orden LIMIT 1) AS mejor_promedio
                 FROM busquedas b"""
        if corpus_dir is None:
            filas = self.conn.execute(sql + " ORDER BY b.id DESC LIMIT ?", (limite,))
        else:
            filas = self.conn.execute(sql + " WHERE b.corpus_dir = ? ORDER BY b.id DESC LIMIT ?",
                                      (str(corpus_dir), limite))
        return [dict(r) for r in filas]

    def busqueda(self, busqueda_id: int) -> dict[str, Any] | None:
        """Relee una busqueda con LA MISMA FORMA que devuelve busqueda.buscar(),
        para que el front pinte un historial y una busqueda recien hecha con el
        mismo codigo en vez de dos caminos que se pueden separar."""
        b = _dict(self.conn.execute("SELECT * FROM busquedas WHERE id = ?", (busqueda_id,)).fetchone())
        if b is None:
            return None
        consultas: dict[str, dict[str, Any]] = {}
        for r in self.conn.execute("SELECT * FROM coincidencias WHERE busqueda_id = ? ORDER BY id", (busqueda_id,)):
            q = consultas.setdefault(r["consulta"], {
                "consulta": r["consulta"], "ruta": None, "error": None, "error_message": None,
                "det_score": None, "margen_agregado": None, "coincidencias": []})
            if r["error"]:
                q["error"] = r["error"]
            if r["persona"] is not None:
                q["coincidencias"].append({
                    "persona": r["persona"], "archivo": r["archivo"],
                    "ruta": r["ruta"] or f"{r['persona']}/{r['archivo']}",
                    "score": r["score"], "orden": r["orden"]})
        consolidado = []
        for r in self.conn.execute("SELECT * FROM consolidado WHERE busqueda_id = ? ORDER BY orden", (busqueda_id,)):
            d = dict(r)
            d.pop("id")
            d.pop("busqueda_id")
            d["por_consulta"] = json.loads(d["por_consulta"] or "{}")
            consolidado.append(d)
        return {
            **b,
            "top_n": None,
            "n_consultas_ok": sum(1 for q in consultas.values() if q["coincidencias"]),
            "consultas": list(consultas.values()),
            "consolidado": consolidado,
        }

    def borrar_busqueda(self, busqueda_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM busquedas WHERE id = ?", (busqueda_id,))
        self.conn.execute("DELETE FROM coincidencias WHERE busqueda_id = ?", (busqueda_id,))
        self.conn.execute("DELETE FROM consolidado WHERE busqueda_id = ?", (busqueda_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # --- cobertura (de SQLite, nunca del disco) ---------------------------------

    def _hay_tablas_de_cache(self) -> bool:
        return self._existe_tabla("embeddings") and self._existe_tabla("fallos")

    def cobertura(self, corpus_dir: str | Path) -> dict[str, Any]:
        """Cuantas fotos del corpus tienen rostro, cuantas no, y de cuantas.

        Cuenta por prefijo con substr() y NO con LIKE: los nombres de carpeta
        del corpus traen '_' y '%', que LIKE interpretaria como comodines.

        Si las tablas de EmbeddingStore todavia no existen (nadie ha indexado
        nada en esta base), responde ceros en vez de tronar.
        """
        pref = prefijo_corpus(corpus_dir)
        n = len(pref)
        base = {"corpus_dir": str(corpus_dir), "con_rostro": 0, "sin_rostro": 0, "procesadas": 0,
                "con_margen": 0, "por_margen": {}, "fallos_por_error": {}}
        if self._hay_tablas_de_cache():
            c = self.conn
            base["con_rostro"] = c.execute(
                "SELECT COUNT(DISTINCT source_path) FROM embeddings WHERE substr(source_path, 1, ?) = ?",
                (n, pref)).fetchone()[0]
            base["por_margen"] = {
                ("sin_dato" if r[0] is None else f"{r[0]:g}"): r[1]
                for r in c.execute(
                    "SELECT margen_agregado, COUNT(DISTINCT source_path) FROM embeddings "
                    "WHERE substr(source_path, 1, ?) = ? GROUP BY margen_agregado", (n, pref))
            }
            base["con_margen"] = sum(v for k, v in base["por_margen"].items() if k not in ("0", "sin_dato"))
            fallos = c.execute(
                "SELECT error, COUNT(DISTINCT source_path) FROM fallos f WHERE substr(source_path, 1, ?) = ? "
                "AND NOT EXISTS (SELECT 1 FROM embeddings e WHERE e.image_sha256 = f.image_sha256) GROUP BY error",
                (n, pref)).fetchall()
            base["fallos_por_error"] = {r[0]: r[1] for r in fallos}
            base["sin_rostro"] = c.execute(
                "SELECT COUNT(DISTINCT source_path) FROM fallos f WHERE substr(source_path, 1, ?) = ? "
                "AND NOT EXISTS (SELECT 1 FROM embeddings e WHERE e.image_sha256 = f.image_sha256)",
                (n, pref)).fetchone()[0]
        base["procesadas"] = base["con_rostro"] + base["sin_rostro"]

        ultima = self.ultima_corrida_sin_limites(corpus_dir)
        total = ultima["fotos_vistas"] if ultima else None
        base["total_corpus"] = total
        # El corpus crece: el total es del ultimo recorrido completo, no un
        # conteo al segundo. Por eso no se deja bajar de cero.
        base["sin_procesar"] = None if total is None else max(total - base["procesadas"], 0)
        base["ultima_corrida"] = ultima
        return base

    def fotos_corpus(self, corpus_dir: str | Path, *, estado: str = "todas", persona: str | None = None,
                     solo_con_margen: bool = False, offset: int = 0, limite: int = 100) -> dict[str, Any]:
        """Una pagina de fotos del corpus, filtrable. `total` es el del FILTRO, no el de la pagina."""
        vacio = {"total": 0, "offset": offset, "limite": limite, "fotos": []}
        if not self._hay_tablas_de_cache():
            return vacio
        pref = prefijo_corpus(corpus_dir)
        if persona:
            pref += persona + os.sep
        n = len(pref)
        partes, args = [], []
        if estado in ("todas", "con_rostro"):
            extra = " AND margen_agregado > 0" if solo_con_margen else ""
            partes.append(
                "SELECT source_path, 'con_rostro' AS estado, MAX(det_score) AS det_score, "
                "MAX(margen_agregado) AS margen_agregado, NULL AS error FROM embeddings "
                f"WHERE substr(source_path, 1, ?) = ?{extra} GROUP BY source_path")
            args += [n, pref]
        if estado in ("todas", "sin_rostro") and not solo_con_margen:
            partes.append(
                "SELECT source_path, 'sin_rostro' AS estado, NULL AS det_score, NULL AS margen_agregado, "
                "MAX(error) AS error FROM fallos f WHERE substr(source_path, 1, ?) = ? "
                "AND NOT EXISTS (SELECT 1 FROM embeddings e WHERE e.image_sha256 = f.image_sha256) "
                "GROUP BY source_path")
            args += [n, pref]
        if not partes:
            return vacio
        union = " UNION ALL ".join(partes)
        total = self.conn.execute(f"SELECT COUNT(*) FROM ({union})", args).fetchone()[0]
        filas = self.conn.execute(f"SELECT * FROM ({union}) ORDER BY source_path LIMIT ? OFFSET ?",
                                  [*args, limite, offset]).fetchall()
        return {"total": total, "offset": offset, "limite": limite, "fotos": [dict(r) for r in filas]}

    def personas_corpus(self, corpus_dir: str | Path) -> list[dict[str, Any]]:
        """Desglose por carpeta: con rostro, sin rostro, con margen."""
        if not self._hay_tablas_de_cache():
            return []
        pref = prefijo_corpus(corpus_dir)
        n = len(pref)
        sep = os.sep
        carpeta = ("CASE WHEN instr(resto, ?) > 0 THEN substr(resto, 1, instr(resto, ?) - 1) ELSE NULL END")
        por: dict[str, dict[str, Any]] = {}
        for r in self.conn.execute(
            f"""SELECT {carpeta} AS persona, COUNT(*) AS n, SUM(COALESCE(margen, 0) > 0) AS m FROM (
                    SELECT substr(source_path, ? + 1) AS resto, MAX(margen_agregado) AS margen FROM embeddings
                    WHERE substr(source_path, 1, ?) = ? GROUP BY source_path)
                GROUP BY persona""", (sep, sep, n, n, pref)):
            if r["persona"]:
                por[r["persona"]] = {"persona": r["persona"], "con_rostro": r["n"], "sin_rostro": 0,
                                     "con_margen": r["m"] or 0}
        for r in self.conn.execute(
            f"""SELECT {carpeta} AS persona, COUNT(*) AS n FROM (
                    SELECT substr(source_path, ? + 1) AS resto FROM fallos f
                    WHERE substr(source_path, 1, ?) = ?
                      AND NOT EXISTS (SELECT 1 FROM embeddings e WHERE e.image_sha256 = f.image_sha256)
                    GROUP BY source_path)
                GROUP BY persona""", (sep, sep, n, n, pref)):
            if r["persona"]:
                d = por.setdefault(r["persona"], {"persona": r["persona"], "con_rostro": 0, "sin_rostro": 0,
                                                  "con_margen": 0})
                d["sin_rostro"] = r["n"]
        return sorted(por.values(), key=lambda d: d["persona"])
