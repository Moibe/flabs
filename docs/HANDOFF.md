# facelabs / facid — Handoff de recreación

> Documento escrito para que **un agente de IA pueda reconstruir este proyecto desde cero**, sin
> acceso al repositorio original. No es un README de usuario: es la memoria de diseño.
>
> Generado el 2026-10-04 contra el commit `3618c82` (64 commits, 68 archivos versionados,
> ~13,130 líneas de código). El repo original vivía en `git@github.com:Moibe/facelabs.git`
> y en `C:\Moibe\code\facelabs`.

---

## 0. Cómo usar este documento

Si vas a recrear el proyecto, el orden que funciona es:

1. Lee §1 (qué es y qué NO es) y §2 (las invariantes). Si te saltas §2 vas a recrear la forma
   del proyecto pero no su sustancia.
2. §3 te da el árbol de archivos para dimensionar el trabajo.
3. §4–§7 son la especificación por capa: `facid/` (núcleo), `api/`, `web/`, pruebas.
4. §8 es el modelo de datos completo (SQL literal, CSV, JSON).
5. §9 son los **hallazgos empíricos** — lo que costó descubrir y no se deduce leyendo código.
6. §10 es el setup real en Windows, con las trampas.
7. §11 es la historia del proyecto; §12 lo que quedó pendiente o mal.
8. §13 es el **orden de reconstrucción sugerido** — empieza por ahí si ya sabes qué es esto.

Lo más valioso de este documento no es la lista de archivos (eso se regenera) sino
**los porqués**: §2, §9 y §12.

---

## 1. Qué es

**facid** es un PoC de **verificación facial 1:1**: dadas dos fotos, devuelve un score de
similitud, más un harness para **calibrar el threshold con datos propios**.

La frase que define el proyecto, del README original:

> El entregable no es un script que compara dos fotos. Es un experimento medible: al terminar
> debes poder responder *en qué valor de similitud trazas la línea, y con qué evidencia*.
> **Si el resultado es "funciona", el PoC falló.**

El paquete se describe a sí mismo como *"instrumento de medición, no servicio de producción"*.

### Lo que creció encima

Empezó como CLI pura y terminó con cuatro capas:

| Capa | Qué es |
|---|---|
| `facid/` | Paquete Python. **La fuente de verdad.** CLI con 8 subcomandos. |
| `api/` | FastAPI delgado. Sólo lectura salvo POSTs explícitos. |
| `web/` | Tablero SvelteKit 5. Sólo mira, no calcula. |
| `scripts/` | `.bat` de Windows para lanzar sin abrir el editor. |

Y dos modos de uso que conviven:

- **Calibración** (originalmente "Labs"): pares etiquetados → FMR/FNMR → threshold defendible.
- **Run**: búsqueda 1:N de una persona dentro de un corpus externo grande y sin clasificar.

### Restricciones que vienen del encargo

| Restricción | Detalle |
|---|---|
| **Uso** | Investigación personal, **no comercial**. El código de InsightFace es MIT; **los pesos no**: research-only. |
| **Alcance** | **Sin liveness / PAD.** Sólo imágenes estáticas. |
| **Ejecución** | 100% local. La única vez que se toca la red es la descarga inicial de pesos. |
| **Datos** | Sólo fotos propias o con consentimiento explícito. Nunca versionadas en git. |

### Fuera de alcance, a propósito

Liveness/PAD · captura desde cámara o video · fine-tuning · integración con nube · multi-usuario.

(Nota: el docstring de `facid/__init__.py` todavía dice que la búsqueda 1:N está fuera de
alcance. Quedó obsoleto cuando se agregó Run. Ver §12.)

---

## 2. Las invariantes — esto es lo que hay que preservar

Si recreas el proyecto y rompes algo de esta sección, recreaste otra cosa.

### 2.1 La separación en tres etapas

```
imagen → detección (SCRFD) → alineación → embedding 512-d (ArcFace) → [persistencia]
                                                                            │
                                            par de embeddings → coseno → score
                                                                            │
                                                          score + umbral → decisión
```

Son **módulos independientes**, no una función. `compare.py` dice textual:

> *"Este módulo NO sabe qué es un threshold y no debe aprenderlo. … Esa separación es lo que
> permite recalibrar sin reprocesar imágenes."*

Y `decide.py`:

> *"Ninguna función de comparación debe hornear un umbral adentro — el umbral es el resultado
> del experimento, no una constante."*

**Ningún threshold está hardcodeado en ninguna función de comparación.** El umbral siempre se
recibe como parámetro.

### 2.2 La regla de dependencia

```
api/  →  importa  →  facid/
facid/  NUNCA importa  api/
```

Hay **una prueba que lo verifica leyendo el código fuente de cada módulo** (`test_api.py`,
sección `[api-7] el API no contamina la CLI`). `fastapi` y `uvicorn` viven en
`api/requirements.txt`, **no** en el de la raíz: la CLI completa se instala y corre sin ellos.

Corolario que se repite en el README: *"Si un número del front no cuadra con el de la CLI, es un
bug de serialización, no dos implementaciones que se separaron."* El API llama a las **mismas**
funciones que la terminal.

### 2.3 El operador de decisión es contrato compartido

```
aceptar el par  ⟺  score >= threshold
FMR(t)  = fracción de pares NON-MATCH con score >= t   (falsa aceptación)
FNMR(t) = fracción de pares MATCH     con score <  t   (falso rechazo)
```

Idéntico en `decide.decide` y en `calibrate.fmr_fnmr` (`nonmatch >= t`, `match < t`).
Cambiarlo en un lugar y no en otro rompe la correspondencia entre las tasas reportadas y el
comportamiento real del sistema.

### 2.4 La llave de caché

```sql
UNIQUE (image_sha256, model_pack, rec_model_sha256, det_size)
```

**Todo lo que cambia el embedding entra en la llave.** Cambiar el modelo o el `det_size`
invalida lo guardado, a propósito.

Lo que **deliberadamente NO entra**: el **provider** (CUDA/CPU). Justificación textual:

> *"El provider no invalida la cache (cambiar de device por una diferencia de 1e-6 seria peor),
> asi que un set mezclado es posible sin que nada avise. Aqui se avisa."*

La compensación: las columnas `provider_a`/`provider_b` viajan al CSV y `calibrate` emite una
advertencia si el set salió de providers mezclados.

`face_policy` tampoco entra en la llave SQL: se filtra **post-lookup**, porque un embedding
guardado con `face_selection="unico"` vale bajo cualquier política, pero uno guardado como
`mayor_area_de_N` sólo vale si hoy también corres con `largest` (bajo `strict` esa imagen
**debe** volver a fallar).

### 2.5 La identidad de una imagen es su contenido

`sha256_file()` es la identidad canónica en todo el proyecto:

> *"la ruta puede cambiar, el contenido no. Sin esto no se puede reusar un embedding entre
> corridas ni afirmar que dos experimentos vieron el mismo pixel."*

### 2.6 Los errores esperables son códigos, no excepciones

> *"Toda condición esperable de los datos se devuelve como un código estable, nunca como una
> excepción suelta. Así el harness puede registrar el fallo en el CSV y seguir con el resto del
> manifiesto, en vez de morirse a la mitad de una corrida de calibración. Las excepciones se
> reservan para errores de programación, que sí deben tronar ruidosamente."*

### 2.7 La honestidad estadística es una feature, no un adorno

El proyecto está construido para **desconfiar de sus propios números**. Tres mecanismos:

1. **Intervalos Clopper-Pearson al 95%** en toda tasa. *"0 falsas aceptaciones en 7 pares
   non-match no es FMR = 0%"* — el intervalo llega hasta ~41%.
2. **`resolucion_insuficiente`**: con `n` pares non-match, la FMR observable más chica distinta
   de cero es `1/n`. Pedir FMR ≤ 0.1% con 7 pares *"no es una medicion, es una extrapolacion —
   y aqui se dice en voz alta"*.
3. **Jackknife por persona**: quita a una persona completa y recalcula. *"Si al sacar a alguien
   el umbral se mueve mucho, el numero no describe tu sistema: describe a esa persona."*

Y la conclusión práctica que el reporte repite: **para afirmar algo más fino hacen falta más
PERSONAS, no más pares.** Agregar pares de las mismas fotos estrecha los intervalos sin agregar
evidencia — es exactamente lo que hace `--modo todos`, y por eso no es el default.

### 2.8 El fallback silencioso a CPU es el enemigo declarado

`runtime.py` **no confía en `get_available_providers()`** (dice qué está *compilado*, no qué
corre): interroga la sesión ONNX ya construida de cada modelo, y truena si se pidió GPU y quedó
en CPU.

> *"Caer a CPU arruina el tiempo de corrida, NO la validez de la calibración."*
> (Los embeddings difieren ~1e-6 por orden de reducción en float32.)

### 2.9 El tono

Pedagógico y escéptico. Los mensajes al usuario explican *por qué* importa lo que acaban de
reportar, y los reportes declaran sus propias limitaciones. Preservar ese tono es parte de
recrear el proyecto, no cosmética.

### 2.10 Idioma

**Todo** en español: código, docstrings, nombres de variables, mensajes, columnas de BD,
nombres de tablas. Los módulos nuevos (`extract`, `store`, `calibrate`, `busqueda`, `harness`,
`historial`) evitan tildes deliberadamente; los viejos (`errors`, `util`, `decide`, `compare`,
`config`, `runtime`) sí las usan. Los nombres públicos mezclan español (`calibrar`, `buscar`,
`cobertura`) con inglés heredado del encargo (`extract_embedding`, `compare`, `decide`,
`run_manifest`, `clopper_pearson`, `eer`, `d_prime`).

---

## 3. Árbol del proyecto

```
facelabs/
├── facid/                    # EL NÚCLEO — 16 módulos, 3,405 líneas
│   ├── __init__.py           # __version__ = "0.1.0" + docstring de alcance
│   ├── __main__.py           # python -m facid
│   ├── util.py               # sha256_file, utc_now_iso
│   ├── errors.py             # ErrorCode, DESCRIPCIONES, FacePolicy
│   ├── config.py             # rutas, env vars, DET_SIZE, MODEL_PACK
│   ├── compare.py            # l2_normalize, compare  (etapa 2)
│   ├── decide.py             # decide(score, threshold)  — única capa con umbral
│   ├── extract.py            # extract_embedding  (etapa 1) + reintento con margen
│   ├── runtime.py            # load_runtime, EnvFingerprint, provider REAL
│   ├── store.py              # EmbeddingStore: .npy + SQLite + stat cache + WAL
│   ├── harness.py            # manifiesto ⇄ CSV, init_manifest, run_manifest
│   ├── calibrate.py          # FMR/FNMR, EER, Clopper-Pearson, reporte
│   ├── dependencia.py        # estructura del set, union-find, jackknife
│   ├── busqueda.py           # Run: indexar_corpus + buscar (1:N)
│   ├── historial.py          # HistorialStore: corridas, búsquedas, corpus, cobertura
│   └── cli.py                # 8 subcomandos argparse
├── api/
│   ├── main.py               # FastAPI (985 líneas)
│   ├── requirements.txt      # fastapi, uvicorn, python-multipart
│   └── README.md
├── web/                      # SvelteKit 5 + TS
│   ├── src/lib/              # api.ts, estado.svelte.ts, componentes
│   ├── src/routes/           # +layout, / (Panorama), set, entorno, pares, run, corpus
│   ├── scripts/dev.mjs       # orquesta uvicorn + vite
│   └── package.json
├── tests/
│   ├── test_pipeline_sin_modelo.py   # 118 aserciones, sin GPU ni insightface
│   └── test_api.py                   # ~90 aserciones con TestClient
├── scripts/
│   ├── arrancar_app.bat      # doble clic → API + tablero
│   ├── indexar_corpus.bat    # la corrida larga, sin app
│   ├── ver_totales.bat       # cobertura al instante
│   └── gif_persona.py        # GIF con los rostros de una persona del corpus
├── data/                     # fotos por persona (GITIGNORED, sólo .gitkeep)
├── manifests/                # sólo ejemplo.json versionado
├── out/                      # GITIGNORED: index.sqlite, embeddings/, *.csv
├── models/                   # GITIGNORED: pesos .onnx (~325 MB)
├── requirements.txt
├── setup.sh
├── README.md
├── .gitignore
└── .gitattributes
```

### Qué NO se versiona y por qué

```gitignore
data/**          # "NUNCA versionar imágenes de personas. El consentimiento cubre el
                 #  experimento, no un repo git perpetuo."  (se dejan pasar los .gitkeep
                 #  para que la estructura exista al clonar)
manifests/*      # sus rutas llevan nombres de archivo reales → mismo problema de privacidad
out/*            # regenerable desde data/ + manifests/
models/          # ~300 MB, licencia no comercial
```

`.gitattributes` fuerza `* text=auto eol=lf`:

> *"Este repo se AUTORA en Windows y se EJECUTA en Linux. Sin esto, un clone con
> core.autocrlf=true deja setup.sh con CRLF, y Ubuntu responde:
> `bash: ./setup.sh: /usr/bin/env bash^M: bad interpreter`"*

---

## 4. `facid/` — el núcleo

### 4.1 Grafo de dependencias internas

```
                         cli.py  (argparse; 8 subcomandos, imports PEREZOSOS)
                            │
        ┌───────────┬───────┴────────┬──────────────┬─────────────┐
   doctor       extract         run-manifest    indexar-corpus  calibrate
        │           │                 │               │              │
        v           v                 v               v              v
    runtime.py → extract.py  →   harness.py  →   busqueda.py    calibrate.py
        │           │   │            │ │             │ │             │
        │           │   v            │ v             │ v             v
        │           │ compare       │ store.py ←─────┘ store.py  dependencia.py
        │           v               v                               │
        │        errors.py       compare.compare                    │
        v           util.py                                         │
     config.py                         calibrate.punto_operacion ←──┘
                                       (ciclo roto con import diferido)
```

**El ciclo `calibrate ⇄ dependencia` es intencional** y se rompe con imports diferidos dentro de
las funciones: `calibrar()` importa `estructura`/`jackknife_por_persona`, y
`jackknife_por_persona()` importa `punto_operacion`. No muevas código para "arreglarlo": la
separación conceptual (estadística vs. estructura de dependencia) es deliberada.

**Orden de construcción recomendado:**
`util` → `errors` → `config` → `compare` → `decide` → `extract` → `runtime` → `store` →
`harness` → `calibrate` → `dependencia` → `busqueda` → `historial` → `cli`.

### 4.2 `util.py` (25 líneas)

```python
def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str
def utc_now_iso() -> str   # datetime.now(timezone.utc).isoformat(timespec="seconds")
```

### 4.3 `errors.py` (47 líneas)

```python
class ErrorCode:
    FILE_NOT_FOUND    = "FILE_NOT_FOUND"
    UNREADABLE_IMAGE  = "UNREADABLE_IMAGE"
    NO_FACE           = "NO_FACE"
    MULTIPLE_FACES    = "MULTIPLE_FACES"
    INVALID_EMBEDDING = "INVALID_EMBEDDING"

DESCRIPCIONES: dict[str, str] = { ... }   # texto humano por código

class FacePolicy:
    STRICT  = "strict"    # >1 rostro → MULTIPLE_FACES (default)
    LARGEST = "largest"   # toma el de mayor área y lo anota en face_selection
    TODAS   = (STRICT, LARGEST)
```

Sobre `FacePolicy`: *"El handoff es explícito: no adivinar. Cualquiera de las dos ramas es
aceptable siempre y cuando la ambigüedad quede registrada, nunca silenciada."*

### 4.4 `config.py` (50 líneas)

| Constante | Valor / env |
|---|---|
| `DATA_DIR` | `$FACID_DATA` o `REPO_ROOT/data` |
| `OUT_DIR` | `$FACID_OUT` o `REPO_ROOT/out` |
| `EMBEDDINGS_DIR` | `OUT_DIR/embeddings` |
| `INDEX_DB` | `OUT_DIR/index.sqlite` — **compartido por `EmbeddingStore` e `HistorialStore`** |
| `CORPUS_DIR` | `$FACID_CORPUS` o `r"C:\Moibe\code\chaturlist\rostros"` (específico de esa máquina) |
| `MODEL_ROOT` | `$FACID_MODEL_ROOT` o `REPO_ROOT` (pesos dentro del repo → hasheables) |
| `MODEL_PACK` | `$FACID_MODEL_PACK` o `"buffalo_l"` |
| `ALLOWED_MODULES` | `("detection", "recognition")` — excluye landmarks 3D y genderage |
| `DET_SIZE` | `(640, 640)` — **parte de la llave de caché** |
| `DEFAULT_FACE_POLICY` | `FacePolicy.STRICT` |
| `DEFAULT_DEVICE` | `$FACID_DEVICE` o `"cuda"` |

Las env vars existen *"para poder apuntar a otro set (o a un temporal en las pruebas) sin tocar
el codigo ni mover fotos de lugar"* — y son justo lo que usan las pruebas.

### 4.5 `compare.py` (41 líneas) — etapa 2

```python
EMBEDDING_DIM = 512

def l2_normalize(v: np.ndarray) -> np.ndarray     # ValueError si norma 0 o no finita
def compare(a: np.ndarray, b: np.ndarray) -> float
    # ValueError si shapes distintos o size 0
    # return max(-1.0, min(1.0, float(np.dot(l2_normalize(a), l2_normalize(b)))))
```

Renormaliza **siempre**, aunque los persistidos ya vengan unitarios: *"si alguien pasa un vector
crudo el resultado debe seguir siendo coseno y no un producto punto con escala arbitraria"*.
El clamp *"amarra el redondeo de float32 dentro del rango teórico"*.

### 4.6 `decide.py` (19 líneas)

```python
def decide(score: float, threshold: float) -> bool:
    if not (-1.0 <= threshold <= 1.0):
        raise ValueError(f"Threshold fuera de rango [-1,1]: {threshold}")
    return float(score) >= float(threshold)
```

### 4.7 `extract.py` (196 líneas) — etapa 1 ⭐

