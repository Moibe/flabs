<script lang="ts">
	// Entorno: `facid doctor` visual + correr el pipeline sin abrir la terminal.
	// Las dos cosas llaman a las MISMAS funciones que la CLI; si un número de
	// aquí no cuadra con el de la terminal es un bug de serialización.
	import { onDestroy, onMount } from 'svelte';
	import { api, type CorridaEstado, type Entorno, type ManifiestoResultado } from '$lib/api';
	import Info from '$lib/Info.svelte';
	import { cargar, estado, mensajeDe, pct } from '$lib/estado.svelte';

	// Default 'cpu': esta maquina no tiene GPU NVIDIA, asi que pedir cuda
	// falla o cae a CPU de todos modos. Lo comparten el 'Consultar' y la
	// corrida del manifiesto — es una sola variable.
	let device = $state<'cpu' | 'cuda'>('cpu');

	// --- Doctor -------------------------------------------------------------
	// El equivalente visual de 'facid doctor'. Carga el modelo, así que puede tardar;
	// no se pide solo al abrir la app para no bloquear todo lo demás.
	let entorno = $state<Entorno | null>(null);
	let consultando = $state(false);
	let errorEntorno = $state<string | null>(null);

	async function consultar() {
		consultando = true;
		errorEntorno = null;
		try {
			entorno = await api.entorno(device);
		} catch (e) {
			errorEntorno = mensajeDe(e);
		} finally {
			consultando = false;
		}
	}

	// Las dos únicas escrituras que expone el API. Cuando cambian las fotos en
	// data/ (se agregan, quitan o renombran) hay que regenerar el manifiesto antes
	// de correrlo: si sólo cambió el contenido de un archivo con el mismo nombre,
	// correr alcanza (la caché es por sha256, no por ruta).

	// --- Manifiesto ---------------------------------------------------------
	let modo = $state<'ancla' | 'todos'>('ancla');
	let manifiesto = $state('mi_set.json');
	let generando = $state(false);
	let manifiestoRes = $state<ManifiestoResultado | null>(null);
	let errorManifiesto = $state<string | null>(null);

	async function generar() {
		generando = true;
		errorManifiesto = null;
		try {
			manifiestoRes = await api.crearManifiesto(manifiesto, modo, estado.fotosExcluidas);
			manifiesto = manifiestoRes.manifiesto;
		} catch (e) {
			errorManifiesto = mensajeDe(e);
		} finally {
			generando = false;
		}
	}

	// --- Corrida ------------------------------------------------------------
	let salidaCsv = $state('scores.csv');
	let force = $state(false);
	let corrida = $state<CorridaEstado | null>(null);
	let errorCorrida = $state<string | null>(null);
	let poll: ReturnType<typeof setInterval> | null = null;

	const ETAPAS: Record<string, string> = {
		cargando_modelo: 'cargando el modelo',
		extraccion: 'extrayendo embeddings',
		comparacion: 'comparando pares',
		terminado: 'terminado',
		error: 'error'
	};

	function detenerPoll() {
		if (poll) clearInterval(poll);
		poll = null;
	}

	function vigilar() {
		detenerPoll();
		poll = setInterval(async () => {
			try {
				const e = await api.corridaEstado();
				corrida = e;
				if (!e.en_curso) {
					detenerPoll();
					// Al terminar, el panorama pasa directo al CSV recién escrito.
					if (e.etapa === 'terminado' && e.resultado) await cargar(e.resultado.csv_nombre);
				}
			} catch (err) {
				errorCorrida = mensajeDe(err);
				detenerPoll();
			}
		}, 400);
	}

	async function correr() {
		errorCorrida = null;
		try {
			corrida = await api.correr({
				manifiesto,
				salida: salidaCsv,
				device,
				face_policy: 'strict',
				force
			});
			vigilar();
		} catch (e) {
			errorCorrida = mensajeDe(e);
		}
	}

	onMount(async () => {
		// Si se recargó la página (o se volvió de otra) con una corrida en curso,
		// engancharse a ella en vez de ofrecer lanzar otra que daría 409. Es la
		// única consulta al abrir: no carga el modelo.
		try {
			const e = await api.corridaEstado();
			if (e.en_curso) {
				corrida = e;
				vigilar();
			}
		} catch (err) {
			errorCorrida = mensajeDe(err);
		}
	});

	onDestroy(detenerPoll);

	const enCurso = $derived(corrida?.en_curso ?? false);
	const progreso = $derived(corrida && corrida.total ? corrida.actual / corrida.total : 0);
