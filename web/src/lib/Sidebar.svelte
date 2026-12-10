<script lang="ts">
	import { page } from '$app/state';
	import { cargar, estado } from './estado.svelte';

	let { collapsed, toggleCollapsed }: { collapsed: boolean; toggleCollapsed: () => void } = $props();

	const ITEMS = [
		{ href: '/set', etiqueta: 'El set', nota: 'qué tanto vale lo que mide' },
		{ href: '/entorno', etiqueta: 'Entorno', nota: 'correr el pipeline' },
		{ href: '/pares', etiqueta: 'Pares', nota: 'caso por caso' },
		{ href: '/', etiqueta: 'Panorama', nota: 'elegir el threshold' }
	];

	let sidebarWidth = $state(240);

	// El ancho real se publica a CSS para que <main> deje exactamente ese hueco:
	// el sidebar crece con el nombre del CSV más largo (acotado), y un ancho
	// fijo en main dejaría o un hueco o un encime.
	// El !collapsed es necesario: al colapsar, el <aside> sale del DOM y
	// clientWidth iría a 0, haciendo que main saltara mal.
	$effect(() => {
		if (typeof document !== 'undefined' && !collapsed) {
			document.documentElement.style.setProperty('--sidebar-width', `${sidebarWidth}px`);
		}
	});

	// Tilt 3D, idéntico al del TopNav.
	let tiltX = $state(0);
	let tiltY = $state(0);
	function mover(e: MouseEvent) {
		const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
		const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;
		const ny = ((e.clientY - rect.top) / rect.height) * 2 - 1;
		const MAX = 1.2;
		tiltX = -ny * MAX;
		tiltY = nx * MAX;
	}
	function soltar() {
		tiltX = 0;
		tiltY = 0;
	}

	function elegirCsv(e: Event) {
		void cargar((e.currentTarget as HTMLSelectElement).value);
	}
</script>

{#if !collapsed}
	<aside
		class="sidebar"
		bind:clientWidth={sidebarWidth}
		onmousemove={mover}
		onmouseleave={soltar}
		style="transform: perspective(900px) rotateX({tiltX}deg) rotateY({tiltY}deg);"
	>
		<div class="bloque-csv">
			<span class="et">CSV de scores</span>
			{#if estado.csvs.length > 1}
				<select value={estado.csv} onchange={elegirCsv} aria-label="CSV de scores">
					{#each estado.csvs as c (c)}
						<option value={c}>{c}</option>
					{/each}
				</select>
			{:else}
				<code class="csv">out/{estado.csv}</code>
			{/if}
			{#if estado.cargando}<span class="tenue mini">cargando…</span>{/if}
		</div>

		<nav aria-label="Calibración">
			{#each ITEMS as it (it.href)}
				<a href={it.href} class:activo={page.url.pathname === it.href} aria-current={page.url.pathname === it.href ? 'page' : undefined}>
					<span>{it.etiqueta}</span>
					<span class="nota">{it.nota}</span>
				</a>
			{/each}
		</nav>

		<p class="aviso">La CLI es la fuente de verdad. Esto sólo la mira.</p>

		<button class="colapsar" onclick={toggleCollapsed} aria-label="Ocultar el panel lateral">«</button>
	</aside>
{:else}
	<button class="reveal-handle" onclick={toggleCollapsed} aria-label="Mostrar el panel lateral">»</button>
{/if}

<style>
	.sidebar {
		position: fixed;
		top: calc(2rem + var(--topnav-height));
		left: 1rem;
		bottom: calc(1rem + var(--pie-height));
		width: max-content;
		min-width: 240px;
		max-width: 380px;
		z-index: 20;
		display: flex;
		flex-direction: column;
		gap: 1.2rem;
		padding: 1.1rem 1rem;
		background: rgba(255, 255, 255, 0.012);
		backdrop-filter: blur(8px) saturate(110%);
		-webkit-backdrop-filter: blur(8px) saturate(110%);
		border: 1px solid #fff;
		border-radius: 16px;
		box-shadow:
			inset 0 1px 0 rgba(255, 255, 255, 0.08),
			0 4px 16px rgba(0, 0, 0, 0.12);
		transition: transform 0.12s ease-out;
		overflow-y: auto;
	}
	.bloque-csv {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}
	.et {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.csv {
		align-self: flex-start;
		white-space: nowrap;
	}
	.mini {
		font-size: 0.75rem;
	}
	nav {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	nav a {
		display: flex;
		flex-direction: column;
		text-decoration: none;
		padding: 0.5rem 0.7rem;
		border-radius: 10px;
		border: 1px solid transparent;
		color: var(--ink-2);
	}
	nav a:hover {
		background: rgba(255, 255, 255, 0.07);
		color: var(--ink);
	}
	nav a.activo {
		background: rgba(255, 255, 255, 0.13);
		border-color: rgba(255, 255, 255, 0.45);
		color: var(--ink);
	}
	.nota {
		font-size: 0.74rem;
		color: var(--ink-3);
	}
	.aviso {
		margin-top: auto;
		font-size: 0.8rem;
		color: var(--ink-3);
		max-width: 15rem;
	}
	.colapsar {
		align-self: flex-start;
		padding: 0.25rem 0.7rem;
	}
	.reveal-handle {
		position: fixed;
		top: calc(2rem + var(--topnav-height) + 0.5rem);
		left: 0.25rem;
		z-index: 25;
		padding: 0.5rem 0.45rem;
		background: rgba(255, 255, 255, 0.012);
		backdrop-filter: blur(8px) saturate(110%);
		-webkit-backdrop-filter: blur(8px) saturate(110%);
		border: 1px solid #fff;
		border-radius: 16px;
		box-shadow:
			inset 0 1px 0 rgba(255, 255, 255, 0.08),
			0 4px 16px rgba(0, 0, 0, 0.12);
	}
</style>
