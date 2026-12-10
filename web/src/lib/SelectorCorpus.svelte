<script lang="ts">
	// Selector del corpus activo, compartido por Run y Corpus: el corpus elegido
	// vive en el estado compartido (estado.corpusActivo), así que cambiarlo en
	// una página lo cambia en la otra.
	//
	// El cliente nunca manda una ruta cruda salvo aquí, al REGISTRAR un corpus
	// nuevo: de ahí en adelante todo viaja como corpus_id, y el API resuelve la
	// raíz contra su registro (ver _resolver_corpus en api/main.py).
	import { onMount } from 'svelte';
	import { api } from './api';
	import Modal from './Modal.svelte';
	import { cargarCorpusRegistrados, estado, mensajeDe } from './estado.svelte';

	// Sin props: cada página reacciona por su cuenta a estado.corpusActivo.

	let agregando = $state(false);
	let nombre = $state('');
	let ruta = $state('');
	let guardando = $state(false);
	let error = $state<string | null>(null);
	// Confirmación a medida, no un confirm() nativo: mismo patrón que el
	// lightbox de fotos en Run (scrim + tarjeta, cierra con fondo/Escape/×).
	// Olvidar NO borra nada de lo indexado, y el modal lo dice.
	let confirmarOlvido = $state(false);

	const activo = $derived(estado.corpusRegistrados.find((c) => c.id === estado.corpusActivo) ?? null);

	// onMount y no $effect: con cero corpus registrados, cargar asigna otro
	// arreglo vacío, el efecto se volvería a disparar y no pararía nunca.
	onMount(() => {
		cargarCorpusRegistrados().catch((e) => (error = mensajeDe(e)));
	});

	async function guardar(e: SubmitEvent) {
		e.preventDefault();
		error = null;
		guardando = true;
		try {
			const nuevo = await api.registrarCorpus(nombre.trim(), ruta.trim());
			await cargarCorpusRegistrados();
			estado.corpusActivo = nuevo.id;
			agregando = false;
			nombre = '';
			ruta = '';
		} catch (err) {
			error = mensajeDe(err);
		} finally {
			guardando = false;
		}
	}

	async function olvidar() {
		if (!activo) return;
		error = null;
		try {
			await api.olvidarCorpus(activo.id);
			confirmarOlvido = false;
			await cargarCorpusRegistrados();
		} catch (err) {
			error = mensajeDe(err);
			confirmarOlvido = false;
		}
	}
</script>

<div class="selector">
	<div class="fila">
		<label for="sel-corpus" class="et">Corpus</label>
		{#if estado.corpusRegistrados.length}
			<select id="sel-corpus" bind:value={estado.corpusActivo}>
				{#each estado.corpusRegistrados as c (c.id)}
					<option value={c.id}>{c.nombre}{c.existe ? '' : ' (no se encuentra la carpeta)'}</option>
				{/each}
			</select>
			{#if activo}
				<code class="ruta" title={activo.ruta}>{activo.ruta}</code>
				<button class="olvidar" onclick={() => (confirmarOlvido = true)}>olvidar</button>
			{/if}
		{:else}
			<span class="tenue">Todavía no hay ningún corpus registrado.</span>
		{/if}
		<button class="agregar" onclick={() => (agregando = !agregando)} aria-expanded={agregando}>+ agregar corpus</button>
	</div>

	{#if activo && !activo.existe}
		<p class="aviso-mal">
			La carpeta de este corpus ya no existe en disco. Lo ya indexado sigue en la caché, pero no se
			pueden mostrar sus fotos ni volver a indexarlo.
		</p>
	{/if}

	{#if agregando}
		<form class="nuevo" onsubmit={guardar}>
			<label>
				<span class="et">Nombre</span>
				<input type="text" bind:value={nombre} placeholder="rostros de la fiesta" required />
			</label>
			<label class="crece">
				<span class="et">Ruta de la carpeta</span>
				<input type="text" bind:value={ruta} placeholder="C:\ruta\al\corpus" required />
			</label>
			<button type="submit" disabled={guardando || !nombre.trim() || !ruta.trim()}>
				{guardando ? 'Guardando…' : 'Guardar'}
			</button>
			<button type="button" onclick={() => (agregando = false)}>Cancelar</button>
			<p class="tenue nota">
				Una subcarpeta por persona. Sólo se lee: el corpus no se modifica, y las fotos nunca salen
				de esta máquina.
			</p>
		</form>
	{/if}

	{#if error}<p class="aviso-mal">{error}</p>{/if}
</div>

<!-- El scrim, el cierre con fondo/Escape/× y el svelte:window viven en Modal.svelte. -->
<Modal abierto={confirmarOlvido} cerrar={() => (confirmarOlvido = false)} titulo="¿Olvidar este corpus?">
	{#if activo}
		<p><strong>{activo.nombre}</strong> deja de aparecer en el selector.</p>
		<p>
			No se borra nada: ni las fotos, ni lo ya indexado, ni el historial de búsquedas. Si después lo
			vuelves a registrar con la misma ruta (<code>{activo.ruta}</code>), recuperas su cobertura y su
			historial intactos.
		</p>
	{/if}
	{#snippet acciones()}
		<button onclick={() => (confirmarOlvido = false)}>Cancelar</button>
		<button class="peligro" onclick={olvidar}>Olvidar</button>
	{/snippet}
</Modal>

<style>
	.selector {
		margin-bottom: 1rem;
	}
	.fila {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.6rem;
	}
	.et {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.ruta {
		max-width: 28rem;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.olvidar {
		font-size: 0.8rem;
		padding: 0.25rem 0.6rem;
	}
	.agregar {
		border-style: dashed;
		background: transparent;
	}
	.nuevo {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: 0.6rem;
		margin-top: 0.7rem;
		padding: 0.8rem;
		border: 1px dashed rgba(255, 255, 255, 0.4);
		border-radius: 12px;
	}
	.nuevo label {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	.nuevo .crece {
		flex: 1;
		min-width: 16rem;
	}
	.nuevo .crece input {
		width: 100%;
	}
	.nota {
		flex-basis: 100%;
		margin: 0;
		font-size: 0.8rem;
	}
	.aviso-mal {
		margin: 0.5rem 0 0;
		padding: 0.45rem 0.7rem;
		border: 1px solid var(--mal);
		border-radius: 9px;
		color: var(--ink);
		background: rgba(248, 113, 113, 0.12);
	}
	:global(button.peligro) {
		border-color: var(--mal);
		background: rgba(248, 113, 113, 0.2);
	}
</style>
