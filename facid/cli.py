"""CLI de facid. La fuente de verdad: el API y el tablero sólo la miran.

Los imports del modelo son perezosos a proposito: `facid calibrate` trabaja
sobre el CSV y no debe exigir insightface, onnxruntime ni GPU. Asi el analisis
se puede correr en la laptop aunque la extraccion haya ocurrido en otra maquina.

Codigos de salida: 0 exito · 1 error · 2 manifiesto invalido / corpus
inexistente · 130 Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from facid import __version__
from facid.config import CORPUS_DIR, DEFAULT_DEVICE, DEFAULT_FACE_POLICY, OUT_DIR
from facid.errors import FacePolicy


def _flags_modelo(p: argparse.ArgumentParser) -> None:
    p.add_argument("--device", choices=("cuda", "cpu"), default=DEFAULT_DEVICE,
                   help=f"donde correr el modelo (default: {DEFAULT_DEVICE}; env FACID_DEVICE)")
    p.add_argument("--allow-cpu-fallback", action="store_true",
                   help="si se pidio cuda y quedo en CPU, seguir (lento) en vez de tronar")
    p.add_argument("--face-policy", choices=FacePolicy.TODAS, default=DEFAULT_FACE_POLICY,
                   help="strict: >1 rostro es error. largest: toma el mayor y lo registra")


def _runtime(args, verbose: bool = True):
    from facid.runtime import load_runtime

    return load_runtime(args.device, require_gpu=not args.allow_cpu_fallback, verbose=verbose)


# --- comandos ----------------------------------------------------------------

def cmd_doctor(args) -> int:
    rt = _runtime(args)
    fp = rt.fingerprint.to_dict()
    print()
    for k, v in fp.items():
        if k == "modelos":
            print("modelos (sha256 — la etiqueta del pack puede mentir, el hash no):")
            for nombre, sha in v.items():
                usado = " <- deteccion" if nombre == rt.det_model_file else (
                    " <- reconocimiento" if nombre == rt.rec_model_file else "")
                print(f"  {nombre:<20} {sha}{usado}")
        else:
            print(f"{k:<22} {v}")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(fp, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nHuella escrita en {args.json}")
    print(f"\nProvider activo: {rt.provider_activo}")
    if args.device == "cuda" and rt.provider_activo != "CUDAExecutionProvider":
        print("AVISO: pediste GPU y quedaste en CPU. La calibracion sigue siendo valida; solo cambia la velocidad.")
    return 0


def cmd_extract(args) -> int:
    from facid.store import EmbeddingStore

    rt = _runtime(args)
    fallos = 0
    with EmbeddingStore() as store:
        for img in args.images:
            r = store.obtener(img, rt, face_policy=args.face_policy, force=args.force)
            if r["error"]:
                fallos += 1
                print(f"{img}: {r['error']} — {r['error_message']}")
            else:
                margen = f"  +{r['margen_agregado']:.0%} margen" if r.get("margen_agregado") else ""
                print(f"{img}: det={r['det_score']:.3f} rostros={r['n_faces_detected']} "
                      f"({r['face_selection']}) bbox={r['bbox']}{margen}  [{r['origen']}]")
    return 1 if fallos == len(args.images) else 0


def cmd_compare(args) -> int:
    from facid.compare import compare
    from facid.decide import decide
    from facid.store import EmbeddingStore

    rt = _runtime(args)
    with EmbeddingStore() as store:
        ra = store.obtener(args.img_a, rt, face_policy=args.face_policy, force=args.force)
        rb = store.obtener(args.img_b, rt, face_policy=args.face_policy, force=args.force)
    for nombre, r in ((args.img_a, ra), (args.img_b, rb)):
        if r["error"]:
            print(f"{nombre}: {r['error']} — {r['error_message']}")
    if ra["embedding"] is None or rb["embedding"] is None:
        return 1
    score = compare(ra["embedding"], rb["embedding"])
    print(f"score = {score:.6f}")
    if args.threshold is not None:
        acepta = decide(score, args.threshold)
        print(f"threshold {args.threshold}: {'ACEPTA (misma persona)' if acepta else 'RECHAZA'}")
    else:
        print("(score crudo: el threshold sale de calibrar con tus datos, no de una constante)")
    return 0


def cmd_init_manifest(args) -> int:
    from facid.harness import init_manifest

    if not Path(args.data_dir).is_dir():
        print(f"No existe la carpeta {args.data_dir}", file=sys.stderr)
        return 2
    r = init_manifest(args.data_dir, args.output, modo=args.modo)
    return 0 if r["pares"] else 1


def cmd_run_manifest(args) -> int:
    from facid.harness import ManifestError, run_manifest

    try:
        from facid.harness import cargar_manifiesto

        cargar_manifiesto(args.manifest)  # validar ANTES de cargar 300 MB de modelo
    except ManifestError as e:
        print(f"Manifiesto invalido: {e}", file=sys.stderr)
        return 2
    rt = _runtime(args)
    r = run_manifest(args.manifest, rt, args.output, face_policy=args.face_policy, force=args.force)
    if r["pares_ok"]:
        print(f"\nSiguiente paso: python -m facid calibrate {r['csv']}")
        return 0
    print("\nNingun par tiene score: revisa las rutas del manifiesto (son relativas al propio archivo).")
    return 1


def cmd_indexar_corpus(args) -> int:
    from facid.busqueda import indexar_corpus
    from facid.historial import HistorialStore

    corpus = Path(args.corpus_dir).expanduser()  # expanduser y NO resolve: ver config.CORPUS_DIR
    if not corpus.is_dir():
        print(f"No existe el corpus {corpus}", file=sys.stderr)
        return 2
    rt = _runtime(args)

    # Reporte por TIEMPO, no por conteo: una linea por foto serian 90 mil
    # lineas, y con la cache tibia pasan miles de fotos por segundo.
    ultimo = [0.0]
    t0 = time.monotonic()

    def progreso(e: dict) -> None:
        ahora = time.monotonic()
        if e["etapa"] == "indexando" and ahora - ultimo[0] < args.cada and e["actual"] != e["total"]:
            return
        ultimo[0] = ahora
        if e["etapa"] == "descubriendo":
            print("Recorriendo el corpus...", flush=True)
            return
        print(f"[{ahora - t0:7.0f}s] {e['actual']}/{e['total']}  cache={e['en_cache']} "
              f"nuevas={e['nuevas']} (con rostro {e['nuevas_ok']}, sin {e['nuevas_fallidas']})  {e['archivo']}",
              flush=True)

    with HistorialStore() as hist:
        fila = hist.corpus_por_ruta(corpus)
        cid = hist.iniciar_corrida("indexado", corpus, limite_carpetas=args.limite_carpetas,
                                   limite_por_carpeta=args.limite_por_carpeta,
                                   corpus_id=fila["id"] if fila else None)
        try:
            r = indexar_corpus(corpus, rt, limite_carpetas=args.limite_carpetas,
                               limite_por_carpeta=args.limite_por_carpeta, face_policy=args.face_policy,
                               on_progreso=progreso)
        except KeyboardInterrupt:
            # No debe verse como un crash: lo ya guardado sigue en la cache y
            # la proxima corrida retoma desde ahi.
            hist.terminar_corrida(cid, error="interrumpido (Ctrl+C)")
            print("\nDetenido. Lo ya indexado quedo en la cache; la proxima corrida retoma desde ahi.")
            return 130
        except Exception as e:  # noqa: BLE001 — se registra y se re-lanza
            hist.terminar_corrida(cid, error=f"{type(e).__name__}: {e}")
            raise
        hist.terminar_corrida(cid, r)
    print(f"\nListo: {r['indexadas_ok']} con rostro, {r['fallidas']} sin rostro, de {r['fotos_vistas']} fotos en "
          f"{r['carpetas_vistas']} carpetas ({r['en_cache']} ya estaban en cache, {r['nuevas']} nuevas).")
    return 0


def cmd_cobertura(args) -> int:
    from facid.historial import HistorialStore

    if args.corpus_dir:
        corpus_dirs = [Path(args.corpus_dir).expanduser()]
    else:
        # Sin argumento: todos los corpus registrados (desde el tablero o el
        # bootstrap). Si no hay ninguno, el default de config.
        with HistorialStore() as hist:
            corpus_dirs = [Path(c["ruta"]) for c in hist.corpus_registrados()] or [CORPUS_DIR]
    for i, corpus in enumerate(corpus_dirs):
        if i:
            print()
        _imprimir_cobertura(corpus)
    return 0


def _imprimir_cobertura(corpus: Path) -> None:
    from facid.historial import HistorialStore

    with HistorialStore() as hist:
        c = hist.cobertura(corpus)
    print(f"Corpus: {corpus}")
    print(f"  con rostro   {c['con_rostro']:>9,}")
    print(f"  sin rostro   {c['sin_rostro']:>9,}   {c['fallos_por_error'] or ''}")
    print(f"  procesadas   {c['procesadas']:>9,}")
    if c["total_corpus"] is not None:
        print(f"  en el corpus {c['total_corpus']:>9,}   (ultimo recorrido completo: "
              f"{c['ultima_corrida']['terminada_en']}; el corpus puede haber crecido desde entonces)")
        print(f"  sin procesar {c['sin_procesar']:>9,}")
    else:
        print("  en el corpus        ?    (nadie ha recorrido el corpus completo todavia)")
    if c["con_margen"]:
        print(f"  {c['con_margen']:,} de las caras solo se detectaron con margen agregado: {c['por_margen']}")


def cmd_calibrate(args) -> int:
    from facid.calibrate import calibrar

    if not Path(args.csv).is_file():
        print(f"No existe {args.csv}", file=sys.stderr)
        return 2
    out = args.out_dir or str(Path(args.csv).parent)
    calibrar(args.csv, out, paso=args.paso)
    return 0


# --- parser --------------------------------------------------------------------

def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="facid", description="Verificacion facial 1:1 — instrumento de medicion.")
    p.add_argument("--version", action="version", version=f"facid {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="entorno, provider REAL y sha256 de cada modelo")
    _flags_modelo(s)
    s.add_argument("--json", metavar="ARCHIVO", help="escribir la huella del entorno a un JSON")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("extract", help="extraer y persistir embeddings")
    s.add_argument("images", nargs="+")
    _flags_modelo(s)
    s.add_argument("--force", action="store_true", help="ignorar la cache")
    s.set_defaults(func=cmd_extract)

    s = sub.add_parser("compare", help="score crudo entre dos imagenes")
    s.add_argument("img_a")
    s.add_argument("img_b")
    _flags_modelo(s)
    s.add_argument("--force", action="store_true")
    s.add_argument("--threshold", type=float, help="opcional: decidir con este umbral")
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("init-manifest", help="generar el manifiesto desde las carpetas de data/")
    s.add_argument("data_dir", nargs="?", default="data")
    s.add_argument("-o", "--output", default="manifests/mi_set.json")
    s.add_argument("--modo", choices=("ancla", "todos"), default="ancla",
                   help="ancla (default, para reportar) | todos (explorar: mas pares, no mas evidencia)")
    s.set_defaults(func=cmd_init_manifest)

    s = sub.add_parser("run-manifest", help="manifiesto -> CSV de scores")
    s.add_argument("manifest")
    s.add_argument("-o", "--output", default="out/scores.csv")
    _flags_modelo(s)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_run_manifest)

    s = sub.add_parser("indexar-corpus", help="Run: extraer y cachear todo un corpus (la corrida larga)")
    s.add_argument("corpus_dir", nargs="?", default=str(CORPUS_DIR))
    _flags_modelo(s)
    s.add_argument("--limite-carpetas", type=int, default=None, help="0 o vacio = sin limite")
    s.add_argument("--limite-por-carpeta", type=int, default=None, help="0 o vacio = sin limite")
    s.add_argument("--cada", type=float, default=5.0, help="segundos entre lineas de avance")
    s.set_defaults(func=cmd_indexar_corpus)

    s = sub.add_parser("cobertura", help="cuantas caras llevas del corpus (no carga el modelo)")
    s.add_argument("corpus_dir", nargs="?", default=None,
                   help="default: todos los corpus registrados (o FACID_CORPUS si no hay ninguno)")
    s.set_defaults(func=cmd_cobertura)

    s = sub.add_parser("calibrate", help="CSV de scores -> reporte, barrido e histograma (sin modelo)")
    s.add_argument("csv")
    s.add_argument("-o", "--out-dir", default=None, help=f"default: la carpeta del CSV (normalmente {OUT_DIR.name}/)")
    s.add_argument("--paso", type=float, default=0.01)
    s.set_defaults(func=cmd_calibrate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = construir_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nInterrumpido.", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001
        from facid.harness import ManifestError

        if isinstance(e, ManifestError):
            print(f"Manifiesto invalido: {e}", file=sys.stderr)
            return 2
        try:
            from facid.runtime import ProviderError
        except Exception:  # noqa: BLE001
            ProviderError = ()  # type: ignore[assignment]
        if ProviderError and isinstance(e, ProviderError):
            print(f"\nPROVIDER: {e}\n(usa --device cpu, o --allow-cpu-fallback si quieres seguir sabiendolo)",
                  file=sys.stderr)
            return 1
        raise