```python
def extract_embedding(image_path: str | Path, runtime, *,
                      face_policy: str = DEFAULT_FACE_POLICY,
                      reintentar_con_margen: bool = True) -> dict[str, Any]
```

`runtime` es parámetro *"para no re-cargar 300 MB de ONNX por imagen, y para que la huella del
entorno sea la misma en toda la corrida"*.

**Forma completa del dict de retorno:**

```python
{
  "embedding":        np.ndarray(512,) float32 unitario | None,
  "bbox":             [x, y, w, h] | None,       # ¡NO x1,y1,x2,y2! el encargo pide x,y,w,h
  "det_score":        float | None,
  "n_faces_detected": int,
  "error":            str | None,                # ErrorCode
  "error_message":    str | None,
  "face_selection":   "unico" | f"mayor_area_de_{n}" | None,
  "all_det_scores":   list[float] | None,        # round(x, 6)
  "image_sha256":     str | None,
  "source_path":      str | None,
  "margen_agregado":  float,                     # 0.0 | 0.5 | 1.0
  "exif_orientation_applied": bool,              # sólo si se leyó la imagen
}
```

#### El reintento con margen — la feature más importante del proyecto ⭐

```python
MARGENES_REINTENTO = (0.5, 1.0)
LADO_MAX_PARA_REINTENTO = 400
```

> *"Un detector de rostros necesita CONTEXTO alrededor de la cara: esta entrenado para
> encontrarla dentro de una escena, no para confirmar un recorte que ya viene pegado a la cara.
> Medido sobre este mismo pipeline, con el MISMO rostro y el mismo tamaño final, un recorte con
> 0-25% de margen da NO_FACE y con 50% se detecta sin problema.*
>
> *Eso hace fallar cualquier corpus de recortes ya hechos por otra herramienta (que detecto
> bien, pero sobre el cuadro completo). Rellenar el borde devuelve el contexto que el recorte
> quito."*

```python
def _detectar_con_margen(img, runtime, margen: float):
    h, w = img.shape[:2]
    mx, my = int(w * margen), int(h * margen)
    grande = cv2.copyMakeBorder(img, my, my, mx, mx, cv2.BORDER_REPLICATE)
    faces = runtime.app.get(grande)
    for f in faces:   # bbox de vuelta al sistema de la imagen ORIGINAL
        f.bbox = np.asarray(f.bbox, dtype=np.float32) - np.array([mx, my, mx, my], np.float32)
    return faces
```

Dos decisiones:
- **`BORDER_REPLICATE` y no relleno negro**: *"una franja negra dura mete bordes artificiales
  fuertes justo donde el detector busca contornos. Replicar el pixel del borde es mas neutro."*
- **El bbox vuelve a coordenadas originales**: *"el bbox que se persiste debe seguir siendo
  valido sobre el archivo real, no sobre un lienzo temporal que no existe en disco."*

`LADO_MAX_PARA_REINTENTO = 400`: *"Arriba de esto la imagen ya trae contexto de sobra: si ahi no
hay rostro, rellenar no lo va a inventar y solo cuesta dos detecciones mas por imagen."*

**Ver §9.1 para el impacto medido: el 90% del corpus real sólo existe gracias a esto.**

#### Lectura de imagen con doble camino

```python
img = cv2.imread(str(path), cv2.IMREAD_COLOR)       # respeta EXIF
if img is None:                                      # fallback para rutas no-ASCII (Windows)
    buf = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)        # NO respeta EXIF
```

> *"cv2.imread respeta la orientacion EXIF; cv2.imdecode NO. Importa: una foto de celular en
> vertical mal rotada suele terminar en NO_FACE, y el fallback lo dejaria pasar sin avisar. Por
> eso se reporta cual de los dos se uso."* (campo `exif_orientation_applied`)

#### Flujo

1. `face_policy` inválida → **raise ValueError** (error de programación, no de datos).
2. No existe → `FILE_NOT_FOUND` (sin sha256).
3. `sha256_file` → se adjunta a todos los retornos siguientes.
4. No se pudo decodificar → `UNREADABLE_IMAGE`.
5. `runtime.app.get(img)`; si vacío **y** `max(shape[:2]) <= 400` → reintenta con 0.5 y luego 1.0.
6. `n == 0` → `NO_FACE`. `n == 1` → `face_selection = "unico"`.
7. `n > 1` + `strict` → `MULTIPLE_FACES` (registra conteo y todos los `det_score`).
8. `n > 1` + `largest` → mayor área, `face_selection = f"mayor_area_de_{n}"`.
9. Embedding: prefiere `normed_embedding`, cae a `embedding`; valida finitud; `l2_normalize`.

### 4.8 `runtime.py` (268 líneas) — el provider REAL ⭐

```python
class ProviderError(RuntimeError): ...
def preload_cuda_libs() -> list[str]
@dataclass class EnvFingerprint: ...   # 16 campos
@dataclass class FaceRuntime:
    app; fingerprint
    # properties: rec_model_file, rec_model_sha256, det_model_file,
    #             det_model_sha256, provider_activo
def load_runtime(device: str = "cuda", require_gpu: bool | None = None,
                 verbose: bool = True) -> FaceRuntime
```

**El chequeo que importa** (no se confía en `get_available_providers()`):

```python
activos: dict[str, list[str]] = {}
for taskname, modelo in app.models.items():
    sess = getattr(modelo, "session", None)
    if sess is not None:
        activos[taskname] = list(sess.get_providers())
```

`preload_cuda_libs()` (sólo Linux) carga las `.so` de las ruedas `nvidia-*` con
`ctypes.CDLL(..., RTLD_GLOBAL)` **antes** de importar onnxruntime, en este orden:

```python
prioridad = ("cublasLt", "cublas", "cudart", "cufft", "curand",
             "cusparse", "cusolver", "cudnn")
```

> *"cublasLt antes que cublas, cublas antes que cudnn: si se cargan al revés el primer intento
> falla por símbolos sin resolver."* Hace **3 pasadas** porque *"una .so puede depender de otra
> que aún no se ha cargado"*.

`_onnxruntime_package_name()` recorre `importlib.metadata.distributions()` para distinguir
`onnxruntime` de `onnxruntime-gpu` (**ambos importan como `onnxruntime`**) y detectar el caso
patológico de tenerlos **los dos** conviviendo en el venv.

También hashea **todos** los `.onnx` del `model_dir`: *"la etiqueta del pack puede mentir, el
hash no"*.

### 4.9 `store.py` (340 líneas) — la caché ⭐

```python
def activar_wal(conn) -> None   # función de módulo, la usa también historial.py
class EmbeddingStore:
    def __init__(self, db_path=INDEX_DB, emb_dir=EMBEDDINGS_DIR)
    def sha_de(self, ruta: Path) -> str                      # stat cache
    def buscar(self, image_sha256, model_pack, rec_model_sha256,
               det_size, face_policy) -> sqlite3.Row | None
    def buscar_fallo(self, ...) -> sqlite3.Row | None
    def cargar_embedding(self, fila) -> np.ndarray
    def guardar(self, resultado, runtime, face_policy) -> Path
    def registrar_fallo(self, resultado, runtime, face_policy) -> None
    def resumen(self) -> dict
```

#### WAL — el bug concreto que arregla

```python
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=NORMAL")
```

> *"En el journal por defecto, una escritura abierta bloquea CUALQUIER lectura. Con una
> indexacion de horas escribiendo casi sin pausa — ademas por lotes, que mantiene la transaccion
> abierta a proposito — eso dejaba al API entero devolviendo "database is locked" en /cobertura
> y en el explorador. En WAL, lectores y escritor no se estorban.*
>
> *Es una propiedad del ARCHIVO, no de la conexion: basta con que alguien lo ponga una vez."*

`synchronous=NORMAL`: *"con WAL sigue siendo seguro ante caidas de la aplicacion, y evita un
fsync por commit. Con lotes de miles de fotos ese fsync domina el tiempo."*

`timeout=30.0` en todas las conexiones: *"ya no hay un solo escritor… Sin esto, cualquiera de
los dos revienta al instante con 'database is locked' en vez de esperar su turno."*

#### Stat cache

> *"Recorrer un corpus grande ya indexado costaba leer y hashear CADA archivo solo para
> descubrir que ya estaba en cache — decenas de miles de lecturas completas de disco por
> corrida. Un stat() cuesta microsegundos y responde lo mismo en la practica."*

Commit **por lotes de 50**: *"50 y no 500: entre commits la transaccion de escritura queda
ABIERTA. Con lotes grandes eso son varios segundos de lock por lote."*

#### Caché de fallos

```python
_FALLOS_INDEPENDIENTES_DE_POLICY = (ErrorCode.NO_FACE, ErrorCode.UNREADABLE_IMAGE)
```

> *"Fallos donde el resultado NO depende de face_policy: cero rostros o un archivo corrupto
> siguen siendo lo mismo sin importar que politica este activa. MULTIPLE_FACES SI depende: bajo
> 'strict' falla, bajo 'largest' el mismo archivo podria tener exito."*

Evita volver a correr el detector sobre imágenes que ya se sabe que fallan. En corpus de 100k+
fotos esto es la diferencia entre horas y minutos al reindexar (ver §9.2).

#### Migraciones

Patrón `PRAGMA table_info(tabla)` → si falta, `ALTER TABLE ... ADD COLUMN`. Se usa para
`embeddings.margen_agregado` y `fallos.rec_model_sha256`. Las filas viejas quedan en NULL:
*"que es honesto: de esas no sabemos si hizo falta margen porque se extrajeron antes de que
existiera la idea"*.

### 4.10 `harness.py` (439 líneas) — manifiesto ⇄ CSV

**La corrida en dos pasadas:**

> *"1. extraccion — cada imagen UNICA se procesa una sola vez (y se cachea)*
> *2. comparacion — los pares se resuelven contra los embeddings ya guardados*
> *Por eso agregar pares nuevos a un manifiesto no reprocesa las imagenes viejas."*

```python
EXTENSIONES = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
MODO_ANCLA  = "ancla"
MODO_TODOS  = "todos"
ProgresoCB  = Callable[[int, int, str, str], None]   # (actual, total, archivo, etapa)

class ManifestError(ValueError): ...

def cargar_manifiesto(path) -> list[dict]
def imagenes_unicas(pares) -> list[Path]
def run_manifest(manifest_path, runtime, csv_out, *, face_policy, force,
                 verbose, on_progreso) -> dict
def descubrir_personas(data_dir) -> dict[str, list[Path]]
def init_manifest(data_dir, salida, *, modo, excluir, verbose) -> dict
```

`imagenes_unicas` está expuesta aparte *"porque quien reporta progreso necesita el total ANTES
de arrancar el hilo que extrae, para no mostrar una barra en 0/0 mientras carga el modelo"*.

La comparación emite **un solo** aviso de cambio de etapa: *"incluso miles de pares se resuelven
en el orden de un segundo, asi que no amerita progreso por par"*.

#### Los dos modos de manifiesto

| Modo | match | non-match |
|---|---|---|
| `ancla` (default) | `fotos[0]` contra cada una de `fotos[1:]` | sólo ancla contra ancla |
| `todos` | `itertools.combinations(fotos, 2)` | producto cartesiano completo |

> *"modo 'todos': Da muchos mas pares SIN agregar informacion nueva (salen de las mismas fotos),
> asi que estrecha los intervalos de confianza sin justificarlo. Usalo para explorar, no para
> reportar un threshold."*

`descubrir_personas`: *"Una subcarpeta = una persona. La identidad la da la carpeta, no el
nombre del archivo. Ordenado alfabeticamente para que correr esto dos veces produzca el mismo
manifiesto."*

`init_manifest` imprime una advertencia pedagógica al terminar:

> *"Con {n} pares non-match, la FMR mas chica que vas a poder MEDIR es 1/{n}. Si necesitas
> resolucion mas fina, lo que hace falta son mas PERSONAS, no mas pares."*

### 4.11 `calibrate.py` (568 líneas) — el análisis ⭐

```python
ALPHA = 0.05

def clopper_pearson(k: int, n: int, alpha=ALPHA) -> tuple[float, float]
def cargar_scores(csv_path) -> dict
def describir(v) -> dict
def fmr_fnmr(match, nonmatch, t: float) -> dict
def barrido(match, nonmatch, inicio=0.0, fin=1.0, paso=0.01) -> list[dict]
def eer(match, nonmatch) -> dict | None
def zona_traslape(match, nonmatch) -> dict
def d_prime(match, nonmatch) -> float | None
def punto_operacion(match, nonmatch, *, objetivo_fmr=None, objetivo_fnmr=None) -> dict | None
def histograma_ascii(match, nonmatch, bins=24, ancho=46) -> str
def histograma_png(match, nonmatch, destino, t_eer=None) -> Path | None
def calibrar(csv_path, out_dir, *, paso=0.01, verbose=True) -> dict
```

**Clopper-Pearson** vía `scipy.stats.beta.ppf`, con fallback a **Wilson** si no hay scipy
(*"menos exacto pero no colapsa en k=0"*, `z = 1.959963984540054`).

> *"Exacto en el sentido de conservador: la cobertura real es >= 1-alpha. Es el correcto para N
> chico, donde la aproximacion normal miente feo (y con k=0 directamente colapsa a [0,0], que
> seria una mentira grave aqui)."*

**Sólo entran filas con `pair_ok=True`:** *"Un par sin score no es un score de 0: incluirlo
contaminaria la distribucion con un fallo de deteccion."*

**`punto_operacion` y la monotonía:**

> *"FMR es no-creciente en t y FNMR es no-decreciente, asi que: objetivo de FMR → el t MAS CHICO
> que lo cumple; objetivo de FNMR → el t MAS GRANDE."*

```python
resolucion   = 1.0 / nonmatch.size
insuficiente = 0 < objetivo_fmr < resolucion
```

`_candidatos()` no usa la rejilla de 0.01 sino *"los valores observados"* más los puntos medios
entre contiguos: *"el barrido de 0.01 es para la tabla que pide el handoff; para elegir el punto
de operacion se usa esta rejilla, que no se salta ningun cruce"*.

**Estructura del reporte de texto** (preservarla: es el entregable principal de la CLI):

```
========================================================================
CALIBRACION — {archivo}.csv
========================================================================

0) COMPOSICION DEL SET          ← pares/fotos/personas, reuso, contradicciones, providers
1) MISMA PERSONA (match)        ← n, rango, media, mediana, std, p25, p75
2) PERSONAS DISTINTAS           ← idem
3) TRASLAPE                     ← zona o brecha, d', histograma ASCII
4) PUNTOS DE OPERACION          ← tabla EER + FMR<=10/5/1/0% + FNMR<=10/5/0%, con IC95%
   FRAGILIDAD                   ← jackknife por persona
5) BARRIDO 0.00 -> 1.00         ← tabla cada 0.05 en pantalla; CSV completo a disco
```

Objetivos literales: FMR `(0.10, 0.05, 0.01, 0.0)`, FNMR `(0.10, 0.05, 0.0)`.
Umbral de alarma del jackknife: rango > `0.05` → *"el resultado lo esta decidiendo una persona
en particular, no tu sistema"*.

Advertencia cuando **no** hay traslape: *"separacion limpia con N chico casi siempre significa
que al set le faltan casos dificiles, no que el sistema sea perfecto"*.

Archivos que escribe: `reporte_calibracion.txt`, `sweep_fmr_fnmr.csv`, `histograma.png`.

### 4.12 `dependencia.py` (177 líneas)

> *"Los intervalos Clopper-Pearson asumen que cada par es una observacion independiente. En un
> set de verificacion facial eso es falso… Este modulo no arregla el intervalo (con 3-4 personas
> no hay forma honesta de hacerlo). Hace algo mas util: mide y declara la dependencia."*

```python
class _UnionFind: ...   # con compresión de caminos
def estructura(filas_match, filas_nonmatch) -> dict
def jackknife_por_persona(filas_match, filas_nonmatch, est, objetivo_fmr=0.0) -> list[dict]
```

**Las identidades salen de los propios pares por transitividad** (union-find sobre los pares
match). Eso permite detectar **contradicciones de etiquetado**: un par marcado
`same_person: false` entre dos fotos que los pares match conectan como la misma persona.

`_clave_img` prefiere el sha256 pero lo valida (≥8 chars hex) antes de confiar en él:
*"un CSV escrito a mano con la columna rellenada de cualquier cosa colapsaria fotos distintas en
una sola clave, y el conteo de identidades saldria mal SIN avisar"*.

El nombre de la persona sale de su **carpeta** (`data/yo/01.jpg` → `yo`).

### 4.13 `busqueda.py` (289 líneas) — Run (1:N)

```python
ProgresoIndexCB = Callable[[dict[str, Any]], None]

def descubrir_corpus(corpus_dir, *, limite_carpetas=None, limite_por_carpeta=None) -> dict
def indexar_corpus(corpus_dir, runtime, *, limite_carpetas, limite_por_carpeta,
                   face_policy, on_progreso, pausable, cancelable) -> dict
def buscar(query_paths, corpus_dir, runtime, *, limite_carpetas, limite_por_carpeta,
           face_policy, top_n=15) -> dict
```

**La separación en dos pasos es LA decisión del módulo:**

> *"indexar_corpus() — SOLO extrae y cachea. Es lo lento.*
> *buscar() — compara contra lo que YA esta en cache. Es casi gratis, pero NO extrae nada del
> corpus que no se haya indexado antes."*

**`0` significa sin límite**, no "cero carpetas":

> *"interpretarlo literal como 'las primeras cero carpetas' hacia que la corrida terminara al
> instante sin indexar nada y sin avisar por que."*

**Pausado y cancelado** con `threading.Event`:

> *"`pausable`: indexar y buscar() compiten por el mismo CPU (ambos usan el modelo); sin esto,
> una busqueda disparada mientras el corpus se indexa se queda muerta de hambre.*
> *`cancelable`: detenerse en el siguiente punto seguro (entre fotos, nunca a mitad de una
> extraccion) y devolver lo que ya se alcanzo a guardar."*

**El consolidado por persona** — dos decisiones:

