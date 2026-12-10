<script lang="ts">
	// El set: las fotos de data/, una columna por persona. Tres gestos, tres
	// cosas distintas — y sólo una de ellas toca disco:
	//   - arrastrar la IMAGEN  -> reencuadra la miniatura (preferencia de este
	//     browser, localStorage; no toca el archivo)
	//   - arrastrar el ✥       -> MUEVE el archivo a la carpeta de otra persona
	//     (POST /api/mover-foto: un rename real en data/)
	//   - el ✓                 -> saca/regresa la foto de la siguiente corrida
	//     (localStorage; se aplica al generar el manifiesto en Entorno)
	import { onMount } from 'svelte';
	import { api, type Personas } from '$lib/api';
	import { arrastrarRecorte } from '$lib/arrastrar-recorte';
	import Info from '$lib/Info.svelte';
	import { datosOk, estado, mensajeDe, migrarFoto, posicionDe, sc, toggleFotoExcluida } from '$lib/estado.svelte';

	let personas = $state<Personas | null>(null);
	let error = $state<string | null>(null);
	let aviso = $state<string | null>(null);
	let moviendo = $state(false);
	let destinoActivo = $state<string | null>(null);

	const d = $derived(datosOk());
	const totalFotos = $derived(personas?.personas.reduce((n, p) => n + p.fotos.length, 0) ?? 0);
	const nExcluidas = $derived(
		personas ? personas.personas.flatMap((p) => p.fotos).filter((f) => estado.fotosExcluidas.includes(f.ruta)).length : 0
	);

	// Rango del threshold sin cada persona: con él se decide si el set es frágil.
	const UMBRAL_FRAGILIDAD = 0.05; // mismo valor que calibrate.py
	const rangoFragilidad = $derived.by(() => {
		const ts = (d?.fragilidad ?? []).map((f) => f.threshold).filter((t): t is number => t !== null);
		return ts.length >= 2 ? Math.max(...ts) - Math.min(...ts) : null;
	});

	async function recargar() {
		try {
			personas = await api.personas();
			error = null;
		} catch (e) {
			error = mensajeDe(e);
		}
	}

	onMount(recargar);

	// Handle aparte de la imagen a propósito: la imagen ya tiene su propio
	// gesto de arrastre (recentrar el recorte, via pointer events). Si el
	// mismo elemento manejara ambos, no habría forma de distinguir "quiero
	// recentrar" de "quiero mover a otra persona" desde el primer pixel de
	// movimiento. Éste usa Drag and Drop nativo del browser, que no choca con
	// los pointer events del recorte porque vive en un elemento separado.
	function alArrastrar(e: DragEvent, ruta: string) {
		e.dataTransfer?.setData('text/plain', ruta);
		if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
	}

	async function alSoltar(e: DragEvent, persona: string) {
		e.preventDefault();
		destinoActivo = null;
		const ruta = e.dataTransfer?.getData('text/plain');
		if (!ruta || moviendo) return;
		moviendo = true;
		aviso = null;
		try {
			const r = await api.moverFoto(ruta, persona);
			if (r.movido) {
				// Las preferencias de este browser (recorte, exclusión) siguen a la
				// foto: estaban guardadas bajo la ruta vieja.
				migrarFoto(ruta, r.a);
				aviso = `Movida: ${r.de} → ${r.a}. Los pares del CSV actual siguen con la etiqueta vieja hasta que regeneres el manifiesto y vuelvas a correr.`;
			} else if (r.motivo) {
				aviso = `Sin cambios: ${r.motivo}.`;
			}
			personas = await api.personas(); // recarga: la fuente de verdad es el disco
			error = null;
		} catch (err) {
			aviso = mensajeDe(err);
		} finally {
			moviendo = false;
		}
	}
</script>

<svelte:head><title>El set · facid</title></svelte:head>