</script>

<svelte:head><title>Entorno · facid</title></svelte:head>

{#snippet infoDevice()}
	<Info etiqueta="Qué device elegir" ancho="26rem">
		<p><strong>cuda</strong> — en la GPU NVIDIA: mucho más rápido…</p>
		<p><strong>cpu</strong> — en el procesador: funciona en cualquier máquina, pero es lento.</p>
		<p>
			Cambiar de device no invalida lo ya guardado en caché, así que un set puede acabar con embeddings de los dos.
			En una cara nítida da igual (~1e-6); en una borrosa o chica el detector puede recortar distinto y mover el
			score.
		</p>
	</Info>
{/snippet}

<header class="cabeza">
	<h1>Entorno</h1>
	<p class="tenue">
		El <code>facid doctor</code> de la terminal, y el pipeline completo (manifiesto → scores) sin salir del tablero.
	</p>
</header>

<section class="tarjeta" class:borde-mal={entorno?.cayo_a_cpu}>
	<h2>Doctor</h2>
	<div class="controles">
		<label for="dev-doctor" class="et">Device</label>
		<select id="dev-doctor" bind:value={device}>
			<option value="cpu">cpu</option>
			<option value="cuda">cuda</option>
		</select>
		{@render infoDevice()}
		<button onclick={consultar} disabled={consultando}>{consultando ? 'Cargando el modelo…' : 'Consultar'}</button>
	</div>
	<p class="tenue nota">Carga el modelo (~300 MB de ONNX) la primera vez: puede tardar unos segundos.</p>
	{#if errorEntorno}<p class="mal">{errorEntorno}</p>{/if}
	{#if entorno}
		{#if entorno.cayo_a_cpu}
			<p class="alerta">
				Pediste <strong>cuda</strong> y la sesión quedó en <strong>{entorno.provider_activo}</strong>. Los embeddings
				son equivalentes y la calibración sigue siendo válida — sólo cambia la velocidad. Pero si esperabas GPU, el
				setup no quedó bien.
			</p>
		{/if}
		<dl class="ficha">
			<dt>provider activo</dt><dd><code>{entorno.provider_activo}</code></dd>
			<dt>pedido</dt><dd>{entorno.pedido}</dd>
			<dt>providers compilados</dt><dd>{entorno.providers_compilados.join(', ')}</dd>
			<dt>onnxruntime</dt><dd>{entorno.onnxruntime_version ?? '—'} <span class="tenue">({entorno.onnxruntime_paquete})</span></dd>
			<dt>insightface</dt><dd>{entorno.insightface_version ?? '—'}</dd>
			<dt>numpy</dt><dd>{entorno.numpy_version ?? '—'}</dd>
			<dt>facid</dt><dd>{entorno.facid_version}</dd>
			<dt>python</dt><dd>{entorno.python_version}</dd>
			<dt>plataforma</dt><dd>{entorno.platform}</dd>
			<dt>model pack</dt><dd>{entorno.model_pack} <span class="tenue">· det_size {entorno.det_size.join('×')}</span></dd>
			<dt>model dir</dt><dd><code>{entorno.model_dir}</code></dd>
			<dt>reconocimiento</dt><dd><code>{entorno.rec_model_file ?? '—'}</code></dd>
			<dt>detección</dt><dd><code>{entorno.det_model_file ?? '—'}</code></dd>
		</dl>
		{#if Object.keys(entorno.modelos).length}
			<div class="tabla-scroll">
				<table>
					<thead><tr><th>modelo</th><th>sha256</th></tr></thead>
					<tbody>
						{#each Object.entries(entorno.modelos) as [m, h]}
							<tr><td>{m}</td><td class="num hash">{h}</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	{/if}
</section>

<section class="tarjeta">
	<h2>1 · Generar el manifiesto</h2>
	<p>
		Las etiquetas salen de las carpetas de <code>data/</code>: misma carpeta = misma persona, carpeta distinta =
		personas distintas.
		{#if estado.fotosExcluidas.length}
			<strong>{estado.fotosExcluidas.length} {estado.fotosExcluidas.length === 1 ? 'foto queda' : 'fotos quedan'} fuera</strong>
			(las que apagaste en <a href="/set">El set</a>).
		{/if}
	</p>
	<div class="controles">
		<label for="modo" class="et">Modo</label>
		<select id="modo" bind:value={modo}>
			<option value="ancla">ancla</option>
			<option value="todos">todos</option>
		</select>
		<Info etiqueta="Qué hace cada modo" ancho="28rem">
			<p>
				<strong>ancla</strong> — en cada persona, la primera foto es el ancla y se compara contra las demás de esa
				persona; entre personas distintas solo se comparan las anclas entre sí. Salen pocos pares y con poca
				dependencia entre ellos: es el diseño original y el que conviene para reportar un threshold.
			</p>
			<p>
				<strong>todos</strong> — todas las combinaciones posibles. Salen muchos más pares, pero de las mismas fotos:
				no hay información nueva y los intervalos de confianza se ven más estrechos de lo que son. Úsalo para
				explorar, no para reportar un threshold.
			</p>
		</Info>
		<label for="manifiesto" class="et">Manifiesto</label>
		<input id="manifiesto" type="text" bind:value={manifiesto} />
		<Info etiqueta="Qué es un manifiesto" ancho="26rem">
			<p>
				Un manifiesto es la <strong>hoja de respuestas</strong> de la prueba: por cada par dice qué dos fotos se
				comparan y si son o no la misma persona. Esa etiqueta sale de las carpetas de <code>data/</code>, y el modelo
				nunca la ve: sirve después para saber si acertó. Es una foto de cómo estaban las carpetas al generarlo, así
				que si cambian las fotos hay que regenerarlo.
			</p>
		</Info>
		<button onclick={generar} disabled={generando || !manifiesto.trim()}>{generando ? 'Generando…' : 'Generar'}</button>
	</div>
	{#if errorManifiesto}<p class="mal">{errorManifiesto}</p>{/if}
	{#if manifiestoRes}
		<p class="num resumen">
			<code>manifests/{manifiestoRes.manifiesto}</code>: {manifiestoRes.pares} pares ({manifiestoRes.match} match ·
			{manifiestoRes.nonmatch} non-match) de {manifiestoRes.fotos} fotos de {manifiestoRes.personas} personas
			{#if manifiestoRes.excluidas}· {manifiestoRes.excluidas} excluidas{/if}
			{#if manifiestoRes.fmr_minima_medible !== null}· FMR mínima medible {pct(manifiestoRes.fmr_minima_medible)}{/if}
		</p>
		{#if manifiestoRes.avisos.length}
			<ul class="avisos">
				{#each manifiestoRes.avisos as a}
					<li><code>{a.codigo}</code> {a.detalle}</li>
				{/each}
			</ul>
		{/if}
	{/if}
</section>

<section class="tarjeta" class:borde-mal={corrida?.etapa === 'error'}>
	<h2>2 · Correr el pipeline</h2>
	<div class="controles">
		<label for="man-corrida" class="et">Manifiesto</label>
		<input id="man-corrida" type="text" bind:value={manifiesto} disabled={enCurso} />
		<label for="salida" class="et">Salida CSV</label>
		<input id="salida" type="text" bind:value={salidaCsv} disabled={enCurso} />
		<Info etiqueta="Qué es la salida CSV" ancho="26rem">
			<p>
				Es el manifiesto <strong>ya con los números</strong>: una fila por par, con su <code>score</code> y la
				etiqueta <code>same_person</code> que se esperaba, más columnas de auditoría. De aquí sale <em>todo</em> lo
				que ves en Calibración.
			</p>
		</Info>
		<label for="dev-corrida" class="et">Device</label>
		<select id="dev-corrida" bind:value={device} disabled={enCurso}>
			<option value="cpu">cpu</option>
			<option value="cuda">cuda</option>
		</select>
		{@render infoDevice()}
		<label class="check"><input type="checkbox" bind:checked={force} disabled={enCurso} /> reprocesar todo</label>
		<button onclick={correr} disabled={enCurso || !manifiesto.trim() || !salidaCsv.trim()}>
			{enCurso ? 'Corriendo…' : 'Correr'}
		</button>
	</div>
	{#if errorCorrida}<p class="mal">{errorCorrida}</p>{/if}
	{#if corrida && (corrida.en_curso || corrida.etapa)}
		<div class="progreso">
			<div class="barra-progreso"><div class="lleno" style="width: {(progreso * 100).toFixed(1)}%"></div></div>
			<p class="num">
				{ETAPAS[corrida.etapa] ?? corrida.etapa}
				{#if corrida.total}· {corrida.actual}/{corrida.total}{/if}
				{#if corrida.archivo && corrida.en_curso}· <span class="tenue">{corrida.archivo}</span>{/if}
			</p>
		</div>
		{#if corrida.error}<p class="mal">{corrida.error}</p>{/if}
		{#if corrida.resultado}
			{@const r = corrida.resultado}
			<p class="num resumen">
				<code>out/{r.csv_nombre}</code>: {r.pares_ok}/{r.pares} pares con score · {r.descartados} descartados ·
				{r.imagenes_unicas} imágenes ({r.en_cache} de la caché, {r.nuevas} nuevas)
				· providers {Object.entries(r.providers).map(([p, n]) => `${p} ×${n}`).join(', ') || '—'}
			</p>
			{#if Object.keys(r.errores).length}
				<p class="mal num">
					Errores: {Object.entries(r.errores).map(([e, n]) => `${e} ×${n}`).join(', ')}
				</p>
			{/if}
			<p><a href="/">Ver el panorama de {r.csv_nombre} →</a></p>
		{/if}
	{/if}
</section>

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	.controles {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.8rem;
	}
	.controles input[type='text'] {
		width: 11rem;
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
	.nota {
		font-size: 0.82rem;
		margin-top: 0.5rem;
	}
	.mal {
		color: var(--mal);
		margin-top: 0.6rem;
	}
	.alerta {
		margin-top: 0.7rem;
		padding: 0.5rem 0.75rem;
		border: 1px solid var(--mal);
		border-radius: 9px;
		background: rgba(248, 113, 113, 0.12);
		color: var(--ink);
	}
	.ficha {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.3rem 1rem;
		margin: 0.8rem 0;
		font-size: 0.88rem;
	}
	.ficha dt {
		color: var(--ink-3);
	}
	.ficha dd {
		margin: 0;
		color: var(--ink);
		overflow-wrap: anywhere;
	}
	.hash {
		font-size: 0.78rem;
		overflow-wrap: anywhere;
	}
	.resumen {
		margin-top: 0.7rem;
	}
	.avisos {
		margin: 0;
		padding-left: 1.2rem;
		color: var(--ink-2);
		font-size: 0.88rem;
	}
	.progreso {
		margin-top: 0.8rem;
	}
	.barra-progreso {
		height: 8px;
		border-radius: 99px;
		background: rgba(255, 255, 255, 0.12);
		overflow: hidden;
		margin-bottom: 0.4rem;
	}
	.lleno {
		height: 100%;
		background: #fff;
		transition: width 0.3s ease-out;
	}
</style>
