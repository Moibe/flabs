<script lang="ts">
	import { page } from '$app/state';
	import { estado } from './estado.svelte';

	// Las tres secciones. Cada una dice cuándo está activa en vez de deducirlo
	// por descarte: con dos bastaba un "es Run o no", con tres eso se vuelve
	// una cadena de condiciones que hay que tocar cada vez que se agrega una.
	// Labs es la que no tiene prefijo propio (vive en /, /set, /pares…), así
	// que se define como "ninguna de las otras".
	// El orden del arreglo es el orden en pantalla.
	const SECCIONES = [
		{ href: '/set', etiqueta: 'Calibración', prefijo: null },
		{ href: '/run', etiqueta: 'Run', prefijo: /^\/run/ },
		{ href: '/corpus', etiqueta: 'Corpus', prefijo: /^\/corpus/ }
	];

	function activa(prefijo: RegExp | null): boolean {
		const ruta = page.url.pathname;
		if (prefijo) return prefijo.test(ruta);
		return !SECCIONES.some((s) => s.prefijo?.test(ruta));
	}

	// Tilt 3D, sutil a propósito (1.2°): que el vidrio se sienta físico sin
	// marear a nadie.
	let tiltX = $state(0);
	let tiltY = $state(0);
	function mover(e: MouseEvent) {
		const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
		const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1; // -1..1
		const ny = ((e.clientY - rect.top) / rect.height) * 2 - 1;
		const MAX = 1.2;
		tiltX = -ny * MAX;
		tiltY = nx * MAX;
	}
	function soltar() {
		tiltX = 0;
		tiltY = 0;
	}
</script>

<!-- El mousemove sólo alimenta el tilt decorativo; no es una interacción que
     haga falta exponer a lectores de pantalla ni al teclado. -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<header
	class="topnav"
	onmousemove={mover}
	onmouseleave={soltar}
	style="transform: perspective(900px) rotateX({tiltX}deg) rotateY({tiltY}deg);"
>
	<a class="marca" href="/">
		<span class="logo" aria-hidden="true">◐</span>
		<span>facid</span>
	</a>
	<nav aria-label="Secciones">
		{#each SECCIONES as s (s.href)}
			<a class="pill" class:activa={activa(s.prefijo)} href={s.href} aria-current={activa(s.prefijo) ? 'page' : undefined}
				>{s.etiqueta}</a
			>
		{/each}
	</nav>
	<span class="spacer"></span>
	<!-- Sólo "API apagada": sin API tampoco funciona Run. El CSV en cambio es de
	     Labs — vive en el sidebar de esa sección, no aquí donde se ve en
	     cualquier página. -->
	{#if estado.apiCaida}
		<span class="chip-caida">API apagada</span>
	{/if}
</header>

<style>
	.topnav {
		position: fixed;
		top: 1rem;
		left: 1rem;
		right: 1rem;
		height: var(--topnav-height);
		z-index: 30;
		display: flex;
		align-items: center;
		gap: 1.25rem;
		padding: 0 1.1rem;
		background: rgba(255, 255, 255, 0.012);
		backdrop-filter: blur(8px) saturate(110%);
		-webkit-backdrop-filter: blur(8px) saturate(110%);
		border: 1px solid #fff;
		border-radius: 16px;
		box-shadow:
			inset 0 1px 0 rgba(255, 255, 255, 0.08),
			0 4px 16px rgba(0, 0, 0, 0.12);
		transition: transform 0.12s ease-out;
		will-change: transform;
	}
	.marca {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		text-decoration: none;
		font-weight: 700;
		font-size: 1.15rem;
		letter-spacing: 0.01em;
		color: var(--ink);
	}
	.logo {
		font-size: 1.3rem;
	}
	nav {
		display: flex;
		gap: 0.4rem;
	}
	.pill {
		text-decoration: none;
		color: var(--ink-2);
		font-size: 0.9rem;
		padding: 0.38rem 0.95rem;
		border-radius: 999px;
		border: 1px solid transparent;
		transition:
			background 0.15s,
			border-color 0.15s;
	}
	.pill:hover {
		background: rgba(255, 255, 255, 0.08);
		color: var(--ink);
	}
	.pill.activa {
		color: var(--ink);
		background: rgba(255, 255, 255, 0.14);
		border-color: rgba(255, 255, 255, 0.55);
	}
	.spacer {
		flex: 1;
	}
	.chip-caida {
		font-size: 0.78rem;
		padding: 0.25rem 0.7rem;
		border-radius: 999px;
		border: 1px solid var(--mal);
		background: rgba(248, 113, 113, 0.18);
		color: var(--ink);
	}
</style>