> *"Se agrega ANTES de recortar a top_n: si se consolidara sobre los top_n ya recortados, una
> persona quedaria fuera del consolidado solo por no haber entrado en la lista corta de una de
> las consultas."*
>
> *"Se ordena por PROMEDIO y no por mejor score a proposito: un candidato con 0.30/0.29/0.31
> contra tres referencias es mucho mas creible que uno con 0.35/0.05/0.02, y ordenar por el
> maximo pondria al segundo primero. El maximo se reporta igual, para no esconderlo."*

### 4.14 `historial.py` (516 líneas)

Vive en el **mismo** `index.sqlite` que `EmbeddingStore`, pero separado conceptualmente:

> *"EmbeddingStore responde '¿ya tengo el embedding de esta imagen?'. Esto responde otra
> pregunta: '¿que he hecho hasta ahora?'. Mezclarlas haria que la tabla de embeddings cargue con
> dos responsabilidades."*

Tablas: `corridas`, `busquedas`, `coincidencias`, `consolidado`, `corpus_registrados`
(ver §8.2 para el SQL literal).

`_bootstrap_corpus_default()` — la sutileza más delicada del módulo:

> *"El str(CORPUS_DIR) de aqui tiene que ser BYTE A BYTE el mismo que ya esta en esas filas:
> ambos salen de la misma expresion de config.py (expanduser(), sin resolve())."*

`cobertura()` cuenta por prefijo con `substr()` **y no `LIKE`**: *"los nombres de carpeta del
corpus traen '_' y '%', que LIKE interpretaria como comodines"*.

`ultima_corrida_sin_limites()` exige `COALESCE(limite_carpetas,0)=0 AND
COALESCE(limite_por_carpeta,0)=0 AND fotos_vistas IS NOT NULL` **y** filtro por `corpus_dir`:

> *"una corrida limitada a 3 carpetas vio 12 fotos, y presentarlo como el total del corpus es
> simplemente falso… Sin el filtro por corpus_dir, indexar un segundo corpus haria que el
> denominador del PRIMERO se calculara con el tamaño del segundo."*

`olvidar_corpus()` **no borra nada** de lo indexado: *"corpus_dir es el string, no una FK, asi
que volver a registrar la MISMA ruta despues recupera toda su cobertura e historial intactos"*.

### 4.15 `cli.py` (415 líneas)

> *"Los imports del modelo son perezosos a proposito: `facid calibrate` trabaja sobre el CSV y
> no debe exigir insightface, onnxruntime ni GPU. Asi el analisis se puede correr en la laptop
> aunque la extraccion haya ocurrido en otra maquina."*

| comando | args | flags propios |
|---|---|---|
| `doctor` | — | flags modelo, `--json ARCHIVO` |
| `extract` | `images+` | flags modelo, `--force` |
| `compare` | `img_a img_b` | flags modelo, `--force`, `--threshold` |
| `init-manifest` | `data_dir?` (def. `data`) | `-o` (def. `manifests/mi_set.json`), `--modo {ancla,todos}` |
| `run-manifest` | `manifest` | `-o` (def. `out/scores.csv`), flags modelo, `--force` |
| `indexar-corpus` | `corpus_dir?` | flags modelo, `--limite-carpetas`, `--limite-por-carpeta`, `--cada` (def. 5.0) |
| `cobertura` | `corpus_dir?` | — |
| `calibrate` | `csv` | `-o/--out-dir`, `--paso` (def. 0.01) |

Flags de modelo compartidos: `--device {cuda,cpu}`, `--allow-cpu-fallback`,
`--face-policy {strict,largest}`.

Códigos de salida: `0` éxito · `1` error · `2` `ManifestError`/corpus inexistente ·
`130` Ctrl+C.

`indexar-corpus` reporta **por tiempo, no por conteo**: *"Una linea por foto serian 90 mil
lineas… con la cache tibia pasan miles de fotos por segundo"*. Y Ctrl+C *"no debe verse como un
crash: lo ya guardado sigue en la cache y la proxima corrida retoma desde ahi"*.

---

## 5. `api/` — la capa HTTP

Un solo archivo: `api/main.py` (985 líneas) + `api/requirements.txt` + `api/README.md`.
No hay routers, ni servicios, ni modelos de dominio. **Es deliberado**: el API no tiene
lógica propia que organizar, sólo traduce HTTP ⇄ llamadas a `facid`.

### 5.1 Docstring del módulo (literal — reproducirlo tal cual)

```python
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
"""
```

### 5.2 Bootstrap

```python
REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
```

El `sys.path.insert` va **antes** de todos los imports → cada import lleva `# noqa: E402`.

```python
app = FastAPI(
    title="facid api",                       # ← firma de identidad que sondea dev.mjs
    version=facid.__version__,
    description="Capa de lectura sobre el PoC. La CLI es la fuente de verdad.",
)
```

**Lo pesado se importa DENTRO de las funciones**, no arriba: `facid.runtime`,
`facid.store`, `facid.busqueda`. Así arrancar uvicorn no carga 325 MB de ONNX y
`/health` contesta en milisegundos.

Arriba sólo lo barato: `facid`, `facid.calibrate as cal`, `facid.config`
(`DATA_DIR`, `OUT_DIR`), `facid.dependencia`, `facid.historial.HistorialStore`,
`facid.harness` (`ManifestError`, `cargar_manifiesto`, `descubrir_personas`,
`imagenes_unicas`, `init_manifest`).

### 5.3 CORS — el regex, y por qué no es una lista

```python
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1):(41[7-9]\d|51[7-9]\d|10\d\d)$",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
```

> *"El dev server de Vite corre en otro puerto, y NO siempre en el mismo: si el configurado
> esta ocupado se mueve al siguiente... Con una lista fija de origenes, ese corrimiento hace
> que el browser bloquee cada llamada por CORS, y en pantalla se ve igual que «el API esta
> apagada» — un rato perdido persiguiendo el error equivocado.*
>
> *Solo localhost/127.0.0.1: una pagina remota nunca tiene ese origen, asi que no puede
> llegarle a este API aunque conozca el puerto."*

Rangos cubiertos: **1000-1099** (el puerto fijo de este proyecto), **4170-4199** y
**5170-5199** (defaults de Vite dev/preview, por si alguien corre `vite dev` suelto).
Sólo `http`. Sólo `GET` y `POST`: no hay `DELETE` ni `PUT` en todo el API — lo
destructivo va por POST (`/api/busquedas/{id}/borrar`).

Bind: `uvicorn api.main:app --host 127.0.0.1 --port 8077`. **8077, no 8000** — en la
máquina del usuario el 8000 ya lo tenía otro proyecto.

### 5.4 Tipos de imagen declarados a mano

```python
# El tipo se declara a mano y no se deja a `mimetypes`: en Windows .webp no esta
# registrado y sale como application/octet-stream, que el browser puede negarse a
# pintar dentro de un <img>.
TIPO_IMG = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".bmp": "image/bmp", ".webp": "image/webp"}
EXT_IMG = set(TIPO_IMG)
```

### 5.5 Sandboxing de rutas ⭐

Cabecera de la sección:

> *"Rutas: todo lo que viene del cliente se ancla dentro del repo. Sin esto,
> `?ruta=../../../etc/passwd` seria un lector de archivos arbitrario, y «es local» no es
> una defensa."*

**`_dentro(base, rel) -> Path`** — el ancla básica.

```python
def _dentro(base: Path, rel: str) -> Path:
    destino = (base / rel).resolve()
    if not destino.is_relative_to(base.resolve()):
        raise HTTPException(400, f"ruta fuera de {base.name}/: {rel!r}")
    return destino
```

`resolve()` **antes** de comparar (colapsa `..` y symlinks); `is_relative_to` y no un
`startswith` de strings. Devuelve **400**, no 404: el escape es un error explícito del
cliente, distinguible de "no existe". Se usa con base `DATA_DIR`, `OUT_DIR`,
`REPO/"manifests"` y la raíz del corpus registrado.

**`_resolver_corpus(corpus_id, hist) -> Path`** ⭐ — la pieza de seguridad del multi-corpus.

```python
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
```

El corpus vive **fuera** del repo, así que `_dentro(DATA_DIR, ...)` no sirve de ancla.
La indirección por id hace que la raíz salga **siempre** de SQLite, nunca del request.
Defensa en profundidad: la raíz resuelta se pasa después a `_dentro(raiz, ruta)`.
Un id olvidado o inexistente da 404 y **nunca cae a otra ruta** (probado en `[api-11]`).

**`_resolver_foto(raw) -> str | None`** — traduce las rutas del CSV.

El CSV guarda la ruta relativa a la **carpeta del manifiesto** (`../data/yo/01.jpg`).
Se prueban bases plausibles en orden y se devuelve la primera que exista **dentro de
`data/`**; si ninguna cae ahí, devuelve `None` y el front pinta un placeholder.

```python
bases = [DATA_DIR.parent / "manifests",   # el caso normal
         DATA_DIR.parent,                 # 'data/yo/01.jpg'
         DATA_DIR,                        # 'yo/01.jpg'
         REPO / "manifests", REPO]
```

Las bases se derivan de `DATA_DIR`, no de `REPO`, para que `FACID_DATA` siga funcionando.
Último recurso: quedarse con la cola después del último `/data/` — cubre manifiestos con
rutas absolutas de otra máquina (extraer en la Ubuntu, analizar en la laptop).

El CSV es **contenido semi-confiable**: si el API devolviera su ruta tal cual, un
`../../../Windows/win.ini` dentro del CSV convertiría el pipeline en exfiltración.
Falla cerrado.

**Validación de nombre de persona** (repetida 3 veces: `/api/mover-foto`,
`/api/subir-fotos`, `/api/corpus/fotos`):

```python
if "/" in persona or "\\" in persona or persona in ("", ".", ".."):
    raise HTTPException(400, f"nombre de persona invalido: {persona!r}")
```

Es un **nombre de carpeta**, no una ruta. Sin esto `"../../"` sería un destino válido
para el rename.

**Nombre de archivo subido**: `nombre = Path(archivo.filename or "").name` — un
`filename` multipart malicioso se reduce a su basename.

**`_a_ruta_de(base, source_path)`**: absoluta → relativa a `base`, o `None`. Las filas
de SQLite que ya no caen dentro del corpus **se omiten** de la respuesta.

### 5.6 Los 26 endpoints

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/` | `{name, version}` — firma de identidad que sondea `dev.mjs` |
| GET | `/health` | sonda de arranque |
| GET | `/api/personas` | carpetas de `data/` con sus fotos. No toca el modelo |
| GET | `/api/foto?ruta=` | sirve una imagen de `data/` (`FileResponse`) |
| GET | `/api/csvs` | CSVs de `out/`, **filtrando los `sweep_*`** (son salida, no entrada) |
| GET | `/api/resultados?csv=` | el análisis completo en JSON |
| GET | `/api/tasas?csv=&threshold=` | FMR/FNMR con IC en un threshold exacto |
| GET | `/api/entorno?device=` | `facid doctor` en JSON. **Carga el modelo** |
| GET | `/api/store` | resumen del índice SQLite *(definido, nunca consumido)* |
| POST | `/api/manifiesto` | `init_manifest`, con `excluir: list[str]` |
| POST | `/api/corrida` | `run_manifest` en un hilo. 409 si ya hay una |
| GET | `/api/corrida/estado` | lo que sondea la barra de progreso |
| POST | `/api/mover-foto` | rename real en `data/`. 409 si colisiona |
| POST | `/api/subir-fotos` | multipart → `data/<persona>/`. Sufijo `_2` en colisión |
| GET | `/api/corpus/registrados` | `{"corpus": [...]}`, `ORDER BY id` |
| POST | `/api/corpus/registrar` | 400 nombre vacío / ruta inexistente · 409 ruta repetida |
| POST | `/api/corpus/{id}/renombrar` | 400 nombre vacío · 404 id *(definido, nunca consumido)* |
| POST | `/api/corpus/{id}/olvidar` | quita del registro, **no borra lo indexado** |
| GET | `/api/corpus/resumen?corpus_id=` | `{existe, corpus_dir, n_carpetas}` — conteo barato |
| GET | `/api/corpus/foto?corpus_id=&ruta=` | igual que `/api/foto` pero sobre el corpus |
| POST | `/api/corpus/indexar` | hilo aparte. 409 si ya hay. 404 corpus_id **síncrono** |
| GET | `/api/corpus/indexar/estado` | avance con desglose caché/nuevas |
| POST | `/api/corpus/indexar/detener` | `_cancelar_indexar.set()`. 409 si no hay nada |
| POST | `/api/corpus/buscar` | **síncrono**: compara contra lo ya indexado |
| GET | `/api/corpus/cobertura?corpus_id=` | de SQLite, no del disco |
| GET | `/api/corpus/fotos` | página filtrable (`estado`, `persona`, `solo_con_margen`, `offset`, `limite`) |
| GET | `/api/corpus/personas?corpus_id=` | desglose por carpeta |
| GET | `/api/busquedas?limite=&corpus_id=` | historial, filtrado por **`corpus_dir` exacto** |
| GET | `/api/busquedas/{id}` | relee del SQLite **con la misma forma que `buscar()`** |
| POST | `/api/busquedas/{id}/borrar` | 404 si no existe |

**`/api/resultados` NO llama a `calibrate.calibrar()`.** Esa escribe PNG + sweep CSV +
reporte de texto como efecto secundario, y un GET no debe tener efectos secundarios.
Arma la respuesta con las primitivas: `cal.cargar_scores`, `cal.describir`,
`cal.zona_traslape`, `cal.d_prime`, `cal.eer`, `cal.barrido`, `cal.punto_operacion`,
`cal._providers_usados`, `dependencia.estructura`, `dependencia.jackknife_por_persona`.
**Mismo código, sin efectos secundarios.**

Detalles que cuestan descubrir de nuevo:

- `POST /api/manifiesto`: `set(p.excluir) or None` — lista vacía ⇒ `None`, no un set vacío.
- `POST /api/corrida`: toda la validación (sandbox, 404 manifiesto, `ManifestError`)
  ocurre **síncrona, antes de arrancar el hilo**, para que los errores salgan en la
  respuesta del POST. El `total` inicial viene de `imagenes_unicas(pares)` — por eso
  esa función está expuesta aparte en el harness: *"quien reporta progreso necesita el
  total ANTES de arrancar el hilo que extrae, para no mostrar una barra en 0/0 mientras
  carga el modelo"*.
- `POST /api/mover-foto`: mismo origen y destino → **200** `{"movido": False, "motivo":
  "ya esta en esa persona"}`. Un no-op explícito es un resultado válido, no un error.
  Destino ya existente → **409**, *"mejor fallar explicito que perder una foto porque dos
  personas usaban el mismo nombre de archivo"*.
- `POST /api/subir-fotos`: colisión → sufijo `_2`, `_3`… *"es un dropbox de subida, no un
  rename explicito — preservar las tres fotos que arrastraste importa mas que el nombre
  exacto de cada una"*. 415 si la extensión no está en `EXT_IMG`.
- `POST /api/corpus/registrar` ⭐:
  ```python
  # expanduser() y no resolve(): asi la ruta queda en la MISMA forma en que
  # descubrir_corpus() arma source_path (via os.scandir sobre esta raiz
  # literal), que es justo contra lo que despues hace prefix-match
  # cobertura(). Un resolve() aqui podria diferir en mayusculas/symlinks y
  # romper ese match en silencio.
  ruta = Path(p.ruta).expanduser()
  ```
  Los **tres** lugares que producen una ruta de corpus (`config.CORPUS_DIR`, este
  endpoint, `_bootstrap_corpus_default`) tienen que dar el mismo string **byte a byte**.
- `GET /api/corpus/resumen` ⭐: `os.scandir`, no `Path.iterdir()+is_dir()`.
  *"is_dir() hace un stat POR CARPETA, mientras que scandir trae el tipo en la propia
  entrada del directorio. Con un corpus de ~47 mil carpetas esto era 5.5s"* → 0.225s.
- `GET /api/corpus/fotos`: `estado` inválido da **422** (validación Pydantic por
  `pattern=`), `persona` inválida da **400**. `total` es el total del **filtro**, no de
  la página.
- `GET /api/busquedas`: filtra por `corpus_dir` **exacto**, no por `corpus_id` — las
  filas anteriores al registro tienen `corpus_id` NULL pero sí `corpus_dir`.
- `GET /api/busquedas/{id}`: devuelve **la misma forma** que una búsqueda recién hecha,
  explícitamente *"para que el front pinte un historial y una busqueda recien hecha con
  el mismo codigo en vez de dos caminos que se pueden separar"*.

### 5.7 Concurrencia ⭐ — dos jobs, dos Events

Dos jobs globales independientes, cada uno con lock + dict, más dos `threading.Event`
que sólo aplican al indexado.

**Job A — corrida de manifiesto (Labs)**

```python
# La corrida real (cargar ~300 MB de ONNX y extraer cada foto) puede tardar
# minutos con sets grandes, y un solo POST bloqueante no tiene forma de avisar
# progreso mientras tanto. Se lanza en un hilo aparte; este dict, detras de un
# lock, es el unico canal entre ese hilo y los GET que preguntan como va. Un
# dict global alcanza porque el uso real es UN usuario local corriendo UNA
# cosa a la vez, no una cola de trabajos concurrentes.
_corrida_lock = threading.Lock()
_corrida_estado = {"en_curso": False, "etapa": "", "actual": 0, "total": 0,
                   "archivo": "", "resultado": None, "error": None}
```

Los GET devuelven **`dict(...)` (copia superficial)** dentro del lock, nunca la
referencia viva.

**Job B — indexado de corpus (Run)** — mismo patrón, dict más rico:

```python
_indexar_estado = {"en_curso": False, "etapa": "",
                   "corpus_id": None, "corpus_nombre": None,
                   "actual": 0, "total": 0, "archivo": "",
                   # Desglose del avance: sin esto, el contador corriendo de 1 a 85k se ve
                   # igual esté saltando cache o extrayendo de verdad. Y de lo nuevo, cuanto
                   # salio con rostro y cuanto no.
                   "en_cache": 0, "nuevas": 0, "nuevas_ok": 0, "nuevas_fallidas": 0,
                   "resultado": None, "error": None}
