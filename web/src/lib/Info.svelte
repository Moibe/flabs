<script lang="ts">
	// Icono "i" con una explicación que sale al pasar el mouse o al enfocarlo
	// con el teclado. Es un componente y no un title="" nativo porque lo que
	// explica suele ser más de una cosa (p. ej. qué hace cada opción de un
	// desplegable) y un tooltip nativo es texto plano, tarda ~1s en salir y no
	// se alcanza con teclado ni con el dedo.
	//
	// Va FUERA del <label> del control que explica: dentro, su texto pasaría a
	// formar parte del nombre accesible del control ("modo i").
	// No ponerlo dentro de un <p>: el contenido lleva <p> propios.
	import type { Snippet } from 'svelte';

	let {
		children,
		etiqueta = 'Más información',
		ancho = '22rem'
	}: { children: Snippet; etiqueta?: string; ancho?: string } = $props();

	const id = $props.id();
</script>

<span class="info-tip">
	<button
		type="button"
		class="i"
		aria-label={etiqueta}
		aria-describedby="{id}-pop"
		onkeydown={(e) => {
			if (e.key === 'Escape') e.currentTarget.blur();
		}}>i</button
	>
	<div class="pop" role="tooltip" id="{id}-pop">
		<div class="burbuja" style="width: {ancho}">{@render children()}</div>
	</div>
</span>

<style>
	.info-tip {
		position: relative;
		display: inline-block;
		vertical-align: middle;
	}
	.i {
		width: 1.15rem;
		height: 1.15rem;
		padding: 0;
		border-radius: 50%;
		font-size: 0.72rem;
		font-weight: 700;
		font-style: italic;
		font-family: Georgia, serif;
		line-height: 1;
		display: inline-grid;
		place-items: center;
		background: rgba(255, 255, 255, 0.1);
		border: 1px solid rgba(255, 255, 255, 0.5);
		cursor: help;
	}

	/* Visible con hover O foco. El padding-top (y no un margin) es el puente
	   entre el icono y la burbuja: con un hueco vacío en medio, el hover se
	   perdía al cruzarlo y la burbuja se cerraba antes de poder leerla. */
	.pop {
		position: absolute;
		top: 100%;
		left: 0;
		z-index: 20;
		padding-top: 0.45rem;
		opacity: 0;
		visibility: hidden;
		transform: translateY(-2px);
		transition:
			opacity 0.12s,
			transform 0.12s,
			visibility 0.12s;
	}
	.info-tip:hover .pop,
	.info-tip:focus-within .pop {
		opacity: 1;
		visibility: visible;
		transform: none;
	}

	/* Reset agresivo de herencia: la burbuja suele vivir junto a labels en
	   mayúsculas, chicas o en cursiva, y no debe heredar nada de eso. */
	.burbuja {
		max-width: min(80vw, 30rem);
		background: rgb(14, 30, 82);
		border: 1px solid rgba(255, 255, 255, 0.55);
		border-radius: 12px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
		padding: 0.75rem 0.9rem;
		color: var(--ink);
		font-size: 0.84rem;
		font-style: normal;
		font-weight: 400;
		letter-spacing: normal;
		text-transform: none;
		text-align: left;
		line-height: 1.45;
		white-space: normal;
	}
	.burbuja :global(p) {
		margin: 0 0 0.5rem;
		color: var(--ink-2);
	}
	.burbuja :global(p:last-child) {
		margin-bottom: 0;
	}
	.burbuja :global(strong) {
		color: var(--ink);
		font-weight: 650;
	}
	.burbuja :global(code) {
		font-size: 0.82em;
	}
</style>
