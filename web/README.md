# facid — tablero

SvelteKit 5 + TypeScript. Sólo **mira**: no calcula nada que no salga de
`facid` a través de [`api/`](../api/). Si un número de aquí no cuadra con el de
la CLI, es un bug de serialización, no dos implementaciones que se separaron.

```bash
npm install          # una vez
npm run dev          # levanta el API (uvicorn, 127.0.0.1:8007) y luego Vite (localhost:5200)
npm run dev:web-only # sólo Vite, si el API ya corre aparte
npm run check        # tipos (svelte-check)
npm run build        # build estático en build/
```

`npm run dev` necesita el `.venv` en la raíz del repo con `api/requirements.txt`
instalado. Si el 8007 ya tiene un `facid api` corriendo, se engancha a él; si lo
tiene otro servicio, no lo mata y sugiere `API_PORT=8008 npm run dev`. Los
detalles y las variables de entorno están arriba de [`scripts/dev.mjs`](scripts/dev.mjs).

## Sin deploy, a propósito

> Esto no lleva `adapter-node`, ni GitHub Action, ni pm2, ni bloque de nginx — la
> desviación del patrón habitual es deliberada: el tablero muestra fotos de personas
> que dieron consentimiento para un experimento local. Ponerlo en un dominio público
> sería sacar esas caras de la máquina. Corre en `localhost` y ahí se queda.

El `adapter-static` con `fallback` existe sólo para que `npm run build` produzca
algo servible en local; el API acepta por CORS únicamente `localhost` /
`127.0.0.1` en los puertos de desarrollo.

## Configuración, en dos lugares inusuales

- **No hay `svelte.config.js`.** La config de SvelteKit va inline en
  `vite.config.ts`, dentro de `sveltekit({...})` (soportado desde kit 2.62).
  `svelte-kit sync` avisa "No Svelte config file found": es inofensivo.
- **SPA pura**: `src/routes/+layout.ts` apaga `ssr` y `prerender`. El estado
  compartido lee `localStorage` en el top-level del módulo, y eso sólo funciona
  porque nunca corre en el servidor.

## Mapa

| Ruta | Qué es |
|---|---|
| `/` | **Panorama**: histograma, slider de threshold, FMR/FNMR con IC vivo, las cuatro respuestas |
| `/set` | **El set**: fotos por persona; arrastrar reencuadra, ✥ mueve el archivo, ✓ saca de la corrida |
| `/entorno` | **Entorno**: `doctor` visual, generar manifiesto, correr el pipeline |
| `/pares` | **Pares**: las dos fotos de cada par con su veredicto en el threshold actual |
| `/run` | **Run**: indexar un corpus, fotos de referencia, buscar 1:N, historial |
| `/corpus` | **Corpus**: explorador de lo indexado (con/sin rostro, por persona, con margen) |

`localStorage` guarda dos claves y nada más: `facid.fotosExcluidas` y
`facid.recortes` (preferencias de este browser, nunca datos del dominio).

Cero dependencias de runtime: todo lo de `package.json` es `devDependencies`.