```

`corpus_id`/`corpus_nombre` están ahí *"para que el front pueda decir «indexando
‹nombre›» aunque el usuario haya cambiado mientras tanto el corpus activo en el
selector"*.

**Dos lecciones duramente ganadas, en el cuerpo del hilo B:**

```python
# El try envuelve TODO, incluido abrir el historial. Cuando el `with
# HistorialStore()` quedaba fuera, un fallo al abrirlo (p.ej. "database
# is locked") mataba el hilo sin pasar por el finally: en_curso se
# quedaba en true para siempre, la pantalla decia "Cargando el
# modelo…" indefinidamente y el candado rechazaba cualquier corrida
# nueva con 409. Un error al arrancar tiene que verse como un error,
# no como un trabajo eterno.
```
```python
# El historial se abre DENTRO del hilo: sqlite3 no comparte
# conexiones entre hilos, y esta es la unica que escribe corridas.
```

**Los dos Events — ojo, polaridad invertida entre sí:**

```python
# Indexar y buscar compiten por el mismo CPU (ambos usan el modelo de
# reconocimiento). "set" = indexar puede avanzar; "clear" = pausado. Arranca
# en "set" (nada que pausar todavia). /api/corpus/buscar lo limpia antes de
# trabajar y lo repone al terminar, para que una busqueda dispare una pausa
# en vez de quedarse muerta de hambre esperando su turno de CPU.
_permiso_indexar = threading.Event(); _permiso_indexar.set()

# "set" = alguien pidio detener la indexacion en curso. Se limpia al arrancar
# cada job nuevo (si no, un stop viejo mataria la siguiente corrida antes de
# que empiece).
_cancelar_indexar = threading.Event()
```

- `_permiso_indexar`: **set = seguir**. `/api/corpus/buscar` hace `clear()` antes y
  `set()` en `finally` — *"se repone SIEMPRE, exito o error, para no dejar la
  indexacion pausada para siempre si esto revienta"*.
- `_cancelar_indexar`: **set = detener**. Se limpia al arrancar cada job.

Del lado del consumidor (`facid/busqueda.py::indexar_corpus`), dentro del loop por foto:

```python
while pausable is not None and not pausable.is_set():
    if cancelable is not None and cancelable.is_set():
        break
    _avisar(k - 1, "", "pausado")       # <- de aquí sale etapa="pausado"
    pausable.wait(timeout=0.5)
if cancelable is not None and cancelable.is_set():
    detenido = True
    break
```

Pausa y cancelación ocurren **entre fotos, nunca a mitad de una extracción**, y una
cancelación durante una pausa también sale del loop.

**⚠️ Dos protocolos distintos de `on_progreso` en el mismo archivo**: `/api/corrida`
pasa una función de **4 args posicionales** `(actual, total, archivo, etapa)`;
`/api/corpus/indexar` pasa una que recibe **un dict**. No unificarlos por accidente.

`daemon=True` en ambos hilos: Ctrl+C en uvicorn no se queda esperando.

---

## 6. `web/` — el tablero SvelteKit

21 archivos fuente, 6.702 líneas contando config. **Cero dependencias de runtime**:
no hay Tailwind, no hay shadcn, no hay librería de charts. El histograma y el pastel
son SVG escritos a mano; todo el CSS es `<style>` de componente más un bloque
`:global()` en el layout.

### 6.1 Configuración — lo inusual

**No existe `svelte.config.js`.** La config de SvelteKit vive inline en `vite.config.ts`:

```ts
export default defineConfig({
	// Fijo en vez del 5173 default. strictPort: false porque si algun dia esta
	// ocupado, preferimos que Vite corra en otro puerto avisando en consola a
	// que la sesion de dev truene — el CORS del API igual lo bloquearia y se
	// veria como "API apagada" hasta que alguien ajuste el regex de nuevo.
	server: { port: 1000, strictPort: false },
	plugins: [
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// adapter-static con fallback = SPA. Esta app es un tablero LOCAL que
			// lee todo del API en runtime, asi que no hay nada que renderizar en
			// servidor: sin fallback, adapter-auto intentaria prerenderizar rutas
			// que dependen de fetch al API y el build tronaria.
			adapter: adapter({ fallback: 'index.html' })
		})
	]
});
```

⚠️ Si al recrear se corre `npx sv create`, generará un `svelte.config.js` que habrá que
fusionar aquí o borrar.

`src/routes/+layout.ts` (el archivo entero):

```ts
// Tablero local puro-cliente: todo sale del API en runtime.
//
// ssr = false porque no hay nada que renderizar en servidor — y porque
// prerenderizar rutas que hacen fetch al API haria fallar el build en cualquier
// maquina donde uvicorn no este arriba, que es justamente el caso normal.
export const ssr = false;
export const prerender = false;
```

**No hay ningún `+page.ts` por ruta y no hay `load()`**: el fetch lo hacen los
componentes en `$effect`. Todo hereda `ssr=false`/`prerender=false` de la raíz.

`package.json` — devDependencies únicamente: `@sveltejs/adapter-static ^3.0.10`,
`@sveltejs/kit ^2.63.0`, `@sveltejs/vite-plugin-svelte ^7.1.2`, `svelte ^5.56.1`,
`svelte-check ^4.6.0`, `typescript ^6.0.3`, `vite ^8.0.16`.
Scripts: `dev` → `node scripts/dev.mjs`; `dev:web-only` → `vite dev`; `check` →
`svelte-kit sync && svelte-check`; `build` → `vite build`.

`app.html`: `lang="es"`, `data-sveltekit-preload-data="hover"`, wrapper
`<div style="display: contents">`.

### 6.2 `scripts/dev.mjs` (313) — el orquestador

Levanta uvicorn, espera `/health`, y **sólo entonces** lanza Vite. Ctrl+C mata las dos.
Logs prefijados con timestamp: `[api]` cian, `[web]` magenta, `[dev]` amarillo.

Overridables por env: `API_DIR` (def. `..`), `API_HOST` (`127.0.0.1`), `API_PORT`
(**8077** — *"el 8000 suele estar tomado"*), `API_HEALTH_PATH` (`/health`),
`API_ENTRYPOINT` (`api.main:app`), `API_READY_TIMEOUT_MS` (60000), `MIN_API_VERSION`.

**La pieza que vale la pena reproducir entera — `probeRunningApi()`:**

```js
/**
 * Sondea el puerto y decide si lo que contesta es NUESTRO API.
 *
 * Que /health responda 200 no alcanza: en esta máquina hay varios proyectos con
 * su propia FastAPI, y el puerto 8000 ya lo tenía otro. Sin verificar identidad,
 * el front se engancha a un API ajeno y muestra 404 o —peor— datos de otro
 * proyecto, sin que nada avise. Por eso se exige el `name` que sirve GET /.
 */
```

Dos fetches con timeout 800 ms: `/health` (¿vivo?) y `/` (¿quién eres? → `json.name`
debe ser `"facid api"`, que es el `title` de FastAPI).

**El árbol de decisión del main:**

1. Puerto ocupado por **otro** servicio → **no lo mata**. *"Alguien más tiene el puerto.
   NO se mata: no es nuestro proceso, y matar a ciegas el servicio de otro proyecto es
   peor que no arrancar."* Imprime qué `name` respondió, sugiere `API_PORT=8078 npm run
   dev` + `VITE_API_URL=http://127.0.0.1:8078`, y sale con 1.
2. Ya está arriba y **es** facid → `✓ API de facid ya estaba arriba — skip spawn`, salta
   directo a `startWeb()`.
