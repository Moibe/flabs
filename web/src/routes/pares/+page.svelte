<script lang="ts">
	// Pares: las dos fotos de cada par junto a su score — lo que en un CSV no se
	// ve. Cero llamadas al API: todo sale de estado.datos (ya cargado) y del
	// threshold compartido, así que lo que aquí es "error" es exactamente lo que
	// el panorama cuenta como error en ese mismo threshold.
	import { api, type Par } from '$lib/api';
	import { datosOk, estado, posicionDe, sc, veredicto, type Veredicto } from '$lib/estado.svelte';

	let soloErrores = $state(false);
	let tipo = $state<'todos' | 'match' | 'nonmatch'>('todos');
	let orden = $state<'fila' | 'score_asc' | 'score_desc'>('fila');

	const d = $derived(datosOk());

	const ETIQUETA: Record<Veredicto, string> = {
		correcto: 'correcto',
		falsa_aceptacion: 'falsa aceptación',
		falso_rechazo: 'falso rechazo',
		sin_score: 'sin score'
	};

	const filas = $derived.by(() => {
		if (!d) return [];
		let v = d.pares.map((p) => ({ p, ver: veredicto(p.pair_ok ? p.score : null, p.same_person, estado.threshold) }));
		if (tipo !== 'todos') v = v.filter(({ p }) => p.same_person === (tipo === 'match'));
		if (soloErrores) v = v.filter(({ ver }) => ver === 'falsa_aceptacion' || ver === 'falso_rechazo');
		if (orden !== 'fila') {
			const s = orden === 'score_asc' ? 1 : -1;
			// Los sin score al final, en cualquier orden.
			v = [...v].sort((a, b) => {
				if (a.p.score === null) return 1;
				if (b.p.score === null) return -1;
				return s * (a.p.score - b.p.score);
			});
		}
		return v;
	});

	const nErrores = $derived(
		d
			? d.pares.filter((p) => {
					const v = veredicto(p.pair_ok ? p.score : null, p.same_person, estado.threshold);
					return v === 'falsa_aceptacion' || v === 'falso_rechazo';
				}).length
			: 0
	);

	function errorDe(p: Par): string | null {
		return p.error_a || p.error_b ? [p.error_a, p.error_b].filter(Boolean).join(' · ') : null;
	}
</script>

<svelte:head><title>Pares · facid</title></svelte:head>

<header class="cabeza">
	<h1>Pares</h1>
	{#if d}
		<p class="tenue">
			En threshold <span class="num">{sc(estado.threshold, 3)}</span>: {nErrores}
			{nErrores === 1 ? 'error' : 'errores'} de {d.pares.length} pares. El threshold se mueve en el
			<a href="/">Panorama</a>.
		</p>
	{/if}
</header>

{#if !d}
	<p class="tenue">
		{#if estado.cargando}Cargando…{:else}No hay resultados que mostrar todavía: ve al <a href="/">Panorama</a>.{/if}
	</p>
{:else}
	<div class="filtros tarjeta">
		<label class="check"><input type="checkbox" bind:checked={soloErrores} /> sólo errores</label>
		<label>
			<span class="et">Tipo</span>
			<select bind:value={tipo}>
				<option value="todos">todos</option>
				<option value="match">match (misma persona)</option>
				<option value="nonmatch">non-match (distintas)</option>
			</select>
		</label>
		<label>
			<span class="et">Orden</span>
			<select bind:value={orden}>
				<option value="fila">como en el CSV</option>
				<option value="score_asc">score ascendente</option>
				<option value="score_desc">score descendente</option>
			</select>
		</label>
		<span class="tenue num">{filas.length} visibles</span>
	</div>

	{#if filas.length === 0}
		<p class="tenue">Nada que mostrar con estos filtros.</p>
	{/if}

	<div class="rejilla">
		{#each filas as { p, ver } (p.fila)}
			<article class="par tarjeta v-{ver}">
				<div class="fotos">
					{#each [{ img: p.img_a, foto: p.foto_a }, { img: p.img_b, foto: p.foto_b }] as f}
						<figure>
							{#if f.foto}
								<img src={api.fotoUrl(f.foto)} alt={f.img} loading="lazy" style="object-position: {posicionDe(f.foto)}" />
							{:else}
								<div class="sin-foto tenue">no está en data/</div>
							{/if}
							<figcaption title={f.img}>{f.img}</figcaption>
						</figure>
					{/each}
				</div>
				<div class="pie-par">
					<span class="badge b-{ver}">{ETIQUETA[ver]}</span>
					<span class="tipo tenue">{p.same_person ? 'match' : 'non-match'}</span>
					<span class="score num">{p.pair_ok ? sc(p.score) : '—'}</span>
				</div>
				{#if errorDe(p)}<p class="err">{errorDe(p)}</p>{/if}
				{#if p.notes}<p class="tenue nota">{p.notes}</p>{/if}
			</article>
		{/each}
	</div>
{/if}

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	.filtros {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 1rem;
		padding: 0.7rem 1rem;
	}
	.filtros label {
		display: flex;
		align-items: center;
		gap: 0.45rem;
	}
	.et {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.rejilla {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
		gap: 0.9rem;
	}
	.par {
		margin: 0;
		padding: 0.7rem;
		border-width: 2px;
	}
	/* Nunca sólo color: el borde acompaña al badge con texto. */
	.v-falsa_aceptacion,
	.v-falso_rechazo {
		border-color: var(--mal);
	}
	.v-correcto {
		border-color: rgba(74, 222, 128, 0.55);
	}
	.v-sin_score {
		border-style: dashed;
	}
	.fotos {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 0.5rem;
	}
	figure {
		margin: 0;
		min-width: 0;
	}
	img,
	.sin-foto {
		width: 100%;
		aspect-ratio: 1;
		object-fit: cover;
		border-radius: 9px;
		display: block;
		background: rgba(0, 0, 0, 0.25);
	}
	.sin-foto {
		display: flex;
		align-items: center;
		justify-content: center;
		font-size: 0.8rem;
	}
	figcaption {
		font-size: 0.72rem;
		color: var(--ink-3);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		margin-top: 0.25rem;
	}
	.pie-par {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin-top: 0.55rem;
	}
	.score {
		margin-left: auto;
		font-size: 1.05rem;
		color: var(--ink);
	}
	.tipo {
		font-size: 0.78rem;
	}
	.badge {
		font-size: 0.72rem;
		font-weight: 600;
		padding: 0.15rem 0.5rem;
		border-radius: 999px;
		border: 1px solid currentColor;
	}
	.b-correcto {
		color: var(--bien);
	}
	.b-falsa_aceptacion,
	.b-falso_rechazo {
		color: var(--mal);
	}
	.b-sin_score {
		color: var(--ink-3);
	}
	.err {
		font-size: 0.78rem;
		color: var(--mal);
		margin: 0.4rem 0 0;
	}
	.nota {
		font-size: 0.78rem;
		margin: 0.3rem 0 0;
	}
</style>
