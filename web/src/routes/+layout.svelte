<script lang="ts">
	import { page } from '$app/state';
	import type { Snippet } from 'svelte';
	import TopNav from '$lib/TopNav.svelte';
	import Sidebar from '$lib/Sidebar.svelte';
	import { api } from '$lib/api';
	import { cargar, estado } from '$lib/estado.svelte';

	let { children }: { children: Snippet } = $props();

	let collapsed = $state(false);
	function toggleCollapsed() {
		collapsed = !collapsed;
	}

	// Run y Corpus son secciones propias, sin relación con las páginas de Labs
	// (El set / Entorno / Pares / Panorama): el sidebar de esas 4 no aplica ahí.
	// Labs es la sección sin prefijo propio (vive en /, /set, /pares…),
	// de ahí que se detecte por descarte y no por una lista de rutas suyas.
	const fueraDeLabs = $derived(/^\/(run|corpus)/.test(page.url.pathname));

	// Una sola carga al arrancar; las páginas leen del estado compartido.
	// El guard cuádruple evita el loop: el efecto depende de las mismas
	// banderas que cargar() modifica.
	$effect(() => {
		if (estado.datos === null && !estado.cargando && !estado.apiCaida && !estado.error) {
			void cargar();
		}
	});

	function reintentar() {
		estado.apiCaida = false;
		estado.error = null;
		void cargar();
	}
</script>