<header class="cabeza">
	<h1>El set</h1>
	{#if personas}
		<p class="tenue">
			<code>{personas.data_dir}</code> · {personas.personas.length} personas · {totalFotos} fotos
			{#if nExcluidas}· <strong>{nExcluidas} fuera de la siguiente corrida</strong>{/if}
		</p>
	{/if}
</header>

{#if error}<section class="tarjeta borde-mal"><p>{error}</p></section>{/if}
{#if aviso}<section class="tarjeta aviso"><p>{aviso}</p></section>{/if}

<section class="tarjeta">
	<div class="titulo-fila">
		<h2>Fotos por persona</h2>
		<Info etiqueta="Qué hace cada gesto" ancho="26rem">
			<p><strong>Arrastrar la foto</strong> la reencuadra (sólo en este browser; doble clic la vuelve a centrar).</p>
			<p><strong>Arrastrar el ✥</strong> mueve el archivo a la carpeta de otra persona: es un cambio real en
				<code>data/</code>.</p>
			<p><strong>El ✓</strong> saca la foto de la siguiente corrida sin borrarla. Se aplica al generar el
				manifiesto en Entorno.</p>
		</Info>
	</div>
	{#if !personas && !error}
		<p class="tenue">Cargando…</p>
	{:else if personas && personas.personas.length === 0}
		<p>
			<code>data/</code> no tiene carpetas de personas todavía. Una subcarpeta por persona, con sus fotos adentro.
		</p>
	{:else if personas}
		<div class="columnas" class:ocupado={moviendo}>
			{#each personas.personas as p (p.persona)}
				<div
					class="columna"
					class:destino={destinoActivo === p.persona}
					role="list"
					aria-label="Fotos de {p.persona}"
					ondragover={(e) => {
						e.preventDefault();
						destinoActivo = p.persona;
					}}
					ondragleave={() => (destinoActivo = destinoActivo === p.persona ? null : destinoActivo)}
					ondrop={(e) => alSoltar(e, p.persona)}
				>
					<h3>{p.persona} <span class="tenue num">{p.fotos.length}</span></h3>
					<div class="fotos">
						{#each p.fotos as f (f.ruta)}
							{@const fuera = estado.fotosExcluidas.includes(f.ruta)}
							<div class="foto" class:fuera role="listitem">
								<img
									src={api.fotoUrl(f.ruta)}
									alt={f.archivo}
									loading="lazy"
									style="object-position: {posicionDe(f.ruta)}"
									use:arrastrarRecorte={{ ruta: f.ruta }}
								/>
								<span
									class="handle-mover"
									draggable="true"
									role="button"
									tabindex="-1"
									title="Arrastra a otra persona para mover el archivo"
									ondragstart={(e) => alArrastrar(e, f.ruta)}>✥</span
								>
								<button
									class="chk"
									class:apagado={fuera}
									onclick={() => toggleFotoExcluida(f.ruta)}
									aria-pressed={!fuera}
									title={fuera ? 'Fuera de la siguiente corrida: clic para regresarla' : 'En la siguiente corrida: clic para sacarla'}
									>✓</button
								>
								<span class="archivo" title={f.archivo}>{f.archivo}</span>
							</div>
						{/each}
					</div>
				</div>
			{/each}
		</div>
	{/if}
</section>

{#if d}
	<section class="tarjeta">
		<h2>Composición del set</h2>
		<p class="num">
			{d.estructura.n_pares} pares sobre {d.estructura.n_fotos} fotos de {d.estructura.n_identidades}
			{d.estructura.n_identidades === 1 ? 'persona' : 'personas'}. La foto más reusada
			{#if d.estructura.foto_mas_reusada}(<code>{d.estructura.foto_mas_reusada}</code>){/if} aparece en {d.estructura.reuso_max}
			pares; en promedio cada foto está en {d.estructura.reuso_medio.toFixed(1)}.
		</p>
		<p>
			Los pares <strong>no son observaciones independientes</strong>: comparten fotos. Si esa foto salió mal, no
			arrastra un par, arrastra todos los suyos. Por eso los intervalos de confianza del panorama son optimistas — el
			real es más ancho. El tamaño de muestra que manda es el número de <strong>personas (N)</strong>, no el de pares
			(M).
		</p>

		{#if d.estructura.identidades.length}
			<div class="tabla-scroll">
				<table>
					<thead><tr><th>persona (deducida de los pares)</th><th>fotos</th><th>pares match</th><th>pares non-match</th></tr></thead>
					<tbody>
						{#each d.estructura.identidades as i}
							<tr>
								<td>{i.persona}</td>
								<td class="num">{i.fotos}</td>
								<td class="num">{i.pares_match}</td>
								<td class="num">{i.pares_nonmatch}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>

	{#if d.estructura.contradicciones.length}
		<section class="tarjeta borde-mal">
			<h2>Contradicciones de etiquetado: {d.estructura.contradicciones.length}</h2>
			<p>
				Pares marcados <code>same_person=false</code> entre fotos que tus propios pares match conectan como la misma
				persona. Es un error de captura: corrígelo.
			</p>
			<div class="tabla-scroll">
				<table>
					<thead><tr><th>img_a</th><th>img_b</th><th>notas</th></tr></thead>
					<tbody>
						{#each d.estructura.contradicciones as c}
							<tr><td><code>{c.img_a}</code></td><td><code>{c.img_b}</code></td><td>{c.notes}</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		</section>
	{/if}

	<section class="tarjeta" class:borde-mal={rangoFragilidad !== null && rangoFragilidad > UMBRAL_FRAGILIDAD}>
		<div class="titulo-fila">
			<h2>Fragilidad — jackknife por persona</h2>
			<Info etiqueta="Qué es el jackknife">
				<p>Quita a una persona completa, recalcula el threshold (el de FMR ≤ 0%) y repite con cada una. Si el
					threshold se mueve mucho, el número no describe tu sistema: describe a esa persona.</p>
			</Info>
		</div>
		{#if d.fragilidad.length}
			<div class="tabla-scroll">
				<table>
					<thead><tr><th>sin</th><th>pares quitados</th><th>match</th><th>non-match</th><th>threshold</th><th>FMR</th><th>FNMR</th></tr></thead>
					<tbody>
						{#each d.fragilidad as f}
							<tr>
								<td>{f.persona}</td>
								<td class="num">{f.pares_quitados}</td>
								<td class="num">{f.n_match}</td>
								<td class="num">{f.n_nonmatch}</td>
								<td class="num">{f.threshold === null ? 'sin dato' : sc(f.threshold)}</td>
								<td class="num">{f.fmr === null ? '—' : `${(f.fmr * 100).toFixed(1)}%`}</td>
								<td class="num">{f.fnmr === null ? '—' : `${(f.fnmr * 100).toFixed(1)}%`}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
		{#if rangoFragilidad === null}
			<p class="tenue">Hacen falta al menos 2 personas con pares restantes para medir fragilidad.</p>
		{:else if rangoFragilidad > UMBRAL_FRAGILIDAD}
			<p>
				Rango del threshold: <span class="num">{sc(rangoFragilidad)}</span>. <strong>El set es frágil</strong> (rango
				&gt; {UMBRAL_FRAGILIDAD}): el resultado lo está decidiendo una persona en particular, no tu sistema.
			</p>
		{:else}
			<p>
				Rango del threshold: <span class="num">{sc(rangoFragilidad)}</span>. Estable: quitar a cualquier persona mueve
				poco el threshold.
			</p>
		{/if}
	</section>
{/if}

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	/* Aviso neutro: el amarillo de "con ayuda" es sólo para el margen de Run. */
	.aviso {
		border-color: rgba(255, 255, 255, 0.55);
	}
	.titulo-fila {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin-bottom: 0.6rem;
	}
	.titulo-fila h2 {
		margin: 0;
	}
	.columnas {
		display: flex;
		gap: 0.8rem;
		overflow-x: auto;
		padding-bottom: 0.4rem;
		align-items: flex-start;
	}
	.columnas.ocupado {
		opacity: 0.6;
		pointer-events: none;
	}
	.columna {
		flex: 0 0 15rem;
		border: 1px dashed transparent;
		border-radius: 12px;
		padding: 0.5rem;
		background: rgba(0, 0, 0, 0.12);
		transition: border-color 0.15s;
	}
	.columna.destino {
		border-color: #fff;
		background: rgba(255, 255, 255, 0.08);
	}
	.columna h3 {
		margin: 0 0 0.5rem;
		overflow-wrap: anywhere;
	}
	.fotos {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 0.45rem;
	}
	.foto {
		position: relative;
		min-width: 0;
	}
	.foto img {
		width: 100%;
		aspect-ratio: 1;
		object-fit: cover;
		border-radius: 9px;
		display: block;
		user-select: none;
		background: rgba(0, 0, 0, 0.25);
	}
	/* Fuera de la corrida: atenuada Y tachada (nunca sólo un cambio de color). */
	.foto.fuera img {
		opacity: 0.35;
		filter: grayscale(70%);
	}
	.foto.fuera .archivo {
		text-decoration: line-through;
	}
	.handle-mover,
	.chk {
		position: absolute;
		top: 0.25rem;
		width: 1.5rem;
		height: 1.5rem;
		padding: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		font-size: 0.85rem;
		line-height: 1;
		border-radius: 7px;
		background: rgba(10, 25, 70, 0.8);
		border: 1px solid rgba(255, 255, 255, 0.5);
		color: #fff;
	}
	.handle-mover {
		left: 0.25rem;
		cursor: move;
	}
	.chk {
		right: 0.25rem;
	}
	.chk.apagado {
		color: var(--ink-3);
		background: rgba(10, 25, 70, 0.5);
		border-style: dashed;
	}
	.archivo {
		display: block;
		font-size: 0.7rem;
		color: var(--ink-3);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		margin-top: 0.2rem;
	}
</style>