3. Es facid pero versión vieja → `killProcessOnPort()` (*"Sólo se llega aquí con
   identidad confirmada: el proceso ES nuestro."*), espera 800 ms, respawn.
4. Sin `.venv` → mensaje con la instrucción exacta (`./setup.sh`, luego
   `pip install -r api/requirements.txt`) y sale.
5. `spawn(python, ['-m','uvicorn', ...], {env: {PYTHONUNBUFFERED: '1'}})`. stdout **y**
   stderr van a `logApi` (uvicorn loguea a stderr).
6. `waitForHealth(60000)` con reintentos cada 500 ms.
7. `startWeb()` → `spawn('npm run dev:web-only', {shell: true})` —
   *"Windows requiere shell:true para resolver .cmd/.bat (npm, vite); en POSIX no hace daño."*

`killProcessOnPort`: win32 `netstat -ano -p TCP` + `taskkill /PID <pid> /F /T`;
POSIX `lsof -ti:<port>` + `kill -9`.

### 6.3 `src/lib/api.ts` (553) — el cliente

```ts
// Cliente del API de facid. Tipado a mano contra api/main.py — si algo no
// cuadra, svelte-check lo marca en build en vez de romperse en pantalla.
//
// La URL se puede mover con VITE_API_URL. Default 127.0.0.1 (no localhost):
// en Windows 'localhost' resuelve a ::1 primero y uvicorn escucha en IPv4, lo
// que produce un ECONNREFUSED que parece "el API no arranco" cuando si arranco.
const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://127.0.0.1:8077';
```

**Dos clases de error, por diseño:**

```ts
export class ApiCaida extends Error { constructor(public causa: unknown) { super('El API no responde'); } }
export class ApiError extends Error { constructor(public status: number, public detalle: string) { super(detalle || `HTTP ${status}`); } }
```
```ts
} catch (causa) {
    // Distinguir "no hay API" de "el API dijo que no" importa: el primero se
    // arregla arrancando uvicorn, el segundo es un problema de datos.
    throw new ApiCaida(causa);
}
```

Esa distinción se propaga hasta la UI: `estado.apiCaida` (banner de primera clase en el
layout) vs `estado.error` (texto dentro de una tarjeta).

**Tres transportes**, cada uno con su timeout:

| Función | Método | Timeout | Notas |
|---|---|---|---|
| `pedir<T>(ruta, params?)` | GET | 120 s | params vía `URL.searchParams` |
| `enviar<T>(ruta, cuerpo)` | POST JSON | **30 min** (`// una corrida puede tardar`) | |
| `enviarArchivos<T>(ruta, form)` | POST multipart | 120 s | sin header: lo pone el browser con el boundary |

Los tres repiten el bloque de parse de error (`j.detail` de FastAPI, o `HTTP nnn`).
Es duplicación deliberada, no hay helper compartido.

Puntos muertos conocidos: `api.store()` y `api.renombrarCorpus()` existen y no los usa
ninguna página. `api.base` se expone sólo para que el banner de API caída imprima la URL.

### 6.4 `src/lib/estado.svelte.ts` (204) — el estado compartido

```ts
// Estado compartido entre páginas: qué CSV se está viendo y en qué threshold.
//
// El threshold vive aquí y no en cada página a propósito: mover el slider en el
// panorama y saltar a "pares" tiene que mostrar los mismos aciertos y errores.
// Si cada página tuviera el suyo, verías dos verdades distintas del mismo set.
```

Se exporta el objeto `$state` directamente — no una clase, no getters. Las páginas leen
y escriben `estado.x` libremente; `SelectorCorpus` hace `bind:value={estado.corpusActivo}`.

```ts
export const estado = $state({
	csv: 'scores.csv',
	csvs: [] as string[],
	threshold: 0.45,
	/** true = el usuario ya movió el slider; deja de auto-ajustarse al EER. */
	thresholdTocado: false,
	datos: null as Resultados | null,
	cargando: false,
	/** Mensaje de error de datos (el API respondió, pero con un problema). */
	error: null as string | null,
	/** true = uvicorn no está arriba. Es un problema distinto y se resuelve distinto. */
	apiCaida: false,
	versionApi: null as string | null,
	fotosExcluidas: leerExcluidasGuardadas(),
	recortes: leerRecortesGuardados() as Record<string, Recorte>,
	corpusActivo: null as number | null,
	corpusRegistrados: [] as CorpusRegistrado[]
});
```

**localStorage: dos claves y nada más** — `facid.fotosExcluidas` y `facid.recortes`.
La regla: localStorage es **preferencia de ESTE browser**, nunca dato del dominio.

> *"Fotos que el usuario sacó de la siguiente corrida (picker en «El set»), por ruta
> relativa a data/. Vive en localStorage y no en el API: es una preferencia de ESTE
> browser para probar subconjuntos sin tocar data/ ni pedirle nada al backend hasta que
> de verdad se genere un manifiesto."*

No se persiste: `csv`, `threshold`, `datos`, `corpusActivo`, `corpusRegistrados`.
*"Se re-elige al recargar, siempre al primero de la lista."*
Los `catch` de escritura dicen: `// privado o cuota llena: se pierde al recargar, no es critico`.

**`migrarFoto(rutaVieja, rutaNueva)`** — el caso sutil:

```ts
/**
 * Cuando una foto cambia de persona (arrastrarla en "El set" mueve el
 * archivo de verdad), las preferencias de ESTE browser quedaban guardadas
 * bajo la ruta VIEJA. Sin esto, el recorte y la exclusión se "pierden" en
 * cuanto la foto se reclasifica, aunque la foto siga siendo la misma.
 */
```

**`veredicto(score, samePerson, threshold)`** — *"misma regla que decide.py: score >= t"*:

```ts
if (score === null) return 'sin_score';
const aceptado = score >= threshold;
if (aceptado === samePerson) return 'correcto';
return aceptado ? 'falsa_aceptacion' : 'falso_rechazo';
```

**`cargar(csv?)`** — el orquestador: fija csv → `api.version()` → `cargarCsvs()` →
`api.resultados()` → si `!d.ok` pone `error` → auto-threshold:

```ts
// Arrancar en el EER da un punto de partida con sentido en vez de un 0.45
// arbitrario. Se respeta la elección del usuario en cuanto toca el slider.
if (!estado.thresholdTocado && d.eer?.threshold != null) estado.threshold = d.eer.threshold;
```

⚠️ `leerExcluidasGuardadas()` toca `localStorage` en el **top-level del módulo** — sólo
funciona porque `ssr = false`.

### 6.5 `src/routes/+layout.svelte` (306) — chasis y sistema visual

```svelte
<TopNav />
{#if !fueraDeLabs}<Sidebar {collapsed} {toggleCollapsed} />{/if}
<main class={collapsed || fueraDeLabs ? 'collapsed' : ''}>
	<div class="work-scroll">
		{#if estado.apiCaida}…tarjeta de API caída…{:else}{@render children()}{/if}
	</div>
</main>
<footer class="pie tenue">verificación 1:1 · research, no comercial</footer>
```

```ts
// Run y Corpus son secciones propias, sin relación con las páginas de Labs
// (El set / Entorno / Pares / Panorama): el sidebar de esas 4 no aplica ahí.
// Labs es la sección sin prefijo propio (vive en /, /set, /pares…),
// de ahí que se detecte por descarte y no por una lista de rutas suyas.
const fueraDeLabs = $derived(/^\/(run|corpus)/.test(page.url.pathname));

// Una sola carga al arrancar; las páginas leen del estado compartido.
$effect(() => {
    if (estado.datos === null && !estado.cargando && !estado.apiCaida && !estado.error) {
        void cargar();
    }
});
```

El guard cuádruple evita el loop infinito: el efecto depende de las mismas banderas que
`cargar()` modifica.

**El sistema visual entero — `:global(:root)`:**

```css
:global(:root) {
    --topnav-height: 64px;
    --pie-height: 2.4rem;

    /* Paleta de series, validada con el validador de dataviz sobre la
       superficie de plot --plot-surface: pasa banda de luminosidad, piso de
       croma, separación CVD (ΔE 13.8 protan), piso de visión normal (28.8) y
       contraste ≥3:1. No cambiar un hex sin volver a correr el validador. */
    --serie-match: #0d9488;
    --serie-nonmatch: #ea580c;
    --plot-surface: #16265e;

    /* Tinta: el texto NUNCA lleva el color de la serie. */
    --ink: rgba(255, 255, 255, 0.95);
    --ink-2: rgba(255, 255, 255, 0.72);
    --ink-3: rgba(255, 255, 255, 0.5);
    --linea: rgba(255, 255, 255, 0.12);

    /* Estado, reservado: nunca se reusa como "serie 3". */
    --mal: #f87171;
    --bien: #4ade80;
}
```

Hay una variable más, publicada **desde JS** por `Sidebar.svelte`: `--sidebar-width`.

**Fondo y las 4 regiones fijas:**

```css
:global(body) {
    min-height: 100vh;
    background: linear-gradient(135deg, #4169e1 0%, #1e3a8a 100%);  /* azul rey */
    background-attachment: fixed;
    color: var(--ink);
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
}

main {
    position: fixed;
    top: calc(2rem + var(--topnav-height));
    right: 1rem;
    bottom: calc(1rem + var(--pie-height));
    left: calc(var(--sidebar-width, 240px) + 2rem);
    box-sizing: border-box;
    /* --- tarjeta de vidrio --- */
    background: rgba(255, 255, 255, 0.012);
    backdrop-filter: blur(8px) saturate(110%);
    border: 1px solid #fff;
    border-radius: 16px;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.08), 0 4px 16px rgba(0,0,0,.12);
    overflow: hidden;
    transition: left 0.22s ease-out;
}
main.collapsed { left: 2rem; }

.work-scroll {
    position: absolute; top: 16px; bottom: 16px; left: 0; right: 0;
    overflow-y: auto; overflow-x: hidden; padding: 0 16px;
}
```

`.work-scroll` es **el único scroller**: el body nunca scrollea.

El pie, con su historia:

```css
/* Antes vivia DENTRO de .work-scroll, asi que solo se veia si scrolleabas
   hasta el fondo de cada pagina. Fija como el topnav (afuera del marco
   de main/sidebar) para que este siempre presente, sin importar el
   scroll ni la pagina. main y .sidebar restan --pie-height de su propio
   bottom para dejarle su franja sin encimarse. */
.pie { position: fixed; left: 1rem; right: 1rem; bottom: 0;
       height: var(--pie-height); margin: 0;
       display: flex; align-items: center; justify-content: center; }
```

**El banner "API caída"** es un estado de primera clase:
`<!-- Estado de primera clase, no un error escondido en consola: el caso más probable es
abrir el front sin haber levantado uvicorn. -->` Con h1 **"El API no responde"**, el
comando exacto de uvicorn, la nota de que CORS bloqueado *"se ve idéntico a una API
apagada"*, y el cierre: *"Nada de esto es necesario para trabajar: la CLI funciona igual
con la API apagada."*

**El vocabulario compartido** (bloque `:global`, es el design system entero):
`.tarjeta` (fondo `rgba(255,255,255,.04)`, borde `var(--linea)`, radio 14px, padding
`1.1rem 1.25rem`), `h1/h2/p`, `.tenue`, `code`, `pre`, `button`, `select`,
`.tabla-scroll`, `table/th/td` con `font-variant-numeric: tabular-nums`.

### 6.6 Patrones visuales reutilizados ⭐

**La tarjeta de vidrio — DOS niveles.** Chasis (TopNav, Sidebar, `main`,
`.reveal-handle`): `background: rgba(255,255,255,.012)` + `backdrop-filter: blur(8px)
saturate(110%)` + **`border: 1px solid #fff`** (blanco puro, la firma del chasis) +
radio 16px. Contenido (`.tarjeta`): sin blur, más opaca, borde `var(--linea)`, radio
14px. Esa diferencia es lo que separa "marco de la app" de "contenido".

**Tilt 3D** — idéntico en TopNav y Sidebar, sutil a propósito (1.2°):

```ts
const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;    // -1..1
const ny = ((e.clientY - rect.top) / rect.height) * 2 - 1;
const MAX = 1.2;
tiltX = -ny * MAX; tiltY = nx * MAX;
```
```svelte
style="transform: perspective(900px) rotateX({tiltX}deg) rotateY({tiltY}deg);"
```

**Semántica de color — la regla central:**

| Token | Significado | Regla |
|---|---|---|
| `--serie-match` / `--serie-nonmatch` | las dos clases de pares | *"El texto usa tinta, nunca el color de la serie."* En chips va en borde y fondo, el texto en blanco |
| `--bien` / `--mal` | estado (salió / no salió) | *"Estado, reservado: nunca se reusa como «serie 3»."* |
| `#fcd34d` | "salió, **pero con ayuda**" | *"ni exito limpio ni fallo. Va siempre con el texto «+N% margen», nunca solo el color."* |
| `#fbbf24` | links en la franja azul oscura de Run | *"Sin esto el link hereda el azul default del browser, casi invisible sobre el fondo azul oscuro."* |

**Nunca sólo color** — repetido tres veces en el código: textura + contorno en el
histograma, borde **y** badge en pares, borde **y** conteo `n/n` en el consolidado,
tachado + grayscale en fotos excluidas.

**El bug del `<select>` translúcido**, documentado 3 veces:

```css
/* Sólido, no translúcido: el popup del <select> lo pinta el SO sobre su
   propia superficie opaca, sin el gradiente de la página detrás. Un
   fondo casi-transparente ahí se ve blanco puro (el bug reportado). */
background: rgba(10, 25, 70, 0.95);
```
Siempre acompañado de `select option { background: rgb(10,25,70); color: rgba(255,255,255,.92); }`.

Otras clases compartidas, redefinidas por página: `.controles` (fila flex, `gap .8rem`),
`.encabezado`, `.chip` (pill `border-radius: 999px`), `.cifra`/`.cifras`/`.n`/`.et`
(bloque KPI: número mono 1.5-1.6rem weight 650 + rótulo uppercase .72rem `--ink-3`),
`.num`, `.hero`, `.pegajoso` (`position: sticky; top:0; background: rgba(12,28,78,.92);
backdrop-filter: blur(10px)`), `.borde-mal`, `.enlace`, `.barra-progreso`, `.tira`.

**Regla tipográfica**: todo número va en `ui-monospace, Consolas, monospace` +
`font-variant-numeric: tabular-nums`.

### 6.7 Componentes

**`TopNav.svelte` (186)** — barra fija de vidrio, 64px. Marca + 3 pills + spacer + chip
"API apagada".

```ts
// Las tres secciones. Cada una dice cuándo está activa en vez de deducirlo
// por descarte: con dos bastaba un "es Run o no", con tres eso se vuelve
// una cadena de condiciones que hay que tocar cada vez que se agrega una.
// Labs es la que no tiene prefijo propio (vive en /, /set, /pares…), así
// que se define como "ninguna de las otras".
// El orden del arreglo es el orden en pantalla.
const SECCIONES = [
	{ href: '/set',    etiqueta: 'Calibración', prefijo: null },
	{ href: '/run',    etiqueta: 'Run',         prefijo: /^\/run/ },
	{ href: '/corpus', etiqueta: 'Corpus',      prefijo: /^\/corpus/ }
];
```
El link de Calibración apunta a `/set`, no a `/` (la marca es la que va a `/`).
Sólo muestra "API apagada": *"sin API tampoco funciona Run. El CSV en cambio es de Labs
— vive en el sidebar de esa sección, no aquí donde se ve en cualquier página."*

**`Sidebar.svelte` (346)** — sólo en Labs. Publica su ancho real a CSS:

```ts
$effect(() => {
	if (typeof document !== 'undefined' && !collapsed) {
		document.documentElement.style.setProperty('--sidebar-width', `${sidebarWidth}px`);
	}
});
```
El `!collapsed` es necesario: al colapsar, el `<aside>` sale del DOM y `clientWidth`
iría a 0, haciendo que `main` saltara mal. CSS: `width: max-content; min-width: 240px;
max-width: 380px` — crece con el nombre del CSV más largo, acotado.

Contenido: bloque CSV (con `<select>` si hay más de uno), nav de 4 items
(`/set` El set · `/entorno` Entorno · `/pares` Pares · `/` Panorama), el aviso
**"La CLI es la fuente de verdad. Esto sólo la mira."**, y el botón de colapsar.
Colapsado deja un `.reveal-handle` flotante de vidrio.

**`Info.svelte` (138)** — el tooltip "i".

```
// Icono "i" con una explicación que sale al pasar el mouse o al enfocarlo
// con el teclado. Es un componente y no un title="" nativo porque lo que
// explica suele ser más de una cosa (p. ej. qué hace cada opción de un
// desplegable) y un tooltip nativo es texto plano, tarda ~1s en salir y no
// se alcanza con teclado ni con el dedo.
//
// Va FUERA del <label> del control que explica: dentro, su texto pasaría a
// formar parte del nombre accesible del control ("modo i").
// No ponerlo dentro de un <p>: el contenido lleva <p> propios.
```

Usa `$props.id()` (API de Svelte 5) para el `aria-describedby`. El botón cierra con
Escape vía `e.currentTarget.blur()`. **El bug del hueco:**

```css
/* Visible con hover O foco. El padding-top (y no un margin) es el puente
   entre el icono y la burbuja: con un hueco vacío en medio, el hover se
   perdía al cruzarlo y la burbuja se cerraba antes de poder leerla. */
.pop { position:absolute; top:100%; left:0; z-index:20; padding-top:.45rem;
       opacity:0; visibility:hidden; transform: translateY(-2px); }
.info-tip:hover .pop, .info-tip:focus-within .pop { opacity:1; visibility:visible; transform:none; }
```

La burbuja hace un reset agresivo de herencia (`font-style:normal; font-weight:400;
letter-spacing:normal; text-transform:none; text-align:left`) porque suele vivir dentro
de labels uppercase, y estiliza el contenido inyectado con `:global(p)` / `:global(strong)`.

Usado en `/entorno` (modo, manifiesto, device ×2, salida csv) y `/corpus` (checkbox de margen).

**`Histograma.svelte` (400)** — la pieza de dataviz. La cabecera **es** la spec:

```
// Distribución de scores: misma persona vs personas distintas.
//
// Decisiones de diseño (guía dataviz):
// - Barras AGRUPADAS, no superpuestas con transparencia: el traslape es el
//   resultado del experimento, y mezclar colores lo vuelve ilegible justo
//   donde importa. Hay 2px de separación entre rellenos vecinos.
// - El área de plot tiene su PROPIA superficie oscura (--plot-surface) en vez
//   de heredar el gradiente. Sobre el extremo claro del gradiente los dos
//   colores de serie caen a 2.6:1 y 2.1:1 de contraste; sobre esta superficie
//   pasan 3:1. La paleta está validada contra este color, no contra el fondo.
// - La porción de cada barra que el threshold actual clasifica MAL se marca
//   con textura + contorno, nunca sólo con color: así el error se distingue
//   en impresión, en daltonismo y en forced-colors.
// - El texto usa tinta, nunca el color de la serie.
```

Geometría: `W=900 H=330`, `M={top:18,right:16,bottom:46,left:46}`, `bins=22` por default.
El dominio **incluye el threshold** para que la línea nunca salga del plot, con 6% de pad.

```ts
// El último bin incluye su borde derecho para no perder el máximo.
const dentro = (v) => (i === bins - 1 ? v >= bLo && v <= bHi : v >= bLo && v < bHi);
// Un par match con score BAJO el threshold se rechaza: falso rechazo.
mMal: ms.filter((v) => v < threshold).length,
// Un par non-match con score SOBRE el threshold se acepta: falsa aceptación.
nmMal: nms.filter((v) => v >= threshold).length
```

Barras con esquinas redondeadas sólo arriba (path a mano, radio 4px anclado a la base).
Texturas: dos `<pattern>` de 6×6 con líneas blancas, **45° en una serie y 135° en la
otra** *"para que no se confundan entre sí"*, sobre la barra mal clasificada con
`stroke="#fff"` y `pointer-events="none"` (para no robarle el hover a la barra).
El threshold es línea blanca punteada: *"anotación, no serie — va en tinta"*.

Clic para mover el threshold, con su justificación de accesibilidad:

```html
<!-- El clic en la gráfica es un ATAJO de puntero redundante: el mismo
     threshold se ajusta con el slider `input[type=range]` de la página,
     que ya es enfocable y operable con teclado. Por eso el SVG no
     necesita su propio manejo de teclado. -->
```

**`SelectorCorpus.svelte` (322)** — compartido por Run y Corpus. `bind:value={estado.corpusActivo}`.
Botón `+ agregar corpus` con borde punteado → form inline (nombre, ruta) → al guardar,
`registrarCorpus` + `cargarCorpusRegistrados()` + deja el nuevo elegido.
Modal de confirmación **propio** para "olvidar":

```ts
// Confirmación a medida, no un confirm() nativo: mismo patrón que el
// lightbox de fotos en Run (scrim + tarjeta, cierra con fondo/Escape/×).
```
```html
<!-- svelte:window tiene que vivir en el nivel raiz del componente, no
     dentro de un bloque {#if} — por eso el guard va adentro del handler. -->
```

**`arrastrar-recorte.ts` (98)** — Svelte Action para reencuadrar miniaturas. El math:

```ts
// object-fit:cover escala la imagen (uniforme) hasta que cubre la caja, y
// object-position: x% y% decide qué franja del sobrante queda fuera. A x=0%
// se ve el borde IZQUIERDO/SUPERIOR de la imagen (el sobrante recorta a la
// derecha/abajo); a x=100% se ve el borde derecho/inferior.
//
// Arrastrar hacia la derecha debe sentirse como mover la FOTO con el cursor
// (la foto "sigue" al mouse), lo que implica que la franja visible se
// desplaza hacia la IZQUIERDA dentro de la imagen — por eso el signo negativo
// en dx/exceso más abajo. Verificado a mano con los casos límite 0%/100%.
```
```ts
const escala = Math.max(rect.width / node.naturalWidth, rect.height / node.naturalHeight);
excesoX = node.naturalWidth * escala - rect.width;
const x = excesoX > 1 ? clamp(inicioX - (dx / excesoX) * 100, 0, 100) : inicioX;
```
Preview en vivo escribiendo al `$state`; **la persistencia a localStorage ocurre al
soltar**, no en cada frame. Doble clic restaura. `node.draggable = false` al montar para
no chocar con el HTML5 drag-and-drop del handle de mover.

### 6.8 Las seis páginas

| Ruta | Nombre | Qué decisión soporta | Llamadas |
|---|---|---|---|
| `/` | **Panorama** (477) | elegir el threshold y ver en vivo qué cuesta | `api.tasas` debounced 140 ms |
| `/set` | **El set** (511) | juzgar cuánto vale lo que mide el set; curar fotos | `api.personas`, `api.moverFoto` |
| `/entorno` | **Entorno** (500) | ejecutar el pipeline + auditar reproducibilidad | `api.entorno`, `api.crearManifiesto`, `api.correr` (poll 400 ms) |
| `/pares` | **Pares** (464) | inspeccionar caso por caso | **ninguna** |
| `/run` | **Run** (1496) | búsqueda 1:N contra el corpus externo | 5 al montar + indexar (poll 500 ms) + buscar |
| `/corpus` | **Corpus** (309) | explorar el corpus con filtros | `api.fotosCorpus` por tandas de 100 |

**`/pares` no hace ni una llamada al API.** Vive 100% del `estado.datos` que cargó el
layout. Es la demostración del patrón: **una carga, N vistas**.

#### Panorama — los dos cálculos, y por qué están partidos

```ts
// Conteos locales para que el slider responda al instante. Es la MISMA regla
// que decide.py (score >= threshold), no una reimplementación del análisis:
// los intervalos de confianza siguen viniendo del API, o sea de scipy.
const conteos = $derived.by(() => { … fp, fn, fmr, fnmr … });

// El intervalo sí se pide al API (debounced): no se recalcula Clopper-Pearson
// en TypeScript, porque entonces habría dos implementaciones que podrían
// separarse y el front mentiría distinto que la terminal.
let ci = $state<Tasas | null>(null);
```

El `$effect` lee `estado.threshold` y `estado.csv` **antes** del early-return, para
registrarse como dependiente de ambas aunque los datos no estén listos.

Secciones: estado "cargando"; **estado inicial real** (hay fotos pero nadie corrió el
pipeline) con los dos comandos exactos de la CLI; contradicciones del manifiesto;
histograma + slider + las dos tasas con IC; **las 4 respuestas** (rango match, rango
non-match, ¿se traslapan?, resolución del set); tabla de puntos de operación con botón
"usar".

Textos que son el producto: *"Ningún threshold separa este set sin errores."* ·
*"Ojo: con pocas personas eso casi siempre significa que al set le faltan casos
difíciles, no que el sistema sea perfecto."* · *"Es la FMR más chica distinta de cero
que este set puede **medir** (1/n). Pedir menos que eso no es una medición, es una
extrapolación. Para bajarla hacen falta más **personas**, no más pares."*

#### El set — dos gestos de arrastre en el mismo elemento visual ⭐

```ts
// Handle aparte de la imagen a propósito: la imagen ya tiene su propio
// gesto de arrastre (recentrar el recorte, via pointer events). Si el
// mismo elemento manejara ambos, no habría forma de distinguir "quiero
// recentrar" de "quiero mover a otra persona" desde el primer pixel de
// movimiento. Éste usa Drag and Drop nativo del browser, que no choca con
// los pointer events del recorte porque vive en un elemento separado.
```

- La `<img>` → Pointer Events (action `arrastrarRecorte`) → recentra.
- El `<span class="handle-mover" draggable="true">✥</span>` → HTML5 DnD → reclasifica.
- El `<button class="chk">✓</button>` → `toggleFotoExcluida`.

Al soltar: `api.moverFoto` → `migrarFoto(ruta, r.a)` → `personas = await api.personas()`
(*"recarga: la fuente de verdad es el disco"*).

El argumento central del proyecto, en pantalla:

> *"Los pares **no son observaciones independientes**: comparten fotos. Si esa foto
> salió mal, no arrastra un par, arrastra todos los suyos. Por eso los intervalos de
> confianza del panorama son optimistas — el real es más ancho. El tamaño de muestra que
> manda es el número de **personas (N)**, no el de pares (M)."*

Doble codificación en las excluidas: `opacity:.35; filter: grayscale(70%)` **y**
`text-decoration: line-through` en el caption.

#### Entorno — el único sin carga automática

```ts
// El equivalente visual de 'facid doctor'. Carga el modelo, así que puede tardar;
// no se pide solo al abrir la app para no bloquear todo lo demás.
```
Todo es a botón. `device` default **`cpu`**:
```ts
// Default 'cpu': esta maquina no tiene GPU NVIDIA, asi que pedir cuda
// falla o cae a CPU de todos modos. Lo comparten el 'Consultar' y la
// corrida del manifiesto — es una sola variable.
```
```ts
// Las dos únicas escrituras que expone el API. Cuando cambian las fotos en
// data/ (se agregan, quitan o renombran) hay que regenerar el manifiesto antes
// de correrlo: si sólo cambió el contenido de un archivo con el mismo nombre,
// correr alcanza (la caché es por sha256, no por ruta).
```

Los textos de los `Info` son documentación de producto — reproducirlos:

- **modo**: *"**ancla** — en cada persona, la primera foto es el ancla y se compara
  contra las demás de esa persona; entre personas distintas solo se comparan las anclas
  entre sí. Salen pocos pares y con poca dependencia entre ellos: es el diseño original
  y el que conviene para reportar un threshold. **todos** — todas las combinaciones
  posibles. Salen muchos más pares, pero de las mismas fotos: no hay información nueva y
  los intervalos de confianza se ven más estrechos de lo que son. Úsalo para explorar,
  no para reportar un threshold."*
- **manifiesto**: *"Un manifiesto es la **hoja de respuestas** de la prueba: por cada par
  dice qué dos fotos se comparan y si son o no la misma persona. Esa etiqueta sale de
  las carpetas de `data/`, y el modelo nunca la ve: sirve después para saber si acertó.
  Es una foto de cómo estaban las carpetas al generarlo, así que si cambian las fotos
  hay que regenerarlo."*
- **salida csv**: *"Es el manifiesto **ya con los números**: una fila por par, con su
  `score` y la etiqueta `same_person` que se esperaba, más columnas de auditoría. De
  aquí sale *todo* lo que ves en Calibración."*
- **device** (snippet reutilizado, porque aparece dos veces en la página): *"cuda — en
  la GPU NVIDIA: mucho más rápido… cpu — en el procesador: funciona en cualquier máquina,
  pero es lento. Cambiar de device no invalida lo ya guardado en caché, así que un set
  puede acabar con embeddings de los dos. En una cara nítida da igual (~1e-6); en una
  borrosa o chica el detector puede recortar distinto y mover el score."*

El resultado de "Consultar" se marca `.borde-mal` si se pidió CUDA y quedó en CPU:
*"Los embeddings son equivalentes y la calibración sigue siendo válida — sólo cambia la
velocidad. Pero si esperabas GPU, el setup no quedó bien."*

#### Run — el pastel de dos anillos ⭐

El orden de los tres pasos está justificado en pantalla: *"[Indexar] va primero porque
es lo lento — puede tardar horas — y porque no depende de nada: indexar sólo lee el
corpus, no le importa a quién buscas. Arráncalo y prepara las fotos del paso 2 mientras
corre."*

```ts
// Pastel de cobertura, DOS anillos para que quepan las 4 cifras de arriba
// sin inventar categorias que no suman entre si:
//   - anillo exterior: con rostro / sin rostro / sin procesar  (= total)
//   - anillo interior: procesadas / sin procesar               (= total)
// procesadas = con_rostro + sin_rostro exactamente, asi que el limite
// entre "procesada" y "sin procesar" cae en el MISMO angulo en los dos
// anillos — por eso ambos se calculan sobre el mismo total (~102,032) y
// no cada uno sobre su propia suma, si no, no alinearian.
```

Geometría: `GROSOR_ANILLO=9`, `CX=CY=32`, `R_EXTERIOR=26`, `R_INTERIOR=15`,
`R_BORDE = R_EXTERIOR + GROSOR/2 = 30.5`. viewBox `0 0 64 64`, renderizado a 100×100 px
con `overflow: visible`.

```ts
// stroke-dasharray por segmento en vez de arcos rellenos: para una dona
// (a diferencia de un pastel solido) es la forma estandar de dibujar un
// anillo, y de paso el caso "una sola rebanada al 100%" no degenera
// (dasharray "C 0" ya pinta el circulo completo, sin caso especial).
```

Los **callouts** estilo fortunecity (punto sobre el anillo → codo → tramo horizontal →
texto), con las tres decisiones comentadas:

```ts
// El punto ancla va SOBRE el anillo señalado (a la mitad del trazo),
// para que se vea a cual de los dos pertenece el dato. Pero el codo
// sale siempre mas alla de R_BORDE, no del anillo propio: cuando se
// calculaba contra el anillo interior, el codo quedaba dentro de la
// dona y el texto se desplegaba encima de ella.

// El lado lo decide el angulo, como en fortunecity. Forzar todo a la
// izquierda hacia que la linea cruzara la dona de lado a lado en los
// segmentos de la mitad derecha — que aqui son la mayoria.
const anchor = cosA >= 0 ? 'start' : 'end';

// El codo se aleja del eje vertical en la MISMA direccion en que
// ya apunta el segmento, asi que p3 siempre queda mas lejos del
// centro que p2 — y p2 ya esta fuera de la dona. Esa es la
// garantia de que el texto nunca cae adentro del circulo.
```

El callout vive **fuera** del `<g transform="rotate(-90 32 32)">`: sus coordenadas ya
están en el sistema final.

El CSS del pastel lleva tres párrafos de justificación que hay que conservar:

```css
/* overflow: visible porque el callout de hover se sale del viewBox de
   64x64 (el texto vive afuera del anillo, no adentro).

   Los margenes NO son aire decorativo: reservan el lugar donde caen las
   etiquetas, que salen del SVG por los dos lados segun donde quede el
   segmento. Sin ellos el texto se encima con la ultima cifra por la
   izquierda, o se sale de la tarjeta por la derecha.

   Y el margin-left es fijo, no `auto`: con `auto` el pastel se pegaba al
   borde derecho de la tarjeta y la distancia a las cifras dependia del
   ancho de la ventana — justo lo que tiene que quedar acotado para que
   la etiqueta de la izquierda no aterrice sobre "~102,032". Anclado a
   las cifras, el espacio que sobra se va todo al lado derecho. */
.pastel { width: 100px; height: 100px; flex: none;
          margin-left: 6rem; margin-right: 7rem;
          align-self: center; overflow: visible; }
```

**Enganche a un trabajo en curso** — lo que hace que recargar no pierda la barra:

```ts
// Si ya hay una indexacion corriendo (la arranco otra pestaña, o esta
// misma antes de recargar), engancharse a ella en vez de mostrar la
// pagina como si no pasara nada.
api.indexarEstado().then(e => { if (e.en_curso) { progresoIndexar = e; void seguirIndexado(); } });
```

```ts
// Sin limite siempre: acotar solo sirve para dejar fuera partes del
// corpus que ya estaban indexadas, y con la cache de fallos y la stat
// cache reindexar completo cuesta segundos, no horas.
progresoIndexar = await api.indexarCorpus(estado.corpusActivo, null, null, device);
```

```ts
// No se reinicia a false a proposito: el boton vive detras de
// {#if indexando}, asi que en cuanto el while() de indexar() vea
// en_curso=false, el boton desaparece solo — no hace falta destrabarlo.
let deteniendo = $state(false);
```

El umbral de Run es un literal hardcodeado, **no** lee `estado.threshold`:
```ts
// Punto de partida: el threshold que ya calibraste en Labs. Editable —
// aqui no hay pares etiquetados que lo recalculen solo.
let umbral = $state(0.181);
```
(Deliberado: Run y Labs pueden trabajar sobre poblaciones distintas. Ver §9.3 sobre de
dónde sale ese 0.181.)

El argumento estadístico de la tabla consolidada:

> *"Una fila por persona del corpus, juntando tus N foto(s) de referencia. Ordenado por
> **promedio**, no por el mejor score: alguien que coincide parejo con todas tus fotos es
> mucho más creíble que alguien con un solo acierto alto y el resto en cero."*

Las tiras tras las cifras clicables:

```ts
// Poder VER las fotos detrás de cada cifra: el conteo solo no dice si lo
// que falla son recortes malos, ni cuáles caras hubo que rescatar con
// margen. Solo una tira abierta a la vez — dos listas de 60 miniaturas
// juntas empujarian los controles fuera de la pantalla.
```
```ts
// La cifra clickeable se ve como las otras, pero con afordancia: el propio
// rotulo dice 'ver cuales' en vez de dejarlo al color o al cursor.
```

#### Corpus — el explorador

```ts
// Explorador del corpus: lo que las tiras de Run no pueden ser.
//
// Con ~35 mil fotos, "mostrarlas todas" no es viable ni util: serian otras
// tantas peticiones y elementos en el DOM, y scrollear 35 mil caras no
// responde ninguna pregunta. Lo que sirve es FILTRAR — por persona, por
// con/sin rostro, por las que necesitaron margen — y cargar por tandas.
const POR_TANDA = 100;
```
```ts
// Alias: esta pagina ya usa `estado` para el filtro con_rostro/sin_rostro/
// todas. El estado COMPARTIDO (corpus activo) es un concepto distinto.
import { estado as estadoApp } from '$lib/estado.svelte';
```
```ts
// Cualquier cambio de filtro (o de corpus activo) reinicia la lista:
// seguir agregando tandas sobre un filtro/corpus distinto mezclaría
// resultados de dos consultas.
$effect(() => {
	estado; persona; soloConMargen; estadoApp.corpusActivo;   // ← dependencias explícitas
	void cargar(true);
});
```
El patrón de mencionar las variables como statements sueltos es **necesario**: `cargar()`
las lee dentro de un async, fuera del tracking síncrono del efecto.

El estado inicial puede venir en la URL (`?estado=sin_rostro`), lectura one-shot, para
que el link desde Run lleve al filtro que ya estabas viendo.

### 6.9 Los 8 principios transversales del front

1. **El front no calcula nada "de análisis."** Única excepción justificada: los conteos
   `score >= threshold` para que el slider responda al instante, defendida explícitamente
   como *"la misma regla de una línea que decide.py, no una segunda implementación"*.
2. **Una verdad por concepto, compartida.** `threshold`, `csv`, `datos`, `corpusActivo`
   viven en `estado.svelte.ts` con el mismo argumento repetido tres veces.
3. **localStorage = preferencia de ESTE browser**, nunca dato del dominio.
4. **Trabajos largos viven en el servidor; el front sólo sondea y se engancha.**
5. **Nunca sólo color.**
6. **Cada estado vacío enseña qué hacer después**, con el comando exacto de la CLI.
7. **Los comentarios documentan el porqué, especialmente los bugs ya resueltos.**
   *Esos comentarios son lo más valioso del repo* — reproducirlos literalmente evita
   re-descubrir los mismos bugs.
8. **Sin deploy, a propósito** (ver §2.x y la cita del README en §12).

---

## 7. Pruebas

Dos suites, **sin pytest**, cada una un script ejecutable. No hay `conftest.py`, ni
`pytest.ini`, ni dependencia de test en ningún requirements. Es deliberado: son scripts
autocontenidos que corren con el intérprete del venv y nada más.

```bash
python tests/test_pipeline_sin_modelo.py   # 118 aserciones
python tests/test_api.py                   # 54 aserciones
cd web && npm run check                    # tipos del front
```

El armazón compartido, idéntico en ambos:

```python
FALLOS: list[str] = []

def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"  ok   {msg}")
    else:
        print(f"  FALLA {msg}")
        FALLOS.append(msg)
```
```python
if __name__ == "__main__":
    codigo = main()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(codigo)
```
El `rmtree` ocurre **fuera** de `main()`, para que al depurar se pueda comentar esa línea
y conservar el fixture.

### 7.1 El orden de montaje — lo que rompe todo si se hace mal ⭐

```python
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))                       # 1. el repo en sys.path

TMP = Path(tempfile.mkdtemp(prefix="facid_api_"))   # 2. temporales
os.environ["FACID_DATA"] = str(DATA)                # ANTES de importar cualquier cosa de facid
os.environ["FACID_OUT"] = str(OUT)
os.environ["FACID_CORPUS"] = str(CORPUS)

import cv2                                          # noqa: E402
from fastapi.testclient import TestClient           # noqa: E402
preparar_fixture()                                  # 3. fixture en disco

from api.main import app  # noqa: E402  (despues del fixture y de las env vars)
cli = TestClient(app)
```

**`facid/config.py` lee las env vars a nivel de módulo**, no dentro de funciones. Son
constantes evaluadas en el import. Si `import api.main` ocurre antes de los
`os.environ[...] = ...`, las pruebas apuntan al `data/` y `out/` **reales del usuario**:
escribirían en el SQLite de producción y servirían fotos reales. De ahí los `# noqa: E402`
por todo el archivo.

El fixture va antes del import porque `_bootstrap_corpus_default()` registra `CORPUS_DIR`
la primera vez que se abre la base, y esa ruta tiene que existir.

### 7.2 Los dobles de prueba

```python
class FakeApp:
    """Devuelve rostros segun un id codificado en el pixel (0,0) de la imagen."""
    def get(self, img):
        return self.por_id.get(int(img[0, 0, 0]), [])

def escribir_img(path: Path, id_img: int) -> Path:
    img = np.full((96, 96, 3), 40, dtype=np.uint8)
    img[0, 0, 0] = id_img          # canal B del pixel (0,0) = id
    cv2.imwrite(str(path), img)
    return path
```

La imagen lleva su identidad en el canal B del píxel (0,0); el detector falso la mira y
devuelve los rostros que el test mandó para ese id. Escenarios determinísticos sin modelo.

```python
def emb_persona(semilla: int, ruido: float = 0.0, rng=None) -> np.ndarray:
    """Embedding sintetico: base por persona + ruido por foto, normalizado."""
```

### 7.3 Las trampas documentadas — la lista completa

1. **Colisión de ids entre pruebas** ⭐ (la peor):
   > *"OJO con los ids: escribir_img produce bytes IDENTICOS para el mismo id, y el
   > sha256 es la llave de cache compartida por todo el archivo de pruebas. Reusar un id
   > de otro test hace que este lea embeddings ajenos y lo rompa a distancia. 201-203
   > estan reservados para esta prueba."*

   Consecuencia directa de que la caché sea **por contenido**. Mapa de ids reservados:
   **1,2,3** → `[2]`/`[2b]` · **5,6,7** → `[3]` · **10-12, 20-21, 30-31, 40** → `[5]` ·
   **201-203** → `[7d]`.

2. **`.png` y no `.jpg`** en los fixtures con id codificado:
   > *".png y no .jpg: escribir_img codifica el id en un pixel, y JPEG es con perdida —
   > el id no sobrevive la compresion y el fixture quedaria vacio."*

3. **`cv2.imwrite` falla en silencio con rutas no-ASCII en Windows** ⭐:
   ```python
   # Nombre con espacios y acentos: asi salen los archivos reales del usuario.
   # NO se usa cv2.imwrite aqui: en Windows devuelve True pero NO crea el
   # archivo si la ruta tiene no-ASCII. Falla en silencio, y el fixture quedaria
   # incompleto sin que nada avise. imencode + write_bytes no tiene ese problema.
   ok, buf = cv2.imencode(".png", np.full((48, 48, 3), 60, np.uint8))
   assert ok
   (DATA / "yo" / "Captura de pantalla 2026 áé.png").write_bytes(buf.tobytes())
   ```

4. **La regla de dependencia se prueba leyendo el código fuente**, no `sys.modules`:
   ```python
   fuente = Path(m.__file__).read_text(encoding="utf-8")
   check("import api" not in fuente and "from api" not in fuente, ...)
   ```
   Introspección de `sys.modules` sólo probaría el orden de importación de **esta**
   ejecución, no la propiedad estructural.

5. **Escalado del ruido por `1/sqrt(512)`**:
   > *"para que `ruido_rel` sea la norma del ruido RELATIVA a la del vector base (que es
   > unitario). Sin esta correccion, un ruido de 0.5 por componente tiene norma ~11 y
   > sepulta la identidad: los scores de match saldrian ~0 y el set no modelaria nada."*

