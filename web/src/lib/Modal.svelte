<script lang="ts">
	// Modal propio — nunca confirm()/alert() nativos: rompen el lenguaje visual
	// de la app y no se pueden explicar. Mismo patrón en todo el tablero: scrim
	// + tarjeta, cierra con clic en el fondo, Escape o ×. Lo usan el lightbox de
	// fotos de Run/Corpus, "olvidar corpus" y "borrar búsqueda".
	import type { Snippet } from 'svelte';

	let {
		abierto,
		cerrar,
		titulo = '',
		ancho = '30rem',
		children,
		acciones
	}: {
		abierto: boolean;
		cerrar: () => void;
		titulo?: string;
		ancho?: string;
		children: Snippet;
		acciones?: Snippet;
	} = $props();

	function tecla(e: KeyboardEvent) {
		if (abierto && e.key === 'Escape') cerrar();
	}
</script>

<!-- svelte:window tiene que vivir en el nivel raiz del componente, no
     dentro de un bloque {#if} — por eso el guard va adentro del handler. -->
<svelte:window onkeydown={tecla} />

{#if abierto}
	<div class="scrim" role="presentation" onclick={(e) => e.target === e.currentTarget && cerrar()}>
		<div class="tarjeta-modal" role="dialog" aria-modal="true" aria-label={titulo || 'Diálogo'} style="max-width: {ancho}">
			<div class="cabeza">
				{#if titulo}<h2>{titulo}</h2>{/if}
				<button class="x" onclick={cerrar} aria-label="Cerrar">×</button>
			</div>
			<div class="cuerpo">{@render children()}</div>
			{#if acciones}<div class="acciones">{@render acciones()}</div>{/if}
		</div>
	</div>
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 100;
		background: rgba(5, 12, 40, 0.62);
		backdrop-filter: blur(3px);
		-webkit-backdrop-filter: blur(3px);
		display: grid;
		place-items: center;
		padding: 1.5rem;
	}
	.tarjeta-modal {
		width: 100%;
		max-height: calc(100vh - 3rem);
		overflow: auto;
		background: rgba(18, 36, 98, 0.96);
		border: 1px solid #fff;
		border-radius: 16px;
		box-shadow: 0 16px 48px rgba(0, 0, 0, 0.45);
		padding: 1rem 1.2rem 1.1rem;
	}
	.cabeza {
		display: flex;
		align-items: flex-start;
		gap: 1rem;
	}
	.cabeza h2 {
		flex: 1;
		margin: 0.15rem 0 0.7rem;
	}
	.x {
		margin-left: auto;
		padding: 0.1rem 0.55rem;
		font-size: 1.1rem;
		line-height: 1.2;
	}
	.acciones {
		display: flex;
		justify-content: flex-end;
		gap: 0.6rem;
		margin-top: 1rem;
	}
</style>