<TopNav />
{#if !fueraDeLabs}<Sidebar {collapsed} {toggleCollapsed} />{/if}

<main class={collapsed || fueraDeLabs ? 'collapsed' : ''}>
	<div class="work-scroll">
		{#if estado.apiCaida}
			<!-- Estado de primera clase, no un error escondido en consola: el caso
			     más probable es abrir el front sin haber levantado uvicorn. -->
			<section class="tarjeta caida">
				<h1>El API no responde</h1>
				<p>
					El tablero intentó llegar a <code>{api.base}</code> y no obtuvo respuesta. Lo más probable es
					que uvicorn no esté arriba. Desde la raíz del repo:
				</p>
				<pre>.venv/Scripts/python -m uvicorn api.main:app --host 127.0.0.1 --port 8007</pre>
				<p class="tenue">
					(en Linux, <code>.venv/bin/python</code>). O, desde <code>web/</code>, <code>npm run dev</code>
					levanta las dos cosas juntas.
				</p>
				<p class="tenue">
					Si uvicorn sí está corriendo, revisa el puerto y el CORS: un origen bloqueado por CORS se ve
					idéntico a una API apagada. El API sólo acepta <code>localhost</code>/<code>127.0.0.1</code>
					en los puertos 52xx, 417x–419x y 517x–519x.
				</p>
				<p>Nada de esto es necesario para trabajar: la CLI funciona igual con la API apagada.</p>
				<button onclick={reintentar}>Reintentar</button>
			</section>
		{:else}
			{@render children()}
		{/if}
	</div>
</main>

<footer class="pie tenue">verificación 1:1 · research, no comercial</footer>

<style>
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

		/* "Salió, pero con ayuda": ni exito limpio ni fallo. Va siempre con el
		   texto «+N% margen», nunca solo el color. */
		--ayuda: #fcd34d;
	}

	:global(*) {
		box-sizing: border-box;
	}

	:global(html, body) {
		margin: 0;
		padding: 0;
	}

	:global(body) {
		min-height: 100vh;
		background: linear-gradient(135deg, #4169e1 0%, #1e3a8a 100%); /* azul rey */
		background-attachment: fixed;
		color: var(--ink);
		font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
		/* El body nunca scrollea: .work-scroll es el único scroller. */
		overflow: hidden;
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
		-webkit-backdrop-filter: blur(8px) saturate(110%);
		border: 1px solid #fff;
		border-radius: 16px;
		box-shadow:
			inset 0 1px 0 rgba(255, 255, 255, 0.08),
			0 4px 16px rgba(0, 0, 0, 0.12);
		overflow: hidden;
		transition: left 0.22s ease-out;
	}
	main.collapsed {
		left: 2rem;
	}

	.work-scroll {
		position: absolute;
		top: 16px;
		bottom: 16px;
		left: 0;
		right: 0;
		overflow-y: auto;
		overflow-x: hidden;
		padding: 0 16px;
	}

	/* Antes vivia DENTRO de .work-scroll, asi que solo se veia si scrolleabas
	   hasta el fondo de cada pagina. Fija como el topnav (afuera del marco
	   de main/sidebar) para que este siempre presente, sin importar el
	   scroll ni la pagina. main y .sidebar restan --pie-height de su propio
	   bottom para dejarle su franja sin encimarse. */
	.pie {
		position: fixed;
		left: 1rem;
		right: 1rem;
		bottom: 0;
		height: var(--pie-height);
		margin: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		font-size: 0.8rem;
	}

	.caida {
		max-width: 46rem;
		margin: 1rem auto;
		border-color: var(--mal);
	}
	.caida pre {
		white-space: pre-wrap;
	}

	/* ------------------------------------------------------------------
	   Vocabulario compartido: es el design system entero.
	   ------------------------------------------------------------------ */

	:global(.tarjeta) {
		background: rgba(255, 255, 255, 0.04);
		border: 1px solid var(--linea);
		border-radius: 14px;
		padding: 1.1rem 1.25rem;
		margin: 0 0 1rem;
	}
	/* Después de .tarjeta a propósito: misma especificidad, gana el orden. */
	:global(.borde-mal) {
		border-color: var(--mal);
	}

	:global(h1) {
		font-size: 1.45rem;
		font-weight: 650;
		margin: 0.2rem 0 0.6rem;
		letter-spacing: -0.01em;
	}
	:global(h2) {
		font-size: 1.05rem;
		font-weight: 620;
		margin: 0 0 0.6rem;
	}
	:global(h3) {
		font-size: 0.95rem;
		font-weight: 600;
		margin: 0 0 0.5rem;
	}
	:global(p) {
		line-height: 1.5;
		margin: 0 0 0.6rem;
		color: var(--ink-2);
	}
	:global(p strong) {
		color: var(--ink);
	}
	:global(.tenue) {
		color: var(--ink-3);
	}
	:global(a) {
		color: var(--ink);
	}

	:global(code) {
		font-family: ui-monospace, Consolas, monospace;
		font-size: 0.86em;
		background: rgba(0, 0, 0, 0.22);
		border-radius: 5px;
		padding: 0.08em 0.35em;
	}
	:global(pre) {
		font-family: ui-monospace, Consolas, monospace;
		font-size: 0.85rem;
		background: rgba(0, 0, 0, 0.28);
		border: 1px solid var(--linea);
		border-radius: 10px;
		padding: 0.7rem 0.9rem;
		overflow-x: auto;
		margin: 0 0 0.7rem;
		color: var(--ink);
	}

	:global(button) {
		font: inherit;
		font-size: 0.9rem;
		color: var(--ink);
		background: rgba(255, 255, 255, 0.1);
		border: 1px solid rgba(255, 255, 255, 0.35);
		border-radius: 9px;
		padding: 0.42rem 0.9rem;
		cursor: pointer;
		transition:
			background 0.15s,
			border-color 0.15s;
	}
	:global(button:hover:not(:disabled)) {
		background: rgba(255, 255, 255, 0.18);
		border-color: #fff;
	}
	:global(button:disabled) {
		opacity: 0.5;
		cursor: default;
	}
	:global(button:focus-visible),
	:global(select:focus-visible),
	:global(input:focus-visible) {
		outline: 2px solid #fff;
		outline-offset: 2px;
	}

	/* Sólido, no translúcido: el popup del <select> lo pinta el SO sobre su
	   propia superficie opaca, sin el gradiente de la página detrás. Un
	   fondo casi-transparente ahí se ve blanco puro (el bug reportado). */
	:global(select) {
		font: inherit;
		font-size: 0.9rem;
		color: var(--ink);
		background: rgba(10, 25, 70, 0.95);
		border: 1px solid rgba(255, 255, 255, 0.35);
		border-radius: 9px;
		padding: 0.38rem 0.6rem;
	}
	:global(select option) {
		background: rgb(10, 25, 70);
		color: rgba(255, 255, 255, 0.92);
	}

	:global(input[type='text']),
	:global(input[type='number']) {
		font: inherit;
		font-size: 0.9rem;
		color: var(--ink);
		background: rgba(10, 25, 70, 0.6);
		border: 1px solid rgba(255, 255, 255, 0.35);
		border-radius: 9px;
		padding: 0.38rem 0.6rem;
	}
	:global(input[type='number']) {
		font-family: ui-monospace, Consolas, monospace;
		font-variant-numeric: tabular-nums;
	}
	:global(input[type='range']) {
		accent-color: #fff;
	}
	:global(input[type='checkbox']) {
		accent-color: #fff;
	}

	:global(.tabla-scroll) {
		overflow-x: auto;
	}
	:global(table) {
		border-collapse: collapse;
		width: 100%;
		font-size: 0.88rem;
		font-variant-numeric: tabular-nums;
	}
	:global(th) {
		text-align: left;
		font-weight: 600;
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--ink-3);
		border-bottom: 1px solid var(--linea);
		padding: 0.4rem 0.6rem;
	}
	:global(td) {
		border-bottom: 1px solid var(--linea);
		padding: 0.42rem 0.6rem;
		color: var(--ink-2);
	}
	:global(td.num),
	:global(.num) {
		font-family: ui-monospace, Consolas, monospace;
		font-variant-numeric: tabular-nums;
	}
</style>