6. **`B` construido parecido a `A` a propósito** (`B = 0.45*A + 0.55*b_propio`,
   normalizado): *"es el caso que rompe thresholds"*. El fixture modela el problema real.

7. **Verificar con la regla, no con el fixture**: el orden del consolidado se comprueba
   con `proms == sorted(proms, reverse=True)`, no contra una lista hardcodeada.

8. **`time.sleep(0.01)` antes de reescribir** en `[3]`: para que `mtime_ns` cambie y se
   invalide la stat cache.

9. **La prueba de WAL con escritor a media transacción**: `BEGIN IMMEDIATE` + INSERT
   **sin commit**, un lector aparte con `timeout=3.0`, y se afirma que entra en `< 1.0s`.
   No basta con que entre: tiene que entrar **rápido**, sin consumir el timeout.

10. **Shas distintos entre los dos dobles de runtime**: pipeline usa `"a"*64`/`"b"*64`,
    el del API `"c"*64`/`"e"*64` — *"para no colisionar en la llave de caché si alguien
    corre ambos sobre la misma base"*.

### 7.4 `tests/test_api.py` (648) — 13 secciones

```python
"""Pruebas del API sin modelo ni GPU.

Cubre lo que el front consume de verdad: personas, fotos, resultados, tasas.
Y sobre todo el sandbox de rutas: si `?ruta=` se puede escapar de data/, el API
es un lector de archivos arbitrarios, y correr en localhost no arregla eso.
"""
```

El fixture: fotos sintéticas (lienzos lisos 48×48) en `yo/` (3), `familiar/` (2+webp),
`otra_1/` (1); una con nombre no-ASCII; `notas.txt` (señuelo de extensión);
`TMP/secreto.txt` (objetivo del escape); un `scores.csv` con las **18 columnas** del
harness y rutas `../data/...`; un `sweep_fmr_fnmr.csv` (señuelo de filtrado); y un
corpus externo con `candidato_a/` y `candidato_b/`.

Los scores se eligieron para ser verificables a mano:
`non-match = 0.4126, 0.2040, 0.0381` · `match = 0.8421, 0.5312, 0.7800`.

| § | Qué verifica |
|---|---|
| `[api-1]` | `/health` → `status=="ok"`; `/` expone `facid.__version__` |
| `[api-2]` | 3 personas, 8 fotos; `notas.txt` ignorado; rutas relativas |
| `[api-3]` | `/api/foto`: 200 + content-type + bytes; 404; **415** no-imagen; `.webp` exacto; nombre con espacios+acentos; **6 variantes de path traversal** → 400 |
| `[api-4]` | `/api/csvs` lista `scores.csv` y **excluye** `sweep_*` |
| `[api-5]` | análisis completo: 3+3 pares, 1 descartado `NO_FACE`, las 6 rutas resuelven a servibles, `n_identidades==3`, barrido de **101** pasos, EER, `len(fragilidad)==3`, `providers=={"CUDAExecutionProvider": 12}`, `fmr_minima_medible≈1/3`; 400 sandbox a `out/` |
| `[api-6]` | las tasas a mano: t=0.45 → 0/0; t=0.40 → *"el par de hermanos (0.4126) se cuela → FMR 33%"*; t=0.60 → *"el par de luz distinta (0.5312) se rechaza → FNMR 33%"*; threshold=5 → 400 |
| `[api-7]` | **la regla de dependencia** (lee el fuente de 5 módulos de `facid`) |
| `[api-8]` | CORS: 8 orígenes permitidos, **6 negados** — incluyendo `https://localhost:5173` (esquema) y `http://localhost.evil.com:5173` (sufijo pegado al hostname) y `localhost:1100` (fuera del rango 10xx) |
| `[api-9]` | mover-foto: rename real; no-op 200; 409 sin pisar; 400 persona con `/`; 400 escape **y** `secreto.txt` intacto |
| `[api-10]` | subir-fotos: multipart, colisión → `foto1_2.jpg` **sin sobreescribir** (compara `st_size`), 400, 415 |
| `[api-11]` | registro de corpus: la ruta del bootstrap es **byte a byte** la de `config.CORPUS_DIR`; 409 misma ruta aunque cambie el nombre; **un id olvidado da 404, "no cae a otra ruta"** |
| `[api-12]` | corpus: `n_carpetas==2`, sirve foto, 400 escape, 404 |
| `[api-13]` | cobertura + `/api/corpus/fotos` (filtros, paginación, **422** estado inválido, **400** persona con `..`) + `/api/busquedas` (filtro por corpus, relectura por id, borrado idempotente) |

