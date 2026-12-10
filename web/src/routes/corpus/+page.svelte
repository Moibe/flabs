<script lang="ts">
	// Explorador del corpus: lo que las tiras de Run no pueden ser.
	//
	// Con ~35 mil fotos, "mostrarlas todas" no es viable ni util: serian otras
	// tantas peticiones y elementos en el DOM, y scrollear 35 mil caras no
	// responde ninguna pregunta. Lo que sirve es FILTRAR — por persona, por
	// con/sin rostro, por las que necesitaron margen — y cargar por tandas.
	//
	// Todo sale de la caché (SQLite), no del disco: filtra al instante aunque
	// haya una indexación corriendo.
	import { page } from '$app/state';
	import { untrack } from 'svelte';
	import { api, type EstadoFoto, type FotoCorpus, type PersonaCorpus } from '$lib/api';
	import Info from '$lib/Info.svelte';
	import Modal from '$lib/Modal.svelte';
	import SelectorCorpus from '$lib/SelectorCorpus.svelte';
	// Alias: esta pagina ya usa `estado` para el filtro con_rostro/sin_rostro/
	// todas. El estado COMPARTIDO (corpus activo) es un concepto distinto.
	import { estado as estadoApp, mensajeDe, sc } from '$lib/estado.svelte';

	const POR_TANDA = 100;

	// Lectura one-shot de ?estado= (los "ver todas" de Run llegan así). Después
	// el filtro es de la página: no se sincroniza de vuelta a la URL.
	const qEstado = page.url.searchParams.get('estado');
	let estado = $state<EstadoFoto>(qEstado === 'con_rostro' || qEstado === 'sin_rostro' ? qEstado : 'todas');
	let persona = $state('');
	let soloConMargen = $state(page.url.searchParams.get('margen') === '1');

	let fotos = $state<FotoCorpus[]>([]);
	let total = $state(0);
	let cargando = $state(false);
	let error = $state<string | null>(null);
	let personas = $state<PersonaCorpus[]>([]);
	let lightbox = $state<FotoCorpus | null>(null);

	// Cada carga lleva un número: si el filtro cambió mientras volaba la
	// respuesta, la vieja se descarta en vez de pisar a la nueva.
	let pedido = 0;

	async function cargar(reiniciar: boolean) {
		if (reiniciar) {
			fotos = [];
			total = 0;
		}
		const id = estadoApp.corpusActivo;
		if (id === null) return;
		const n = ++pedido;
		cargando = true;
		error = null;
		try {
			const r = await api.fotosCorpus(id, {
				estado,
				persona: persona || null,
				solo_con_margen: soloConMargen,
				offset: reiniciar ? 0 : fotos.length,
				limite: POR_TANDA
			});
			if (n !== pedido) return;
			fotos = reiniciar ? r.fotos : [...fotos, ...r.fotos];
			total = r.total;
		} catch (e) {
			if (n === pedido) error = mensajeDe(e);
		} finally {
			if (n === pedido) cargando = false;
		}
	}

	// Cualquier cambio de filtro (o de corpus activo) reinicia la lista:
	// seguir agregando tandas sobre un filtro/corpus distinto mezclaría
	// resultados de dos consultas.
	$effect(() => {
		estado; persona; soloConMargen; estadoApp.corpusActivo; // ← dependencias explícitas
		void cargar(true);
	});

	// Las personas sólo dependen del corpus.
	$effect(() => {
		const id = estadoApp.corpusActivo;
		untrack(() => {
			personas = [];
			if (id === null) return;
			api.personasCorpus(id).then(
				(p) => {
					personas = p;
					if (persona && !p.some((x) => x.persona === persona)) persona = '';
				},
				(e) => (error = mensajeDe(e))
			);
		});
	});

	const margenTxt = (m: number | null) => (m ? `+${Math.round(m * 100)}% margen` : null);
	const quedan = $derived(Math.max(total - fotos.length, 0));
</script>

<svelte:head><title>Corpus · facid</title></svelte:head>

<header class="cabeza">
	<h1>Corpus</h1>
	<p class="tenue">Lo ya indexado, filtrable. Lo que todavía no se indexa no aparece aquí: para eso está Run.</p>
</header>

