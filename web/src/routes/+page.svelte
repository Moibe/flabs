<script lang="ts">
	// Panorama: el histograma, el slider de threshold y las cuatro respuestas
	// del criterio de aceptación. No calcula nada que no esté en el CSV: los
	// conteos locales son aritmética sobre los scores que ya mandó el API, y los
	// intervalos (Clopper-Pearson sale de scipy) se piden a /api/tasas.
	import { api, type Tasas } from '$lib/api';
	import Histograma from '$lib/Histograma.svelte';
	import Info from '$lib/Info.svelte';
	import { datosOk, estado, mensajeDe, pct, sc, scoresDe } from '$lib/estado.svelte';

	const d = $derived(datosOk());
	const scores = $derived(d ? scoresDe(d) : { match: [], nonmatch: [] });

	// Conteos locales para que el slider responda al instante. Es la MISMA regla
	// que decide.py (score >= threshold), no una reimplementación del análisis:
	// los intervalos de confianza siguen viniendo del API, o sea de scipy.
	const conteos = $derived.by(() => {
		const t = estado.threshold;
		const fp = scores.nonmatch.filter((s) => s >= t).length;
		const fn = scores.match.filter((s) => s < t).length;
		return {
			fp,
			fn,
			nNonmatch: scores.nonmatch.length,
			nMatch: scores.match.length,
			fmr: scores.nonmatch.length ? fp / scores.nonmatch.length : null,
			fnmr: scores.match.length ? fn / scores.match.length : null
		};
	});

	// El intervalo sí se pide al API (debounced): no se recalcula Clopper-Pearson
	// en TypeScript, porque entonces habría dos implementaciones que podrían
	// separarse y el front mentiría distinto que la terminal.
	let ci = $state<Tasas | null>(null);
	let errorCi = $state<string | null>(null);

	$effect(() => {
		// Leer las dependencias ANTES del early-return: si el primer run sale por
		// el return, un $effect sólo rastrea lo que alcanzó a leer, y nunca
		// volvería a correr al cambiar el threshold o el csv.
		const t = estado.threshold;
		const csv = estado.csv;
		if (!d) return;
		const h = setTimeout(async () => {
			try {
				ci = await api.tasas(csv, t);
				errorCi = null;
			} catch (e) {
				errorCi = mensajeDe(e);
			}
		}, 140);
		return () => clearTimeout(h);
	});

	// El IC mostrado sólo vale si corresponde al threshold actual; mientras
	// llega el nuevo, se marca como "calculando" en vez de mostrar uno viejo.
	const icAlDia = $derived(ci !== null && Math.abs(ci.threshold - estado.threshold) < 1e-9);

	function moverUmbral(t: number) {
		estado.threshold = t;
		estado.thresholdTocado = true;
	}

	const fmrMinima = $derived(d?.fmr_minima_medible ?? null);
	const hayAsterisco = $derived(d?.puntos.some((p) => p.resolucion_insuficiente) ?? false);
</script>

<svelte:head><title>Panorama · facid</title></svelte:head>