### 7.5 `tests/test_pipeline_sin_modelo.py` (1051) — 12 secciones

```python
"""Auto-prueba del pipeline SIN insightface ni GPU.

Existe porque el codigo se escribe en una maquina sin NVIDIA y se ejecuta en
otra: sin esto, el primer bug tonto se descubriria hasta estar frente a la GPU.
"""
```

Orden de `main()` (**no** el de definición en el archivo):
`test_compare · test_extract · test_reintento_con_margen · test_store ·
test_calibracion_exacta · test_dependencia · test_init_manifest · test_descubrir_corpus ·
test_buscar_consolidado · test_historial · test_harness_end_to_end · test_provider_en_reporte`

| § | Invariantes clave |
|---|---|
| `[1]` | `compare(v,v)=1.0`; `compare(v,-v)=-1.0`; **renormaliza** (`compare(v*7.5,v)=1.0`); dims distintas → `ValueError`; **`decide(0.5, 0.5) is True`** (el `>=`); threshold fuera de `[-1,1]` → `ValueError` |
| `[2]` | contrato de `extract`; **bbox de `[x1,y1,x2,y2]` a `[x,y,w,h]`**; `FILE_NOT_FOUND`; `UNREADABLE_IMAGE`; `NO_FACE`; strict+2 rostros → `MULTIPLE_FACES` conservando `all_det_scores`; largest → `face_selection == "mayor_area_de_2"` (*"largest DEJA REGISTRADA la ambiguedad"*), elige por **área** |
| `[2b]` | **reintento con margen**: `margen_agregado == 0.5`; el primer intento es sobre la original; **el bbox vuelve a coordenadas originales** (`10 - 48`); se apaga con `reintentar_con_margen=False`; una imagen de 500×500 **no** se reintenta |
| `[3]` | round-trip del embedding; **cambiar el sha del modelo invalida la caché**; **cambiar `det_size` la invalida**; `largest` no se reusa bajo `strict`; **caché de fallos**: `NO_FACE` vale bajo otra política, `MULTIPLE_FACES` no; migración idempotente; stat cache; **WAL** |
| `[4]` | números a mano con `m=[0.9,0.8,0.7,0.4]`, `nm=[0.1,0.2,0.5,0.3]`; **`clopper_pearson(0,7)` → `hi > 0.30`** (*"0 errores en 7 pares NO es FMR 0"*); zona `[0.4,0.5]`; `eer ≈ 25%`; sin traslape → `threshold_libre_de_error == 0.5` (punto medio) |
| `[5]` | end-to-end: 10 pares, `pares_ok==9`, `imagenes_unicas==8`; **las 7 primeras columnas del CSV son exactamente** `["img_a","img_b","same_person","score","det_score_a","det_score_b","notes"]`; **segunda corrida desde caché reproduce los scores EXACTOS**; barrido de 101 filas; **FMR monótona no-creciente y FNMR no-decreciente** |
| `[6]` | `n_identidades==4` **deducidas por transitividad**; `reuso_max==5`; detecta 1 contradicción; los 4 umbrales del jackknife verificados a mano (`0.475, 0.425, 0.600, 0.600`), rango `0.175` → dispara el aviso *"el set es fragil"* (umbral `> 0.05`) |
| `[7]` | `init-manifest` ancla: `match=(3-1)+(2-1)+(1-1)=3`, `non-match=C(3,2)=3`; avisa `sin_pares_match`; rutas con `/`; modo todos: `match=4`, `non-match=11`; `excluir=` del picker |
| `[7b]` | `descubrir_corpus`: límites alfabéticos *"reproducible entre corridas"*; **`0` = SIN LÍMITE** (*"Interpretarlo literal como «las primeras cero carpetas» dejaba el corpus vacio en silencio"*) |
| `[7d]` | consolidado: `promedio == media(por_consulta)`, `mejor == max`, **orden por promedio** |
| `[7c]` | historial: **una corrida ABIERTA no cuenta como última** (*"podria no terminar"*); `ultima_corrida_sin_limites()` como denominador honesto; guarda **todo** el ranking, no sólo lo que pasa el umbral; **cobertura responde 0 en vez de tronar** si faltan las tablas de `EmbeddingStore` |
| `[8]` | provider en el reporte: un provider → sin alarma; mezclado → *"NO salieron todos del mismo provider"* + `--force` + cuenta de lados; **CSV viejo sin las columnas → sigue calibrando y no menciona el tema** *"en vez de adivinar"* |


---

## 8. El modelo de datos

Tres formatos persistentes: **SQLite** (`out/index.sqlite`), **`.npy`** (un archivo por
embedding, en `out/embeddings/`), y **CSV + JSON** (manifiestos y scores).

### 8.1 El esquema SQLite — DDL literal

Es el esquema real de la base de producción al cerrar el proyecto. Las columnas añadidas
por migración (`ALTER TABLE ... ADD COLUMN`) aparecen al final de su tabla, sin alinear —
reproducir el DDL con la columna en su lugar natural está bien; lo que **no** debe
cambiar es el `UNIQUE` de `embeddings`.

```sql
CREATE TABLE embeddings (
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
    margen_agregado     REAL,                              -- migración
    UNIQUE (image_sha256, model_pack, rec_model_sha256, det_size)
);
CREATE INDEX ix_emb_sha ON embeddings (image_sha256);

CREATE TABLE fallos (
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
    rec_model_sha256    TEXT                               -- migración
);
CREATE INDEX ix_fallos_sha ON fallos (image_sha256);

CREATE TABLE stat_cache (
    source_path TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    sha256      TEXT    NOT NULL
);

CREATE TABLE corpus_registrados (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre     TEXT    NOT NULL,
    ruta       TEXT    NOT NULL UNIQUE,
    creado_en  TEXT    NOT NULL
);

CREATE TABLE corridas (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo               TEXT    NOT NULL,   -- 'indexado'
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
    terminada_en       TEXT,
    corpus_id          INTEGER                             -- migración
);

CREATE TABLE busquedas (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    persona              TEXT    NOT NULL,
    corpus_dir           TEXT,
    umbral               REAL,
    n_indexado           INTEGER,
    n_carpetas_indexadas INTEGER,
    creada_en            TEXT    NOT NULL,
    corpus_id            INTEGER                           -- migración
);
CREATE INDEX ix_busquedas_fecha ON busquedas (creada_en DESC);

CREATE TABLE coincidencias (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    busqueda_id  INTEGER NOT NULL,
    consulta     TEXT    NOT NULL,   -- foto de referencia
    error        TEXT,               -- si esa consulta no se pudo procesar
    persona      TEXT,               -- carpeta candidata del corpus
    archivo      TEXT,
    ruta         TEXT,
    score        REAL,
    orden        INTEGER
);
CREATE INDEX ix_coinc_busqueda ON coincidencias (busqueda_id);

CREATE TABLE consolidado (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    busqueda_id     INTEGER NOT NULL,
    persona         TEXT    NOT NULL,
    mejor           REAL,
    promedio        REAL,
    n_consultas     INTEGER,
    n_fotos_corpus  INTEGER,
    mejor_ruta      TEXT,
    por_consulta    TEXT,      -- JSON {consulta: score}
    orden           INTEGER
);
CREATE INDEX ix_consol_busqueda ON consolidado (busqueda_id);
```

**Lo que NO hay y es deliberado:**

- **Ninguna FK.** `corridas.corpus_dir` y `busquedas.corpus_dir` son strings sueltos, no
  referencias a `corpus_registrados.id`. Eso es lo que hace que "olvidar" un corpus
  **no pierda nada**: volver a registrar la misma ruta recupera cobertura e historial
  intactos. `corpus_id` existe como conveniencia, pero el filtro real es por `corpus_dir`
  exacto, porque las filas anteriores al registro tienen `corpus_id` NULL.
- **Ningún índice sobre `embeddings.source_path`.** `cobertura()` hace prefix-match con
  `substr(source_path, 1, ?) = ?` — no `LIKE`, porque los nombres de carpeta del corpus
  traen `_` y `%`, que `LIKE` interpretaría como comodines.
- **El embedding no está en la base.** Va a un `.npy` aparte; la fila sólo guarda
  `npy_path`. Un BLOB de 2 KB × 215 mil filas haría la base inmanejable para las
  consultas de conteo, que son las frecuentes.

### 8.2 El CSV de scores — las 18 columnas

Las **7 primeras son contrato** (hay una prueba que las fija literalmente):

```
img_a, img_b, same_person, score, det_score_a, det_score_b, notes
```

Las 11 restantes son auditoría:

```
pair_ok, error_a, error_b, n_faces_a, n_faces_b,
face_selection_a, face_selection_b, sha256_a, sha256_b, provider_a, provider_b
```

Reglas del formato:

- **Un par que falló la extracción tiene `score` vacío**, no `0`. Meterlo como 0
  contaminaría la distribución non-match con un fallo de detección. Queda en
  `descartados` y se cuenta aparte.
- Las rutas se guardan **tal como venían en el manifiesto** — típicamente relativas a la
  carpeta del manifiesto (`../data/yo/01.jpg`). De ahí que `_resolver_foto()` exista.
- `provider_a`/`provider_b` viajan al CSV aunque el provider **no** esté en la llave de
  caché: así el reporte puede avisar si el set salió de providers mezclados.
- Un CSV viejo sin esas columnas sigue siendo analizable: el reporte simplemente **no
  menciona el tema** en vez de adivinar.

### 8.3 El manifiesto JSON

Una lista de objetos. Cuatro claves por entrada:

```json
{"img_a": "../data/ana/ana_01.jpg", "img_b": "../data/ana/ana_03.jpg",
 "same_person": true, "notes": "interior vs exterior, luz muy distinta"}
```

**Las rutas se resuelven relativas al propio archivo de manifiesto.** Desde `manifests/`
se escribe `../data/yo/01_ancla.jpg`.

`notes` no es decorativo:

> *"Llena `notes` en serio. Cuando veas un par match con score bajo, la nota es lo único
> que te va a decir si fue el ángulo, la luz o los cinco años de diferencia. Es la
> columna que convierte un CSV en un diagnóstico."*

El único manifiesto versionado es `manifests/ejemplo.json` (8 match + 7 non-match = 15
pares, con nombres inventados ana/beto/cris/dani). Su valor es pedagógico: cada `notes`
enseña **qué eje de dificultad** cubre ese par — *"misma sesion, misma luz — caso facil,
sirve de techo"*, *"5 anios de diferencia"*, *"hermanos — el caso que rompe el
threshold"*, *"rasgos genuinamente distintos — piso"*.

### 8.4 Variables de entorno — toda la configuración

Leídas **a nivel de módulo** en `facid/config.py`:

| Env var | Default | Gobierna |
|---|---|---|
| `FACID_DATA` | `<repo>/data` | `DATA_DIR` |
| `FACID_OUT` | `<repo>/out` | `OUT_DIR` → `EMBEDDINGS_DIR`, `INDEX_DB` |
| `FACID_CORPUS` | `C:\Moibe\code\chaturlist\rostros` | `CORPUS_DIR` (bootstrap del registro) |
| `FACID_MODEL_ROOT` | `<repo>` | `MODEL_ROOT` |
| `FACID_MODEL_PACK` | `buffalo_l` | `MODEL_PACK` |
| `FACID_DEVICE` | `cuda` | `DEFAULT_DEVICE` |

Del lado del front: `VITE_API_URL` (def. `http://127.0.0.1:8077`).
Del lado de `dev.mjs`: `API_DIR`, `API_HOST`, `API_PORT`, `API_HEALTH_PATH`,
`API_ENTRYPOINT`, `API_READY_TIMEOUT_MS`, `MIN_API_VERSION`.