<section class="tarjeta">
	<SelectorCorpus />

	<div class="filtros">
		<label for="f-estado" class="et">Estado</label>
		<select id="f-estado" bind:value={estado}>
			<option value="todas">todas</option>
			<option value="con_rostro">con rostro</option>
			<option value="sin_rostro">sin rostro</option>
		</select>

		<label for="f-persona" class="et">Persona</label>
		<select id="f-persona" bind:value={persona}>
			<option value="">todas ({personas.length})</option>
			{#each personas as p (p.persona)}
				<option value={p.persona}>{p.persona} · {p.con_rostro}/{p.con_rostro + p.sin_rostro}</option>
			{/each}
		</select>

		<label class="check">
			<input type="checkbox" bind:checked={soloConMargen} disabled={estado === 'sin_rostro'} />
			sólo las que necesitaron margen
		</label>
		<Info etiqueta="Qué es «con margen»" ancho="26rem">
			<p>Un recorte pegado a la cara deja al detector sin contexto y da <code>NO_FACE</code>. Si una imagen chica no
				tiene rostro, la extracción reintenta agregando 50% y luego 100% de borde replicado.</p>
			<p>Estas son las caras que <strong>sólo</strong> aparecieron gracias a ese reintento. Las que no tienen rostro
				ni con margen quedan en «sin rostro».</p>
		</Info>

		<span class="tenue num conteo">{fotos.length.toLocaleString('es-MX')} de {total.toLocaleString('es-MX')}</span>
	</div>
	{#if error}<p class="mal">{error}</p>{/if}
</section>

{#if estadoApp.corpusActivo === null}
	<p class="tenue">Registra un corpus para explorarlo.</p>
{:else if !cargando && fotos.length === 0 && !error}
	<p class="tenue">Nada con estos filtros.</p>
{:else}
	<div class="rejilla">
		{#each fotos as f (f.ruta)}
			<button class="foto" class:sin={f.estado === 'sin_rostro'} onclick={() => (lightbox = f)}>
				<img src={api.corpusFotoUrl(estadoApp.corpusActivo, f.ruta)} alt={f.ruta} loading="lazy" />
				<span class="persona">{f.persona}</span>
				{#if f.estado === 'sin_rostro'}
					<span class="marca mal-t">sin rostro</span>
				{:else if margenTxt(f.margen_agregado)}
					<span class="marca ayuda-t">{margenTxt(f.margen_agregado)}</span>
				{/if}
			</button>
		{/each}
	</div>
	<div class="mas">
		{#if cargando}
			<span class="tenue">Cargando…</span>
		{:else if quedan > 0}
			<button onclick={() => cargar(false)}>cargar {Math.min(POR_TANDA, quedan)} más</button>
			<span class="tenue num">quedan {quedan.toLocaleString('es-MX')}</span>
		{/if}
	</div>
{/if}

<Modal abierto={lightbox !== null} cerrar={() => (lightbox = null)} titulo={lightbox?.ruta ?? ''} ancho="44rem">
	{#if lightbox && estadoApp.corpusActivo !== null}
		<img class="grande" src={api.corpusFotoUrl(estadoApp.corpusActivo, lightbox.ruta)} alt={lightbox.ruta} />
		<p class="num tenue">
			{#if lightbox.estado === 'sin_rostro'}
				sin rostro · {lightbox.error ?? '—'}
			{:else}
				con rostro · det {sc(lightbox.det_score, 3)}{#if margenTxt(lightbox.margen_agregado)}&nbsp;· {margenTxt(lightbox.margen_agregado)}{/if}
			{/if}
		</p>
	{/if}
</Modal>

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	.filtros {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.55rem;
	}
	.et {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.check {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 0.88rem;
		color: var(--ink-2);
	}
	.conteo {
		margin-left: auto;
	}
	.mal {
		color: var(--mal);
		margin: 0.5rem 0 0;
	}
	.rejilla {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(7.5rem, 1fr));
		gap: 0.5rem;
	}
	.foto {
		position: relative;
		padding: 0.25rem;
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
		text-align: left;
		border-radius: 10px;
		border: 1px solid var(--linea);
		background: rgba(0, 0, 0, 0.15);
	}
	/* Sin rostro: borde punteado Y la etiqueta; nunca sólo el color. */
	.foto.sin {
		border: 1px dashed var(--mal);
	}
	.foto img {
		width: 100%;
		aspect-ratio: 1;
		object-fit: cover;
		border-radius: 7px;
		display: block;
	}
	.persona {
		font-size: 0.72rem;
		color: var(--ink-2);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.marca {
		font-size: 0.68rem;
		font-family: ui-monospace, Consolas, monospace;
	}
	.mal-t {
		color: var(--mal);
	}
	.ayuda-t {
		color: var(--ayuda);
	}
	.mas {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.8rem;
		margin: 1rem 0;
	}
	.grande {
		display: block;
		max-width: 100%;
		max-height: 70vh;
		margin: 0 auto 0.6rem;
		border-radius: 10px;
	}
</style>
