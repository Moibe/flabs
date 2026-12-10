# facid — PoC de verificación facial 1:1

Pipeline local que recibe dos imágenes y devuelve un score de similitud, más un
harness de evaluación para **calibrar el threshold con datos propios**.

El entregable no es un script que compara dos fotos. Es un experimento medible:
al terminar debes poder responder *en qué valor de similitud trazas la línea, y
con qué evidencia*. Si el resultado es "funciona", el PoC falló.

Encima de eso creció **Run**: búsqueda 1:N de una persona dentro de un corpus
externo grande y sin clasificar (ver [más abajo](#run-búsqueda-1n-en-un-corpus)).

La memoria de diseño completa (invariantes, el porqué de cada decisión,
hallazgos empíricos y problemas conocidos) está en
[`docs/HANDOFF.md`](docs/HANDOFF.md). Este repo se reconstruyó a partir de ese
documento. Donde difieren, manda el código: los puertos pasaron de 1000/8077 a
**5200/8007**, y los problemas que lista su §12 ya están corregidos.

---

## Restricciones

| Restricción | Detalle |
|---|---|
| **Uso** | Investigación personal, **no comercial**. El código de InsightFace es MIT; **los pesos pre-entrenados no**: están licenciados solo para research no comercial. No integrar en nada de la empresa sin resolver licenciamiento primero. |
| **Alcance** | **Sin liveness / PAD.** Solo comparación de imágenes estáticas. |
| **Ejecución** | 100% local. La única vez que se toca la red es la descarga inicial de los pesos. Ninguna inferencia sale de la máquina. |
| **Datos** | Solo fotos propias o con consentimiento explícito. Ver [`data/README.md`](data/README.md). |

---

## Instalación

### Ubuntu + NVIDIA

```bash
git clone <este-repo> facid && cd facid
./setup.sh                # o ./setup.sh --cuda-pip   si no tienes CUDA de sistema
                          # o ./setup.sh --cpu        para forzar CPU
source .venv/bin/activate
```

`setup.sh` termina corriendo `facid doctor`, que es quien **de verdad** dice si
quedaste en GPU. Si el doctor imprime CPU y esperabas GPU, el setup no sirvió —
no lo ignores.

### Windows (CPU)

`setup.sh` no corre aquí. A mano, con Python 3.11:

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install "numpy<2.0" cython
.venv\Scripts\python.exe -m pip install -r requirements.txt onnxruntime
.venv\Scripts\python.exe -m pip install -r api\requirements.txt
cd web && npm install
```

- **`numpy<2.0` y `cython` van primero**: insightface 0.7.3 compila extensiones
  Cython contra la ABI de numpy 1.x. Si pip no encuentra un wheel para tu
  Python, **compila desde fuente** y necesita *Visual Studio Build Tools 2022*
  con "Desarrollo para el escritorio con C++", la terminal con el entorno del
  compilador cargado (`vcvarsall.bat x64`) y `set DISTUTILS_USE_SDK=1`. Sin eso
  falla con un error de compilación que no dice nada útil sobre lo que falta.
- Los topes de `requirements.txt` (`opencv-python<4.12`, `onnx<1.17`) **no son
  decorativos**: sin ellos pip trae versiones que exigen numpy 2 y el import de
  insightface truena con `compiled against NumPy C-API 0x12`.
- Los pesos (`buffalo_l`, ~325 MB) van en `models/buffalo_l/`. Se descargan
  solos la primera vez que se carga el modelo; si ya los tienes en
  `~/.insightface/models/buffalo_l`, cópialos ahí.

Verificado el 2026-12-10 con Python 3.11.9, numpy 1.26.4, opencv 4.11,
onnxruntime 1.32 (CPU) e insightface 0.7.3.

### Sobre la RTX 5060 Ti (Blackwell, sm_120)

Es hardware nuevo: exige `onnxruntime-gpu >= 1.22` sobre **CUDA 12.8+** y
cuDNN 9. Con una combinación anterior, el `CUDAExecutionProvider` aparece como
disponible, la sesión se crea sin error, y onnxruntime **se cae a CPU en
silencio**. Ese es exactamente el fallo que este PoC está construido para
detectar, y por eso `runtime.py` no confía en `get_available_providers()`:
interroga la sesión ONNX ya construida de cada modelo y truena si quedó en CPU.

Si caes a CPU: los embeddings son equivalentes y **la calibración sigue siendo
válida**; solo cambia la velocidad. Corre con `--device cpu` a sabiendas en vez
de creer que estás usando la GPU.

### CPU o GPU

Las dos están soportadas de primera clase, no como parche: `--device cpu` en
cualquier comando del modelo, y `./setup.sh --cpu` instala `onnxruntime` en vez
de `onnxruntime-gpu` (**desinstalando** el otro primero — los dos exponen el
mismo módulo `onnxruntime` y si conviven, cuál gana depende del orden de
instalación; es la causa clásica de "tengo el -gpu instalado pero corre en CPU").

A la escala del set de calibración la GPU no aporta nada, y no por "son pocas fotos":

- **La extracción se paga una sola vez.** Cada foto se procesa, su embedding se
  guarda, y no se vuelve a tocar.
- **El ciclo que vas a iterar no usa el modelo.** Recalibrar, mover el
  threshold, agregar pares: todo eso es aritmética sobre el CSV. `calibrate` ni
  importa onnxruntime.

Donde sí pesa es en Run: indexar un corpus de decenas de miles de fotos en CPU
son horas.

#### Un matiz: no son bit a bit idénticos

El orden de las sumas en float32 difiere, lo que mueve el embedding ~1e-6.
Irrelevante frente a un threshold que vive en la segunda o tercera decimal.

Pero **el detector tiene un umbral adentro** (`det_thresh=0.5`). Una cara
marginal —borrosa, chica, ángulo extremo— puede quedar apenas por encima en un
provider y apenas por debajo en el otro; y un corrimiento de fracción de pixel
en el bbox cambia el recorte, que mueve el embedding bastante más que 1e-6.

Por eso el provider **no** entra en la llave de caché (forzar reprocesar todo
por 1e-6 sería peor), pero sí viaja al CSV en las columnas `provider_a` /
`provider_b`, y el reporte avisa si el set salió de providers mezclados.

---

## Uso

```bash
facid() { python -m facid "$@"; }   # o usa `python -m facid ...` directo

facid doctor                                    # entorno, provider activo, hashes
facid extract data/yo/*.jpg                     # extrae y persiste embeddings
facid compare data/yo/01_ancla.jpg data/yo/03_luz_distinta.jpg   # score crudo

facid init-manifest data -o manifests/mi_set.json   # genera el manifiesto
facid run-manifest manifests/mi_set.json -o out/scores.csv
facid calibrate out/scores.csv
```

`init-manifest` deduce las etiquetas de la estructura de carpetas: **misma
carpeta = misma persona, carpeta distinta = personas distintas**. Es el paso más
propenso a errores hecho a mano — un `same_person` equivocado envenena la
calibración y nada te avisa. Genera el archivo con las notas pre-llenadas a
partir de los nombres de archivo; tú las corriges. Hay un ejemplo comentado en
[`manifests/ejemplo.json`](manifests/ejemplo.json).

| Modo | Qué pares genera | Cuándo |
|---|---|---|
| `ancla` (default) | Cada foto contra la primera de su persona; las anclas entre sí | Reportar un threshold |
| `todos` | Todas las combinaciones posibles | Explorar |

`todos` da muchos más pares pero salidos de **las mismas fotos**, así que
estrecha los intervalos de confianza sin agregar información.

`calibrate` **no carga el modelo**: trabaja sobre el CSV. Puedes extraer en la
máquina con GPU y analizar en cualquier otra, incluso sin insightface instalado.

Códigos de salida: `0` éxito · `1` error · `2` manifiesto inválido o corpus
inexistente · `130` Ctrl+C.

---

## Run: búsqueda 1:N en un corpus

```bash
facid indexar-corpus D:/fotos/corpus --device cpu   # la corrida larga; Ctrl+C no pierde nada
facid cobertura                                     # cuántas caras llevas, al instante
```

Dos pasos separados a propósito: **indexar** sólo extrae y cachea (lo lento);
**buscar** (desde el tablero) compara tus fotos de referencia contra lo ya
indexado (casi gratis) y nunca extrae del corpus nada que no se haya indexado
antes. El corpus es una carpeta con una subcarpeta por persona.

**El reintento con margen.** Un corpus de recortes ya hechos por otra
herramienta viene pegado a la cara, y SCRFD necesita contexto alrededor para
disparar: un recorte con 0–25% de margen da `NO_FACE`. Si una imagen de ≤400 px
no tiene rostro, `extract` reintenta con 50% y luego 100% de borde replicado
(`BORDER_REPLICATE`) y devuelve el bbox en coordenadas de la imagen original.
En el corpus real de la máquina original, **9 de cada 10 caras sólo existen
gracias a esto**; con la foto de muestra de insightface, 6 de 6 recortes
ajustados dan `NO_FACE` sin reintento y se detectan todos con 50%.

Reindexar completo con la caché tibia (stat cache + caché de fallos) cuesta
segundos, no horas.

---

## Tablero visual (opcional)

Además de la CLI hay un front para ver los resultados —y sobre todo **las fotos
junto a su score**, que en un CSV no se ven.

```bash
.venv/bin/python -m pip install -r api/requirements.txt   # una vez
cd web && npm install                                     # una vez
npm run dev                                               # levanta API + front
```

| Carpeta | Qué es |
|---|---|
| [`api/`](api/) | FastAPI delgado sobre `facid`, en `127.0.0.1:8007`. Lectura, más POST explícitos |
| [`web/`](web/) | SvelteKit 5 + TS en `localhost:5200`, gradiente azul rey y barras de vidrio |

**La CLI no depende de nada de esto.** `api/` importa `facid`; `facid` nunca
importa `api/`, y hay una prueba que lo verifica leyendo el código fuente de cada
módulo. `fastapi` y `uvicorn` viven en `api/requirements.txt`, no en el de la
raíz: puedes instalar y usar la CLI completa sin ellos.

Tampoco hay lógica duplicada: el API llama a las **mismas** funciones que la
terminal. Si un número del front no cuadra con el de la CLI, es un bug de
serialización, no dos implementaciones que se separaron.

Las escrituras son todas POST explícitos (generar manifiesto, correr el
pipeline, mover o subir fotos, registrar/renombrar/olvidar un corpus, indexarlo
o detenerlo, buscar, borrar una búsqueda). Lista completa en
[`api/README.md`](api/README.md).

Tres secciones:

- **Calibración**: **El set** (fotos por persona, arrastrar para reclasificar,
  dependencia entre pares), **Entorno** (`doctor` visual + correr el pipeline),
  **Pares** (las dos fotos de cada par, filtro "sólo errores") y **Panorama**
  (histograma + slider de threshold con FMR/FNMR e intervalos vivos).
- **Run**: indexar el corpus, preparar tus fotos de referencia, buscar, e
  historial de búsquedas.
- **Corpus**: explorador filtrable (con/sin rostro, por persona, las que
  necesitaron margen).

Corre sólo en `localhost`, sin deploy ni dominio: el tablero muestra caras de
personas que dieron consentimiento para un experimento local.

### Sin abrir el tablero

En Windows hay `.bat` para lanzar todo con doble clic, sin abrir el editor:

| Script | Qué hace |
|---|---|
| [`scripts/arrancar_app.bat`](scripts/arrancar_app.bat) | Levanta **API + tablero**. Abre <http://localhost:5200> |
| [`scripts/indexar_corpus.bat`](scripts/indexar_corpus.bat) | La corrida larga, sin app |
| [`scripts/ver_totales.bat`](scripts/ver_totales.bat) | Cuántas caras llevas, al instante |
| [`scripts/gif_persona.py`](scripts/gif_persona.py) | GIF con los rostros indexados de una persona del corpus |

Escriben en la **misma** caché que usa el tablero (`out/index.sqlite`), así que
lo indexado por CLI ya está disponible para buscar desde el navegador, y al
revés.

---

## Arquitectura

```
imagen -> detección (SCRFD) -> alineación -> embedding 512-d (ArcFace) -> [persistencia]
                                                                                |
                                                    par de embeddings -> coseno -> score
                                                                                |
                                                              score + umbral -> decisión
```

Las etapas son **módulos independientes**, no una función. Esa separación es
lo que permite recalibrar, cambiar de métrica o comparar contra otro modelo sin
reprocesar una sola imagen.

| Módulo | Responsabilidad |
|---|---|
| [`facid/runtime.py`](facid/runtime.py) | Carga el modelo y **verifica el provider real**. Falla ruidoso si se pidió GPU y quedó CPU. |
| [`facid/extract.py`](facid/extract.py) | `extract_embedding(img, runtime) -> dict`. Errores tipados, reintento con margen. |
| [`facid/store.py`](facid/store.py) | `.npy` + índice SQLite (WAL) con metadata de reproducibilidad, stat cache y caché de fallos. |
| [`facid/compare.py`](facid/compare.py) | `compare(a, b) -> float`. Score crudo. **No sabe qué es un threshold.** |
| [`facid/decide.py`](facid/decide.py) | La única capa que conoce un umbral, y lo recibe como parámetro. |
| [`facid/harness.py`](facid/harness.py) | Manifiesto de pares -> CSV de scores, y generación del manifiesto desde `data/`. |
| [`facid/calibrate.py`](facid/calibrate.py) | FMR/FNMR con IC Clopper-Pearson, traslape, EER, puntos de operación, histograma. |
| [`facid/dependencia.py`](facid/dependencia.py) | Mide qué tan dependientes son los pares entre sí y qué tan frágil es el resultado. |
| [`facid/busqueda.py`](facid/busqueda.py) | Run: indexar un corpus y buscar 1:N contra lo ya indexado. |
| [`facid/historial.py`](facid/historial.py) | Corridas, búsquedas guardadas, corpus registrados y cobertura (misma base SQLite). |
| [`api/main.py`](api/main.py) | Capa HTTP para el tablero. Importa `facid`; `facid` nunca la importa. |
| [`web/`](web/) | Tablero SvelteKit. Sólo mira: no calcula nada. |

Ningún threshold está hardcodeado en ninguna función de comparación. El umbral
es el **resultado** del experimento, no una constante del código.

### Persistencia

Cada embedding se guarda como `.npy` más una fila en SQLite con: ruta de origen,
**sha256 del archivo**, `det_score`, bbox, número de rostros detectados, política
de selección, **sha256 del modelo .onnx**, `det_size`, provider activo, margen
agregado y versiones de insightface/onnxruntime/facid.

La llave de caché es `(sha256 imagen, model_pack, sha256 modelo, det_size)`.
Todo lo que puede mover un embedding entra en la llave: cambiar el modelo o el
`det_size` invalida lo guardado a propósito. Un embedding elegido con
`--face-policy largest` **no** se reutiliza bajo `strict`, porque bajo `strict`
esa imagen debe volver a fallar.

### Casos borde de la extracción

| Situación | Comportamiento |
|---|---|
| Cero rostros | `error = NO_FACE`, embedding `None` (tras el reintento con margen si la imagen es ≤400 px) |
| Múltiples rostros, `strict` (default) | `error = MULTIPLE_FACES` + el conteo y todos los `det_score`. No adivina. |
| Múltiples rostros, `largest` | Toma el de mayor área y lo **registra** en `face_selection` (`mayor_area_de_3`), que viaja hasta el CSV |
| Imagen corrupta / formato no soportado | `error = UNREADABLE_IMAGE` |
| Ruta inexistente | `error = FILE_NOT_FOUND` |

---

## El análisis de calibración

`facid calibrate out/scores.csv` genera en `out/`:

- `reporte_calibracion.txt` — el análisis completo en texto
- `sweep_fmr_fnmr.csv` — barrido de threshold 0.00 → 1.00 paso 0.01
- `histograma.png` — distribuciones match vs non-match, con la zona de traslape

y responde en pantalla las cuatro preguntas del criterio de aceptación:

1. rango de scores para la misma persona
2. rango para personas distintas
3. si se traslapan y **dónde** (ancho de la banda, cuántos pares caen dentro)
4. qué threshold elegir, con la tasa de error que aceptas a cambio

### Sobre el margen de error

Con ~15 pares, los porcentajes puntuales son casi ruido. Cada FMR y FNMR se
reporta con su **intervalo de confianza binomial exacto (Clopper-Pearson 95%)**,
porque el criterio de aceptación pide "un número con su margen de error conocido"
y sin el intervalo ese número no existe.

Consecuencia concreta: **0 falsas aceptaciones en 7 pares non-match no es
"FMR = 0%"** — el intervalo al 95% llega hasta ~41%. El reporte marca con `(*)`
todo objetivo más fino que la resolución del set (con `n` pares non-match, la
FMR no-nula más chica medible es `1/n`) para que no confundas "no observé
errores" con "no hay errores".

### Los pares no son independientes, y eso importa

Clopper-Pearson asume que cada par es una observación independiente. **En un set
de verificación facial eso es falso**: los pares se construyen combinando un
puñado de fotos, y la foto ancla suele aparecer en casi todos los pares match de
su persona. Si esa foto salió mal, no arrastra un par: arrastra todos los suyos,
juntos.

Por eso los intervalos que imprime el reporte son **optimistas** — el verdadero
es más ancho. Con 3-4 personas no hay forma honesta de corregirlo, así que en
lugar de fingir precisión el reporte hace dos cosas:

- **Sección 0 — composición del set.** Cuántos pares sobre cuántas fotos de
  cuántas personas, y en cuántos pares participa la foto más reusada. Las
  identidades se deducen de los propios pares match por transitividad, así que
  también detecta **contradicciones de etiquetado**.
- **Sección de fragilidad — jackknife por persona.** Quita a una persona
  completa, recalcula el threshold, y repite con cada una. Si el threshold se
  mueve mucho, el número no describe tu sistema: describe a esa persona.

La conclusión práctica: para afirmar algo más fino, lo que hace falta son más
**personas**, no más pares. En la máquina original, 9 CSVs acumulados dieron
thresholds de 0.10 a 0.45 — y lo que explicaba la dispersión era el número de
personas (3 vs 4), no el de pares.

Convención, idéntica en `decide.py` y en `calibrate.py`:

```
aceptar el par  <=>  score >= threshold
FMR(t)  = fracción de pares NON-MATCH con score >= t   (falsa aceptación)
FNMR(t) = fracción de pares MATCH     con score <  t   (falso rechazo)
```

Un par que falló la extracción **no** entra como score 0: queda excluido y
contado aparte. Meterlo contaminaría la distribución con un fallo de detección.

---

## Pruebas

```bash
python tests/test_pipeline_sin_modelo.py   # pipeline: 170 aserciones
python tests/test_api.py                   # API: 133 aserciones
cd web && npm run check                    # tipos del front
```

Sustituyen el modelo por un doble de prueba y ejercitan el pipeline completo
—contrato de extracción, reintento con margen, persistencia, harness,
calibración, dependencia, búsqueda 1:N, historial y el sandbox de rutas del
API— sin necesitar insightface ni GPU. Los números de calibración están
verificados a mano contra un set de scores conocido.

No validan insightface ni CUDA. Eso lo verifica `facid doctor` en la máquina real.

---

## Fuera de alcance (no implementado, a propósito)

Liveness / PAD · captura desde cámara o video · fine-tuning · cualquier
integración con servicios de nube · deploy del tablero.

(El encargo original también dejaba fuera la búsqueda 1:N y la UI; las dos
crecieron después — Run y el tablero — sin cambiar las invariantes del núcleo.)

---

## Nota sobre el modelo

El pack `buffalo_l` usa **SCRFD** para detección (`det_10g.onnx`) y **ArcFace
sobre ResNet50** para embeddings (`w600k_r50.onnx`, 512-d) — no ResNet100, que
es el de `antelopev2` (`glintr100.onnx`). Da igual para el diseño del PoC, pero
el número importa al comparar contra resultados publicados.

Por eso `doctor` reporta el **sha256 de cada `.onnx`** y no solo el nombre del
pack: la etiqueta puede mentir, el hash no.