{#if estado.cargando && !estado.datos}
	<p class="tenue">Cargando…</p>
{:else if estado.datos && !estado.datos.ok && estado.datos.sin_datos}
	<!-- Estado inicial real: hay fotos (o no) pero nadie ha corrido el pipeline.
	     No es un error, así que no se pinta como uno. -->
	<section class="tarjeta inicial">
		<h1>Todavía no hay resultados</h1>
		<p>
			No existe <code>out/{estado.datos.csv}</code>: el pipeline no se ha corrido sobre este set. Desde la
			raíz del repo:
		</p>
		<pre>python -m facid init-manifest data -o manifests/mi_set.json
python -m facid run-manifest manifests/mi_set.json -o out/scores.csv</pre>
		<p>
			O hazlo desde el tablero: <a href="/entorno">Entorno</a> genera el manifiesto y corre el pipeline con
			las fotos de <code>data/</code>. Cuando termine, el panorama aparece aquí.
		</p>
	</section>
{:else if estado.error}
	<section class="tarjeta borde-mal">
		<h1>No se pudo leer el CSV</h1>
		<p>{estado.error}</p>
	</section>
{:else if d}
	<header class="cabeza">
		<h1>Panorama</h1>
		<p class="tenue">
			<code>{d.csv}</code> · {d.n_filas} filas · {conteos.nMatch} match · {conteos.nNonmatch} non-match
			{#if d.descartados}· <strong>{d.descartados} descartados</strong> (fallaron la extracción: no entran como
				score 0, quedan fuera){/if}
		</p>
	</header>

	{#if d.estructura.contradicciones.length}
		<section class="tarjeta borde-mal">
			<h2>Contradicciones de etiquetado: {d.estructura.contradicciones.length}</h2>
			<ul class="lista">
				{#each d.estructura.contradicciones as c}
					<li>
						<code>same_person=false</code> entre <code>{c.img_a}</code> y <code>{c.img_b}</code>, pero tus pares
						match los conectan como la misma persona. Es un error de captura: corrígelo.
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	<section class="tarjeta">
		<Histograma match={scores.match} nonmatch={scores.nonmatch} threshold={estado.threshold} onUmbral={moverUmbral} />

		<div class="slider">
			<label for="umbral">Threshold</label>
			<input
				id="umbral"
				type="range"
				min="-0.2"
				max="1"
				step="0.001"
				value={estado.threshold}
				oninput={(e) => moverUmbral(Number(e.currentTarget.value))}
			/>
			<span class="num valor">{sc(estado.threshold, 3)}</span>
			{#if d.eer}
				<button class="chico" onclick={() => moverUmbral(d.eer!.threshold)} disabled={Math.abs(estado.threshold - d.eer.threshold) < 1e-9}>
					volver al EER
				</button>
			{/if}
		</div>

		<div class="tasas">
			<div class="tasa">
				<div class="et">
					FMR · falsa aceptación
					<Info etiqueta="Qué es la FMR">
						<p>Fracción de pares <strong>non-match</strong> (personas distintas) con score ≥ threshold: el sistema
							dijo "es la misma" y no lo era.</p>
					</Info>
				</div>
				<div class="cifra num">{pct(conteos.fmr)}</div>
				<div class="detalle num">{conteos.fp} de {conteos.nNonmatch}</div>
				<div class="ic num">
					IC 95%:
					{#if errorCi}<span class="mal">{errorCi}</span>
					{:else if icAlDia && ci}[{pct(ci.fmr_ic[0])}, {pct(ci.fmr_ic[1])}]
					{:else}<span class="tenue">calculando…</span>{/if}
				</div>
			</div>
			<div class="tasa">
				<div class="et">
					FNMR · falso rechazo
					<Info etiqueta="Qué es la FNMR">
						<p>Fracción de pares <strong>match</strong> (la misma persona) con score &lt; threshold: el sistema dijo
							"son distintas" y era la misma.</p>
					</Info>
				</div>
				<div class="cifra num">{pct(conteos.fnmr)}</div>
				<div class="detalle num">{conteos.fn} de {conteos.nMatch}</div>
				<div class="ic num">
					IC 95%:
					{#if errorCi}<span class="mal">{errorCi}</span>
					{:else if icAlDia && ci}[{pct(ci.fnmr_ic[0])}, {pct(ci.fnmr_ic[1])}]
					{:else}<span class="tenue">calculando…</span>{/if}
				</div>
			</div>
		</div>
		<p class="tenue nota">0 errores observados no es 0% de error: mira el extremo alto del intervalo.</p>
	</section>

	<section class="respuestas">
		<article class="tarjeta">
			<h2>1 · Misma persona (match)</h2>
			{#if d.match.n}
				<p class="rango num">[{sc(d.match.min)}, {sc(d.match.max)}]</p>
				<p class="tenue num">
					n={d.match.n} · media {sc(d.match.media)} · mediana {sc(d.match.mediana)} · std {sc(d.match.std)}
				</p>
			{:else}<p class="tenue">(sin pares)</p>{/if}
		</article>

		<article class="tarjeta">
			<h2>2 · Personas distintas (non-match)</h2>
			{#if d.nonmatch.n}
				<p class="rango num">[{sc(d.nonmatch.min)}, {sc(d.nonmatch.max)}]</p>
				<p class="tenue num">
					n={d.nonmatch.n} · media {sc(d.nonmatch.media)} · mediana {sc(d.nonmatch.mediana)} · std {sc(d.nonmatch.std)}
				</p>
			{:else}<p class="tenue">(sin pares)</p>{/if}
		</article>

		<article class="tarjeta">
			<h2>3 · ¿Se traslapan? ¿Dónde?</h2>
			{#if d.traslape.hay_traslape === null}
				<p>Hacen falta pares de los dos tipos para hablar de traslape.</p>
			{:else if d.traslape.hay_traslape && d.traslape.zona}
				<p>
					Sí. Zona de traslape <span class="num">[{sc(d.traslape.zona[0])}, {sc(d.traslape.zona[1])}]</span>
					(ancho <span class="num">{sc(d.traslape.ancho)}</span>): caen {d.traslape.match_en_zona} match y
					{d.traslape.nonmatch_en_zona} non-match.
				</p>
				<p>Ningún threshold separa este set sin errores.</p>
			{:else if d.traslape.brecha}
				<p>
					No. Brecha <span class="num">({sc(d.traslape.brecha[0])}, {sc(d.traslape.brecha[1])})</span>; threshold
					libre de error en este set = <span class="num">{sc(d.traslape.threshold_libre_de_error)}</span>.
				</p>
				<p class="tenue">
					Ojo: con pocas personas eso casi siempre significa que al set le faltan casos difíciles, no que el
					sistema sea perfecto.
				</p>
			{/if}
			{#if d.d_prime !== null}<p class="tenue num">d′ = {d.d_prime.toFixed(2)}</p>{/if}
		</article>

		<article class="tarjeta">
			<h2>4 · Resolución del set</h2>
			{#if fmrMinima !== null}
				<p class="rango num">{pct(fmrMinima, 2)} <span class="tenue">= 1/{d.nonmatch.n}</span></p>
				<p>
					Es la FMR más chica distinta de cero que este set puede <strong>medir</strong> (1/n). Pedir menos que
					eso no es una medición, es una extrapolación. Para bajarla hacen falta más <strong>personas</strong>,
					no más pares.
				</p>
			{:else}<p class="tenue">(sin pares non-match)</p>{/if}
		</article>
	</section>

	<section class="tarjeta">
		<h2>Puntos de operación</h2>
		<p>Cada fila es un objetivo de error; "usar" mueve el slider a su threshold.</p>
		<div class="tabla-scroll">
			<table>
				<thead>
					<tr>
						<th>objetivo</th>
						<th>threshold</th>
						<th>FMR</th>
						<th>IC 95%</th>
						<th>FNMR</th>
						<th>IC 95%</th>
						<th></th>
					</tr>
				</thead>
				<tbody>
					{#each d.puntos as p}
						<tr class:actual={Math.abs(p.threshold - estado.threshold) < 1e-9}>
							<td>{p.etiqueta}{p.resolucion_insuficiente ? ' (*)' : ''}</td>
							<td class="num">{sc(p.threshold)}</td>
							<td class="num">{pct(p.fmr)}</td>
							<td class="num">[{pct(p.fmr_ic[0])}, {pct(p.fmr_ic[1])}]</td>
							<td class="num">{pct(p.fnmr)}</td>
							<td class="num">[{pct(p.fnmr_ic[0])}, {pct(p.fnmr_ic[1])}]</td>
							<td><button class="chico" onclick={() => moverUmbral(p.threshold)}>usar</button></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		{#if hayAsterisco}
			<p class="tenue nota">(*) objetivo más fino que la resolución del set: no es una medición, es una extrapolación.</p>
		{/if}
		<p class="tenue nota">
			Estos intervalos asumen pares independientes, y no lo son (ver <a href="/set">El set</a>): el verdadero es
			más ancho.
		</p>
	</section>
{/if}

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	.inicial {
		max-width: 46rem;
	}
	.inicial pre {
		white-space: pre-wrap;
	}
	.lista {
		margin: 0;
		padding-left: 1.2rem;
		color: var(--ink-2);
		line-height: 1.5;
	}
	.slider {
		display: flex;
		align-items: center;
		gap: 0.8rem;
		margin: 0.8rem 0 0.4rem;
	}
	.slider input {
		flex: 1;
	}
	.valor {
		min-width: 4.5rem;
		font-size: 1.1rem;
		color: var(--ink);
	}
	.chico {
		font-size: 0.8rem;
		padding: 0.22rem 0.6rem;
	}
	.tasas {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr));
		gap: 0.8rem;
		margin-top: 0.6rem;
	}
	.tasa {
		border: 1px solid var(--linea);
		border-radius: 12px;
		padding: 0.7rem 0.9rem;
	}
	.et {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.cifra {
		font-size: 1.6rem;
		font-weight: 650;
		color: var(--ink);
	}
	.detalle,
	.ic {
		font-size: 0.85rem;
		color: var(--ink-2);
	}
	.mal {
		color: var(--mal);
	}
	.nota {
		font-size: 0.82rem;
		margin-top: 0.7rem;
	}
	.respuestas {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(20rem, 1fr));
		gap: 0 1rem;
	}
	.rango {
		font-size: 1.3rem;
		color: var(--ink);
		margin-bottom: 0.3rem;
	}
	tr.actual td {
		color: var(--ink);
		background: rgba(255, 255, 255, 0.06);
	}
</style>
