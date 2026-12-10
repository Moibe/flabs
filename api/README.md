# api/ — capa HTTP delgada sobre facid

```bash
.venv/bin/python -m pip install -r api/requirements.txt
uvicorn api.main:app --host 127.0.0.1 --port 8007
```

Normalmente no se arranca a mano: `cd web && npm run dev` lo levanta, espera a
`/health` y verifica que lo que contesta en el puerto **es** este API (por el
`name` de `GET /`) antes de lanzar el tablero.

## Reglas

- **`api/` importa `facid`; `facid` nunca importa `api/`.** Hay una prueba que
  lo verifica leyendo el fuente (`tests/test_api.py`, `[api-7]`). Si un número
  del front no cuadra con el de la CLI, es un bug de serialización.
- **Sólo `127.0.0.1`.** Procesa fotos de personas que dieron consentimiento para
  un experimento local, no para exponer un puerto.
- **8007**, no 8000 (ocupado por otros proyectos en esta máquina). CORS sólo
  para `http://localhost|127.0.0.1` en 5200-5299 (el tablero y sus
  corrimientos), 4170-4199 y 5170-5199 (defaults de Vite).
- **Sólo GET y POST.** Lo destructivo va por POST.
- **Toda ruta del cliente se ancla**: `_dentro(base, rel)` (400 si escapa), la
  raíz de un corpus sale **sólo** de su id registrado (`_resolver_corpus`), y las
  rutas que vienen del CSV fallan cerrado (`_resolver_foto`).
- **Lo pesado se importa dentro de las funciones**: arrancar uvicorn no carga el
  modelo; `/health` contesta en milisegundos. El modelo se carga una vez por
  device y se reusa.

## Endpoints

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/` | `{name, version}` — firma de identidad que sondea `dev.mjs` |
| GET | `/health` | sonda de arranque |
| GET | `/api/personas` | carpetas de `data/` con sus fotos. No toca el modelo |
| GET | `/api/foto?ruta=` | sirve una imagen de `data/` |
| GET | `/api/csvs` | CSVs de `out/`, el más reciente primero, **sin los `sweep_*`** |
| GET | `/api/resultados?csv=` | el análisis completo en JSON (sin efectos secundarios: no llama a `calibrar()`). CSV inexistente → `{ok:false, sin_datos:true}` |
| GET | `/api/tasas?csv=&threshold=` | FMR/FNMR con IC en un threshold exacto |
| GET | `/api/entorno?device=` | `facid doctor` en JSON. **Carga el modelo** |
| GET | `/api/store` | resumen del índice SQLite |
| POST | `/api/manifiesto` | `init_manifest` en `manifests/`, con `excluir: list[str]` |
| POST | `/api/corrida` | `run_manifest` en un hilo. 409 si ya hay una |
| GET | `/api/corrida/estado` | lo que sondea la barra de progreso |
| POST | `/api/mover-foto` | rename real en `data/`. Mismo destino → 200 no-op; colisión → 409 |
| POST | `/api/subir-fotos` | multipart → `data/<persona>/`. Sufijo `_2` en colisión; 415 si no es imagen |
| GET | `/api/corpus/registrados` | `{corpus: [...]}` con `existe` |
| POST | `/api/corpus/registrar` | 400 nombre vacío / ruta inexistente · 409 ruta repetida |
| POST | `/api/corpus/{id}/renombrar` | 400 nombre vacío · 404 id |
| POST | `/api/corpus/{id}/olvidar` | quita del registro, **no borra lo indexado** |
| GET | `/api/corpus/resumen?corpus_id=` | `{existe, corpus_dir, n_carpetas}` (con `os.scandir`) |
| GET | `/api/corpus/foto?corpus_id=&ruta=` | igual que `/api/foto` pero sobre el corpus |
| POST | `/api/corpus/indexar` | hilo aparte. 409 si ya hay. 404 de corpus **síncrono** |
| GET | `/api/corpus/indexar/estado` | avance con desglose caché / nuevas / con y sin rostro |
| POST | `/api/corpus/indexar/detener` | se detiene entre fotos. 409 si no hay nada |
| POST | `/api/corpus/buscar` | **síncrono**: pausa la indexación, compara contra lo ya indexado y guarda en el historial |
| GET | `/api/corpus/cobertura?corpus_id=` | de SQLite, no del disco |
| GET | `/api/corpus/fotos` | página filtrable (`estado`, `persona`, `solo_con_margen`, `offset`, `limite`); `total` es el del filtro |
| GET | `/api/corpus/personas?corpus_id=` | desglose por carpeta |
| GET | `/api/busquedas?limite=&corpus_id=` | historial, filtrado por `corpus_dir` **exacto** |
| GET | `/api/busquedas/{id}` | relee del SQLite **con la misma forma que una búsqueda recién hecha** |
| POST | `/api/busquedas/{id}/borrar` | 404 si no existe |

## Concurrencia

Dos trabajos largos, cada uno con su lock y su dict de estado (los GET devuelven
una **copia**): la corrida de manifiesto y la indexación de corpus. El
`on_progreso` de la corrida recibe **4 argumentos posicionales**; el de la
indexación, **un dict**. No unificarlos por accidente.

Dos `threading.Event` sólo para la indexación, con **polaridad inversa** (es
correcto, parece un error):

- `_permiso_indexar`: *set* = seguir, *clear* = pausado. `/api/corpus/buscar` lo
  limpia antes y lo repone en un `finally`.
- `_cancelar_indexar`: *set* = detener. Se limpia al arrancar cada trabajo.

El hilo de indexación abre su propio `HistorialStore` (sqlite3 no comparte
conexiones entre hilos) **dentro** del `try`: un fallo al abrirlo tiene que verse
como error, no como un trabajo eterno con el candado puesto.