Constantes no configurables: `ALLOWED_MODULES = ("detection", "recognition")`
(*"Los otros módulos del pack (landmarks 3D, genderage) no se usan y solo agregan
superficie de fallo y tiempo de carga"*), `DET_SIZE = (640, 640)`
(*"cambia el crop y por lo tanto el embedding → forma parte de la llave de caché.
Cambiarlo invalida embeddings previos, a propósito"*),
`DEFAULT_FACE_POLICY = FacePolicy.STRICT`.

---

## 9. Hallazgos empíricos — lo que sólo se sabe por haberlo corrido

Esta sección es la que **no se puede re-derivar leyendo código**. Son mediciones sobre
datos reales, hechas durante el proyecto. Si se recrea el sistema, estos números son la
referencia contra la cual comparar.

### 9.1 El reintento con margen rescata el 90% del corpus ⭐

Distribución real de `margen_agregado` sobre 214.940 embeddings del corpus de
producción:

| `margen_agregado` | filas | qué significa |
|---|---|---|
| `0.5` | **191.895** (89,3%) | sólo se detectó tras rellenar 50% de borde |
| `0.0` | 19.234 (8,9%) | se detectó directo, sin ayuda |
| `NULL` | 2.104 (1,0%) | extraídos antes de que la idea existiera |
| `1.0` | 1.707 (0,8%) | necesitó 100% de borde |

**Nueve de cada diez caras del corpus no se habrían encontrado sin el reintento.**
El corpus son recortes de rostro ya cortados por otra herramienta, muy pegados a la
cara, y SCRFD necesita contexto alrededor para disparar. Sin este mecanismo el proyecto
habría concluido que el corpus "casi no tiene caras".

Es el hallazgo más valioso del proyecto y la razón por la que `extract.py` tiene el
reintento. La implementación: si el crop es ≤400 px y da `NO_FACE`, se reintenta con
`cv2.BORDER_REPLICATE` al 0.5 y luego al 1.0, **y el bbox se devuelve a coordenadas de
la imagen original** restando el padding. Arriba de 400 px no se reintenta: *"arriba del
limite el margen no aporta"*.

### 9.2 Rendimiento — las dos mediciones que motivaron `os.scandir`

| Operación | Patrón lento | Patrón rápido | Medido |
|---|---|---|---|
| `descubrir_corpus()` sobre ~47k carpetas | `Path.iterdir()` + `is_file()`/`is_dir()` | `os.scandir` | **53,8 s → 1,3 s** |
| `GET /api/corpus/resumen` sobre ~47k carpetas | `Path.iterdir()` + `is_dir()` | `os.scandir` | **5,5 s → 0,225 s** |

La causa es la misma en los dos casos: `is_dir()` hace **un `stat()` por entrada**,
mientras que `scandir` trae el tipo en la propia entrada del directorio. El segundo caso
apareció meses después del primero, en otro archivo, en cuanto el corpus creció: vale la
pena buscar activamente este patrón al recrear.

Otras cifras de rendimiento:

- Indexar el corpus completo en **CPU**: horas. Con la caché tibia (stat cache + caché
  de fallos), reindexar completo: **segundos**. Por eso el front eliminó los controles
  de "límite de carpetas": acotar sólo sirve para dejar fuera cosas ya indexadas.
- Cargar el modelo (325 MB de ONNX): varios segundos la primera vez. Por eso el API
  importa `facid.runtime` **dentro** de las funciones y `/api/entorno` no se llama al
  abrir la app.
- La búsqueda 1:N es **síncrona** y rápida incluso con el corpus completo indexado: sólo
  extrae las pocas fotos de consulta y compara contra la caché.

### 9.3 La calibración: los thresholds no convergen ⭐

Se corrió `calibrate` sobre los **9 CSVs** acumulados en `out/`. El threshold de
operación (FMR observada 0) salió en un rango de **0,10 a 0,45**.

Lo que explica la dispersión **no es el número de pares, es el número de personas**:

| sets con… | threshold típico |
|---|---|
| 3 personas | ~0,11 |
| 4 personas | ~0,35 – 0,45 |

Un set de 3 personas tiene 3 pares non-match; con 3 observaciones, "cero falsas
aceptaciones" se consigue con casi cualquier corte, así que el algoritmo devuelve el
más permisivo que todavía cumple. No es que esos sets midan un sistema distinto: es que
**no tienen resolución suficiente para distinguir un threshold de otro**.

**El `0.181` hardcodeado en Run es `0.1803`**, el threshold de `FMR <= 0%` del CSV
`outsmall.csv`. Está puesto como punto de partida editable, no como verdad: Run busca en
una población distinta (recortes del corpus) de aquella sobre la que se calibró.

**Conclusión práctica, y la respuesta a "¿tiene caso hacer más tests de calibración?":**
no, mientras el set siga teniendo 3-4 personas. Más pares sobre las mismas fotos angostan
los intervalos sin agregar evidencia. Lo que mueve la aguja es **más personas**, con
parecidos reales entre ellas. Ésta es exactamente la tesis que el README y la página
"El set" defienden — y quedó confirmada empíricamente.

### 9.4 Estado de la base al cerrar el proyecto

Archivo `out/index.sqlite`, ~230 MB:

| Tabla | Filas |
|---|---|
| `embeddings` | 214.940 |
| `fallos` | 5.514 (NO_FACE 5.452 · MULTIPLE_FACES 62) |
| `stat_cache` | 243.981 |
| `corridas` | 29 |
| `busquedas` | 8 |
| `corpus_registrados` | 2 |

Cobertura reportada por el front: **214.874 con rostro · 220.380 procesadas · ~102.032
en el corpus (último recorrido completo)**. La discrepancia entre "procesadas" y "en el
corpus" es real y está explicada en pantalla: el corpus crece, y la cifra del total es
del último recorrido completo, no un conteo al segundo.

Tasa de fallo de detección sobre el material real: **~2,5%** (5.514 de 220.380), y de
esos, prácticamente todos son `NO_FACE`. Sólo 62 casos de `MULTIPLE_FACES` — el corpus
son recortes, casi nunca traen dos caras.

### 9.5 Versiones exactas de la máquina donde funcionó

| Componente | Versión |
|---|---|
| Python | 3.11.9 |
| numpy | 1.26.4 (`<2.0` obligatorio) |
| opencv-python | 4.11.0 |
| onnxruntime | 1.29.0 |
| insightface | 0.7.3 |
| fastapi | 0.141.1 |
| svelte | 5.56.1 |

Pesos: pack `buffalo_l`, **5 archivos `.onnx`, ~325 MB** en total. De ellos sólo se
cargan dos (`det_10g.onnx` para detección SCRFD, `w600k_r50.onnx` para reconocimiento
ArcFace/ResNet50, 512-d); los otros tres se excluyen vía `ALLOWED_MODULES`.

> *"El pack `buffalo_l` usa SCRFD para detección y ArcFace sobre **ResNet50** —
> no ResNet100, que es el de `antelopev2` (`glintr100.onnx`). Por eso `doctor` reporta el
> **sha256 de cada `.onnx`** y no sólo el nombre del pack: **la etiqueta puede mentir,
> el hash no.**"*

---

## 10. Puesta en marcha

### 10.1 Linux + NVIDIA (el camino previsto: `setup.sh`)

```bash
./setup.sh              # instala el venv y los modelos
./setup.sh --cuda-pip   # ademas instala CUDA/cuDNN como ruedas pip
./setup.sh --cpu        # solo CPU: instala onnxruntime en vez de -gpu
```

El script es de 122 líneas, `set -euo pipefail`, y **termina corriendo `facid doctor`**:

> *"Termina corriendo `facid doctor`, que es quien de verdad dice si quedaste en GPU o en
> CPU. Si el doctor dice CPU y esperabas GPU, el setup NO quedo bien."*

Pasos: (0) avisa si no es Linux · (1) `nvidia-smi` y detección de **Blackwell/sm_120**
(*"exige onnxruntime-gpu >=1.22 sobre CUDA 12.8+. Con una version anterior el provider
CUDA carga pero no tiene kernels y onnxruntime se cae a CPU en silencio"*) · (2) crea el
venv, valida el módulo `venv`, avisa si falta `gcc`, instala **`numpy<2.0` y `cython`
ANTES** porque *"deben existir antes de compilar insightface"* · (2b) instala
dependencias, **desinstalando siempre el `onnxruntime` contrario**:

```bash
# Evita que convivan onnxruntime y onnxruntime-gpu: ambos exponen el mismo
# modulo y cual gana depende del orden de instalacion. Fuente clasica de
# "tengo onnxruntime-gpu instalado pero corre en CPU".
```

· (2c) opcionalmente CUDA/cuDNN por pip (*"facid.runtime las precarga con ctypes al
arrancar, asi que no hace falta exportar LD_LIBRARY_PATH"*) · (3) descarga los modelos
(*"Unica vez que este proyecto toca la red. La inferencia es 100% local."*) ·
(4) **verificación** con `facid doctor --device cuda --json out/entorno.json`, y si falla
sugiere `--cuda-pip` o `--cpu`.

### 10.2 Windows — lo que `setup.sh` no cubre ⭐

Ésta fue la máquina real de desarrollo y uso. **`setup.sh` no corre aquí**; hay que
instalar a mano, y hay un escollo que no está documentado en el repo:

**insightface 0.7.3 no tiene wheel para Python 3.11 en Windows: se compila desde
fuente.** Para eso hace falta:

1. **Visual Studio Build Tools 2022** con el workload "Desarrollo para el escritorio con
   C++" (el compilador MSVC + Windows SDK).
2. Abrir la terminal con el entorno del compilador cargado, o cargarlo a mano:
   ```
   "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64
   ```
3. `set DISTUTILS_USE_SDK=1` antes del `pip install`.
4. `numpy<2.0` y `cython` instalados **antes** (igual que en `setup.sh`): insightface
   compila extensiones Cython contra la ABI de numpy 1.x.

Sin eso, el `pip install insightface==0.7.3` falla con un error de compilación que no
dice nada útil sobre lo que falta.

El resto es directo:

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip install -r api\requirements.txt
cd web && npm install
```

Los modelos se descargan solos la primera vez que se carga el runtime, o a mano con el
heredoc de Python del paso 3 de `setup.sh`.

### 10.3 Los accesos directos de Windows

Tres `.bat` en `scripts/`, pensados para usarse desde el escritorio:

**`arrancar_app.bat`** — un solo comando levanta las dos cosas.

```
REM Un solo comando levanta LAS DOS COSAS: web\scripts\dev.mjs arranca uvicorn
REM (API en el 8077), espera a que /health responda, y recien entonces lanza
REM Vite (tablero en el 1000). Por eso no hace falta un .bat por proceso.
REM
REM Si el API ya esta arriba, dev.mjs lo detecta y NO levanta un segundo: se
REM engancha al que hay. Y si el 8077 lo tiene otro servicio que no es facid,
REM avisa y no arranca, en vez de competir por la misma base.
```
Valida `.venv\Scripts\python.exe` y `web\node_modules` (ambos con `pause` + `exit /b 1`),
avisa si el puerto 1000 ya está ocupado (*"Vite tiene strictPort:false, asi que si el
1000 esta ocupado se mueve al 1001 y el tablero abriria en otra direccion sin decir nada
aqui"*) con un `choice /c SN`, imprime el mapa de URLs, y corre `npm run dev`.

**`indexar_corpus.bat`** — la corrida larga, sin navegador.

```
REM Esto NO necesita el tablero ni Vite: habla directo con facid y escribe en
REM la MISMA cache (out\index.sqlite) que usa Run. Lo que se indexe aqui ya
REM queda disponible para buscar desde el navegador, y al reves.
REM
REM Es la corrida larga: decenas de miles de fotos, horas en CPU. Se puede
REM cortar con Ctrl+C sin perder nada — la proxima vez retoma donde quedo,
REM porque la cache es por contenido (sha256), no por corrida.
```
Detecta si el API está arriba y avisa de la duplicación de trabajo (*"Dos procesos
indexando el mismo corpus no corrompen nada (la cache es por sha256 y SQLite espera su
turno), pero duplican el trabajo"*), remitiendo a
`http://127.0.0.1:8077/api/corpus/indexar/estado`.
Dos detalles: `set PYTHONUNBUFFERED=1` (*"sin esto las lineas de avance no se ven hasta
que se llena el buffer"*) y `--device cpu` explícito (*"esta maquina no tiene GPU NVIDIA,
y el default de facid es cuda"*). `%*` reenvía argumentos extra.

**`ver_totales.bat`** — sólo consulta.

```
REM Solo CONSULTA: no carga el modelo ni toca una sola foto, sale todo de
REM out\index.sqlite. Por eso responde al instante aunque el corpus tenga
REM decenas de miles de fotos, y da igual si hay una indexacion corriendo.
```

Los tres hacen `cd /d "%~dp0.."` (o `..\web`) para ser independientes del directorio
desde el que se invocan, y terminan en `pause` para que la ventana no se cierre.

**`scripts/gif_persona.py`** — utilidad aparte, no CLI:

```python
"""Arma un GIF animado con los rostros indexados de una persona del corpus.

Vive en scripts/ y no en el CLI de facid a proposito: `facid` es el
instrumento de medicion (extraer, comparar, calibrar) y esto es una utilidad
de visualizacion. Meterlo ahi ensuciaria esa frontera.

Usa las fotos que TIENEN rostro detectado (las que estan en embeddings), no
todo el contenido de la carpeta: un GIF con los recortes que dieron NO_FACE
mostraria nucas y manos entre las caras.
"""
```
Abre SQLite en modo sólo lectura (`file:{db}?mode=ro`, `uri=True`), ordena los archivos
por **número y no por texto** (*"Alfabeticamente '122943' < '9524', que dejaria el GIF en
un orden que no corresponde a como se fueron capturando las fotos"*), importa PIL
perezosamente, y omite los archivos ilegibles contándolos en vez de abortar.

### 10.4 Correr sin nada de esto

```bash
python -m facid init-manifest data -o manifests/mi_set.json
python -m facid run-manifest manifests/mi_set.json -o out/scores.csv
python -m facid calibrate out/scores.csv
```

El tercero no importa onnxruntime: la calibración se puede correr en cualquier máquina,
aunque la extracción haya ocurrido en otra.

---

## 11. Historia del proyecto

**64 commits, del 2026-08-25 al 2026-10-04.** 68 archivos versionados, 13.130 líneas.

El arco, en tres fases:

**Fase 1 — el PoC de calibración 1:1** (agosto). El primer commit ya trae el pipeline
completo con harness: `ebe27e1 PoC de verificación facial 1:1 con harness de
calibración`. El encargo era responder *"¿en qué valor de similitud trazas la línea, y
con qué evidencia?"* — de ahí la frase del README: **"Si el resultado es «funciona», el
PoC falló."** Aquí nacen las invariantes de §2: separación en tres etapas, caché por
contenido, `score >= threshold` como contrato, errores como códigos, y sobre todo la
honestidad estadística (Clopper-Pearson, resolución del set, jackknife por persona).

**Fase 2 — el tablero** (septiembre). SvelteKit 5 encima del API, bajo la regla de
dependencia estricta. La parte interesante no es el CRUD sino la **traducción del
argumento estadístico a pantalla**: el histograma con textura sobre lo mal clasificado,
"la resolución del set", "los pares no son independientes", el jackknife como tabla.
El front se diseñó para que sea difícil sacar una conclusión deshonesta.

**Fase 3 — Run y el corpus** (septiembre-octubre). Es donde el proyecto se desvía de su
"fuera de alcance" original: búsqueda **1:N** contra un corpus externo grande. Trae
casi todo lo que hace al sistema interesante de recrear:

- El **reintento con margen** (§9.1), nacido de descubrir que el 90% del corpus no se
  detectaba.
- La **caché de fallos** y la **stat cache**, sin las cuales reindexar es inviable.
- **WAL**, nacido de `database is locked` durante indexaciones de horas.
- El **historial persistido** en SQLite: *"lo unico que vivia SOLO en memoria del
  proceso. Sin esto, un reinicio dejaba la pantalla en blanco aunque el trabajo siguiera
  en disco."*
- Los **dos Events** de pausa y cancelación.
- **Multi-corpus administrable desde el front** (la última feature grande), con
  `_resolver_corpus` como frontera de seguridad.

Los últimos commits son pulido de UI: el pastel de dos anillos, el pie fijo, el renombre
de "Labs" a "Calibración", y una tanda de iconos de información (`3618c82`, `d5ca1fb`,
`5d1e436`, `571079d`, `ae50268`). Es un buen indicador de madurez: cuando lo que queda
por hacer es explicar mejor lo que ya funciona.

Convención de mensajes de commit a lo largo de todo el repo: **imperativo o descriptivo
en español, una línea, sin prefijos de tipo** (`Normalizar finales de linea a LF`,
`El device de Entorno arranca en cpu`). Sin co-autores, sin footers generados.

---

## 12. Problemas conocidos, contradicciones y cabos sueltos

Esto es lo que **está mal o incompleto** en el repo al momento de archivarlo. Si se
recrea, arreglar; si se lee el original, no confiar en estos puntos.

### Bugs reales

1. **`coincidencias.ruta` siempre es NULL en el historial.**
   `busqueda.buscar()` nunca emite la clave `"ruta"` en cada coincidencia — la añade el
   endpoint `/api/corpus/buscar` *después* (`c["ruta"] = f"{c['persona']}/{c['archivo']}"`),
   pero `historial.guardar_busqueda()` lee la coincidencia **antes** de ese paso. El
   síntoma no se ve porque al releer una búsqueda el front reconstruye la ruta a partir
   de `persona` y `archivo`. Al recrear: o `buscar()` emite `ruta`, o la columna sobra.

2. **La docstring de `facid/__init__.py` está desactualizada** respecto al alcance real
   del paquete (no menciona `busqueda`, `historial` ni el reintento con margen).

### Documentación que miente

3. **`README.md` raíz, sección "Fuera de alcance"**, lista *"búsqueda 1:N"* y *"UI"* como
   no implementados. Ambos existen (`facid/busqueda.py` + Run; `web/`). La sección nunca
   se actualizó cuando el proyecto creció.

4. **`api/README.md` documenta 11 endpoints; el código tiene 26.** Faltan todos los de
   corpus/Run/historial, `/api/mover-foto` y `/api/subir-fotos`. También dice "sólo
   lectura salvo dos POST" cuando hay 11 POST.

5. **El comentario de `.callout-pastel`** en `run/+page.svelte` dice "siempre ancla a la
   izquierda"; el código ya decide el lado por `cosA >= 0`. **El código manda.**

### Código muerto

6. `api.store()` y `api.renombrarCorpus()` están definidos en el cliente y no los usa
   ninguna página. `GET /api/store` y `POST /api/corpus/{id}/renombrar` existen en el API.
7. `Resultados.barrido?: Tasas[]` y `Traslape.threshold_libre_de_error` están tipados y
   no se renderizan.
8. `estado.versionApi` se llena en `cargar()` y no se muestra en ninguna parte.
9. `Distribucion.media`, `.p25`, `.p75` tipados, sin uso en la UI.

### Trampas estructurales que NO son bugs (no "arreglar" por accidente)

10. **Polaridad invertida de los dos Events**: `_permiso_indexar` set=**seguir**;
    `_cancelar_indexar` set=**detener**. Es correcto; parece un error.
11. **Dos protocolos distintos de `on_progreso`** en `api/main.py`: 4 args posicionales
    para la corrida, un dict para el indexado.
12. **`expanduser()` sin `resolve()`** en los tres sitios que producen una ruta de corpus.
    Un `resolve()` "de limpieza" rompería el prefix-match de `cobertura()` **en silencio**.
13. **`localStorage` en el top-level de `estado.svelte.ts`** — sólo viable con `ssr=false`.
14. **No existe `svelte.config.js`**; la config vive en `vite.config.ts`.
15. **Ids reservados por sección en los tests** (§7.3): reusar un id rompe otra prueba
    a distancia, por la caché compartida por sha256.

### Lo que falta y se sabe que falta

16. **Sin liveness / PAD.** Comparación de imágenes estáticas y nada más. Esto sí es
    alcance real, no un olvido.
17. **Sin deploy, a propósito.** Del `web/README.md`:
    > *"Esto no lleva `adapter-node`, ni GitHub Action, ni pm2, ni bloque de nginx — la
    > desviación del patrón habitual es deliberada: el tablero muestra fotos de personas
    > que dieron consentimiento para un experimento local. Ponerlo en un dominio público
    > sería sacar esas caras de la máquina. Corre en `localhost` y ahí se queda."*
18. **Los pesos no son de uso comercial.** El código de InsightFace es MIT; los pesos
    pre-entrenados están licenciados sólo para research no comercial. **No integrar en
    nada de la empresa sin resolver licenciamiento primero.**

---

## 13. Orden de reconstrucción sugerido

Si hay que rearmar esto desde cero, éste es el orden que minimiza el trabajo tirado.
Cada paso deja algo verificable.

1. **Esqueleto + `config.py` + `errors.py` + `util.py`.** Las env vars a nivel de módulo,
   `ErrorCode`, `FacePolicy`, `sha256_file`, `utc_now_iso`. Nada que probar todavía, pero
   todo lo demás depende de esto y de que se lea el entorno **en el import**.

2. **`compare.py` + `decide.py`** y la sección `[1]` de los tests. Son 60 líneas entre
   los dos y fijan el contrato más importante del sistema: `score >= threshold`.
   Si esto queda bien, el resto no puede desviarse.

3. **`extract.py` + los dobles de prueba** (`FakeApp` con el id en el píxel) y las
   secciones `[2]` y `[2b]`. **Incluir el reintento con margen desde el principio** — es
   el 90% del corpus (§9.1), no un refinamiento posterior.

4. **`store.py`** con la llave de caché completa, WAL, `synchronous=NORMAL`,
   `timeout=30.0`, stat cache, caché de fallos, commits por lotes de 50. Sección `[3]`,
   incluida la prueba de concurrencia real. Hacerlo bien aquí evita los dos bugs más
   caros del proyecto original (`database is locked` y el reindexado que tarda horas).

5. **`runtime.py`.** Interrogar la sesión ONNX construida, **nunca**
   `get_available_providers()`. `facid doctor` con el sha256 de cada `.onnx`.
   A partir de aquí ya se puede correr contra el modelo real.

6. **`harness.py` + `calibrate.py` + `dependencia.py`** y las secciones `[4]`, `[5]`,
   `[6]`, `[7]`, `[8]`. Éste es el entregable original: manifiesto → CSV → reporte con
   intervalos honestos. El `calibrate` no debe importar onnxruntime.

7. **`cli.py`.** Hasta aquí el proyecto es completo y usable sin una línea de HTTP.
   **Verificar que funcione así antes de seguir** — es la regla de dependencia en la
   práctica, no en el papel.

8. **`busqueda.py` + `historial.py`** con `os.scandir`, los dos `Event`, el multi-corpus
   y el bootstrap. Secciones `[7b]`, `[7c]`, `[7d]`.

9. **`api/main.py`** entero: sandboxing primero (`_dentro`, `_resolver_corpus`,
   `_resolver_foto`), luego los GET, luego los POST, luego la concurrencia.
   `tests/test_api.py` completo, con el orden de montaje correcto.

10. **`web/`**: `vite.config.ts` + `+layout.ts` + `api.ts` + `estado.svelte.ts` +
    `+layout.svelte` (el sistema visual completo de §6.5). Luego las páginas en orden de
    dependencia: `/` → `/pares` → `/set` → `/entorno` → `/run` → `/corpus`.
    `scripts/dev.mjs` al final, cuando ya hay algo que orquestar.

11. **Los `.bat`, `setup.sh` y `gif_persona.py`.** Comodidad, no sistema.

**Lo que hay que copiar literalmente y no reescribir con otras palabras:** los
comentarios que explican bugs ya resueltos, los textos de producto del front (los
`Info`, los estados vacíos, el banner de API caída, los párrafos de "El set"), y las
invariantes de §2. Esos párrafos son el resultado de haber chocado con cada problema una
vez; reescribirlos "mejor" es la forma más rápida de volver a chocar.

---

*Fin del handoff. Escrito el 2026-10-04, sobre el repo en su commit `3618c82`.*
