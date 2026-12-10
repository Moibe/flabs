<script lang="ts">
	// Run: búsqueda 1:N de una persona dentro de un corpus externo grande.
	// Dos pasos separados a propósito: INDEXAR sólo extrae y cachea (lo lento,
	// horas en CPU); BUSCAR compara tus fotos de referencia contra lo ya
	// indexado (casi gratis) y nunca extrae del corpus nada que no se haya
	// indexado antes.
	import { onDestroy, onMount, untrack } from 'svelte';
	import {
		api,
		type Busqueda,
		type BusquedaResumen,
		type Cobertura,
		type CorpusResumen,
		type FotoCorpus,
		type IndexarEstado,
		type Personas
	} from '$lib/api';
	import Info from '$lib/Info.svelte';
	import Modal from '$lib/Modal.svelte';
	import SelectorCorpus from '$lib/SelectorCorpus.svelte';
	import { estado, mensajeDe, posicionDe, sc } from '$lib/estado.svelte';

	const fmt = (n: number | null | undefined) => (n === null || n === undefined ? '—' : n.toLocaleString('es-MX'));
	const margenTxt = (m: number | null | undefined) => (m ? `+${Math.round(m * 100)}% margen` : null);
	const esperar = (ms: number) => new Promise((r) => setTimeout(r, ms));

	/** false al salir de la página: corta el while() de seguirIndexado(). */
	let vivo = true;

	// Default 'cpu', como en Entorno. Lo comparten indexar y buscar.
	let device = $state<'cpu' | 'cuda'>('cpu');

	// =====================================================================
	// Corpus activo: cobertura, resumen e historial
	// =====================================================================
	let cobertura = $state<Cobertura | null>(null);
	let resumen = $state<CorpusResumen | null>(null);
	let errorCorpus = $state<string | null>(null);
	let historial = $state<BusquedaResumen[]>([]);

	async function refrescarCobertura(id: number) {
		try {
			cobertura = await api.cobertura(id);
			errorCorpus = null;
		} catch (e) {
			errorCorpus = mensajeDe(e);
		}
	}

	async function refrescarHistorial(id: number | null) {
		try {
			historial = await api.busquedas(id);
		} catch (e) {
			errorCorpus = mensajeDe(e);
		}
	}

	async function alCambiarCorpus(id: number | null) {
		tira = null;
		hover = null;
		cobertura = null;
		resumen = null;
		historial = [];
		if (id === null) return;
		await Promise.all([
			refrescarCobertura(id),
			api.resumenCorpus(id).then(
				(r) => (resumen = r),
				(e) => (errorCorpus = mensajeDe(e))
			),
			refrescarHistorial(id)
		]);
	}

	$effect(() => {
		const id = estado.corpusActivo;
		// untrack: alCambiarCorpus lee y escribe estado propio; sólo el id debe
		// volver a disparar este efecto.
		untrack(() => void alCambiarCorpus(id));
	});

	// --- Tiras -------------------------------------------------------------
	// Poder VER las fotos detrás de cada cifra: el conteo solo no dice si lo
	// que falla son recortes malos, ni cuáles caras hubo que rescatar con
	// margen. Solo una tira abierta a la vez — dos listas de 60 miniaturas
	// juntas empujarian los controles fuera de la pantalla.
	type Tira = 'con_rostro' | 'sin_rostro' | 'con_margen';
	const POR_TIRA = 60;
	let tira = $state<Tira | null>(null);
	let tiraFotos = $state<FotoCorpus[]>([]);
	let tiraTotal = $state(0);
	let tiraCargando = $state(false);

	async function alternarTira(cual: Tira) {
		if (tira === cual) {
			tira = null;
			return;
		}
		const id = estado.corpusActivo;
		if (id === null) return;
		tira = cual;
		tiraFotos = [];
		tiraCargando = true;
		try {
			const r = await api.fotosCorpus(id, {
				estado: cual === 'con_margen' ? 'con_rostro' : cual,
				solo_con_margen: cual === 'con_margen',
				limite: POR_TIRA
			});
			if (tira === cual) {
				tiraFotos = r.fotos;
				tiraTotal = r.total;
			}
		} catch (e) {
			errorCorpus = mensajeDe(e);
		} finally {
			tiraCargando = false;
		}
	}

	// La cifra clickeable se ve como las otras, pero con afordancia: el propio
	// rotulo dice 'ver cuales' en vez de dejarlo al color o al cursor.
	const rotuloVer = (cual: Tira) => (tira === cual ? 'ocultar' : 'ver cuáles');

	// --- Pastel ------------------------------------------------------------
	// Pastel de cobertura, DOS anillos para que quepan las 4 cifras de arriba
	// sin inventar categorias que no suman entre si:
	//   - anillo exterior: con rostro / sin rostro / sin procesar  (= total)
	//   - anillo interior: procesadas / sin procesar               (= total)
	// procesadas = con_rostro + sin_rostro exactamente, asi que el limite
	// entre "procesada" y "sin procesar" cae en el MISMO angulo en los dos
	// anillos — por eso ambos se calculan sobre el mismo total (~102,032) y
	// no cada uno sobre su propia suma, si no, no alinearian.
	const GROSOR_ANILLO = 9;
	const CX = 32;
	const CY = 32;
	const R_EXTERIOR = 26;
	const R_INTERIOR = 15;
	const R_BORDE = R_EXTERIOR + GROSOR_ANILLO / 2; // 30.5

	interface Rebanada {
		clave: string;
		etiqueta: string;
		n: number;
		color: string;
		r: number;
		/** Fracción del total donde empieza / termina (0..1). */
		desde: number;
		hasta: number;
	}

	// sin_procesar es null hasta el primer recorrido completo: entonces el
	// total conocido es sólo lo procesado.
	const totalPastel = $derived(cobertura ? cobertura.procesadas + (cobertura.sin_procesar ?? 0) : 0);

	function anillo(r: number, partes: { clave: string; etiqueta: string; n: number; color: string }[]): Rebanada[] {
		const total = totalPastel;
		let acumulado = 0;
		const salida: Rebanada[] = [];
		for (const p of partes) {
			if (p.n <= 0) continue;
			const desde = acumulado / total;
			acumulado += p.n;
			salida.push({ ...p, r, desde, hasta: acumulado / total });
		}
		return salida;
	}

	const rebanadas = $derived.by((): Rebanada[] => {
		if (!cobertura || !totalPastel) return [];
		const sinProcesar = cobertura.sin_procesar ?? 0;
		const tenue = 'rgba(255, 255, 255, 0.18)';
		return [
			...anillo(R_EXTERIOR, [
				{ clave: 'ext-con', etiqueta: 'con rostro', n: cobertura.con_rostro, color: 'var(--bien)' },
				{ clave: 'ext-sin', etiqueta: 'sin rostro', n: cobertura.sin_rostro, color: 'var(--mal)' },
				{ clave: 'ext-pend', etiqueta: 'sin procesar', n: sinProcesar, color: tenue }
			]),
			...anillo(R_INTERIOR, [
				{ clave: 'int-proc', etiqueta: 'procesadas', n: cobertura.procesadas, color: 'rgba(255, 255, 255, 0.8)' },
				{ clave: 'int-pend', etiqueta: 'sin procesar', n: sinProcesar, color: tenue }
			])
		];
	});

	// stroke-dasharray por segmento en vez de arcos rellenos: para una dona
	// (a diferencia de un pastel solido) es la forma estandar de dibujar un
	// anillo, y de paso el caso "una sola rebanada al 100%" no degenera
	// (dasharray "C 0" ya pinta el circulo completo, sin caso especial).
	function trazo(s: Rebanada) {
		const C = 2 * Math.PI * s.r;
		const largo = (s.hasta - s.desde) * C;
		return { dasharray: `${largo} ${C - largo}`, dashoffset: -s.desde * C };
	}

	let hover = $state<Rebanada | null>(null);

	// Callout de hover estilo fortunecity: punto sobre el anillo -> codo ->
	// tramo horizontal -> texto. Coordenadas en el sistema FINAL (fuera del
	// rotate(-90)): ángulo 0 = las 12, creciendo en sentido horario.
	const callout = $derived.by(() => {
		if (!hover) return null;
		const s = hover;
		const a = 2 * Math.PI * ((s.desde + s.hasta) / 2) - Math.PI / 2;
		const cosA = Math.cos(a);
		const sinA = Math.sin(a);

		// El punto ancla va SOBRE el anillo señalado (a la mitad del trazo),
		// para que se vea a cual de los dos pertenece el dato. Pero el codo
		// sale siempre mas alla de R_BORDE, no del anillo propio: cuando se
		// calculaba contra el anillo interior, el codo quedaba dentro de la
		// dona y el texto se desplegaba encima de ella.
		const p1 = { x: CX + s.r * cosA, y: CY + s.r * sinA };
		const p2 = { x: CX + (R_BORDE + 3) * cosA, y: CY + (R_BORDE + 3) * sinA };

		// El lado lo decide el angulo, como en fortunecity. Forzar todo a la
		// izquierda hacia que la linea cruzara la dona de lado a lado en los
		// segmentos de la mitad derecha — que aqui son la mayoria.
		const anchor = cosA >= 0 ? 'start' : 'end';

		// El codo se aleja del eje vertical en la MISMA direccion en que
		// ya apunta el segmento, asi que p3 siempre queda mas lejos del
		// centro que p2 — y p2 ya esta fuera de la dona. Esa es la
		// garantia de que el texto nunca cae adentro del circulo.
		const p3 = { x: p2.x + (cosA >= 0 ? 7 : -7), y: p2.y };

		return { s, p1, p2, p3, anchor, tx: p3.x + (cosA >= 0 ? 1.5 : -1.5) };
	});

	const pctDe = (n: number, total: number) => (total ? `${((n / total) * 100).toFixed(1)}%` : '—');

	// =====================================================================
	// Paso 1 · Indexar
	// =====================================================================
	let progresoIndexar = $state<IndexarEstado | null>(null);
	let indexando = $state(false);
	let errorIndexar = $state<string | null>(null);
	// No se reinicia a false a proposito: el boton vive detras de
	// {#if indexando}, asi que en cuanto el while() de indexar() vea
	// en_curso=false, el boton desaparece solo — no hace falta destrabarlo.
	// (Sólo se limpia al arrancar un trabajo nuevo, en indexar().)
	let deteniendo = $state(false);

	const ETAPAS_IDX: Record<string, string> = {
		cargando_modelo: 'Cargando el modelo…',
		descubriendo: 'Recorriendo carpetas…',
		indexando: 'Indexando',
		pausado: 'En pausa: hay una búsqueda usando el modelo',
		terminado: 'Terminado',
		detenido: 'Detenido: lo ya indexado se queda en la caché',
		error: 'Error'
	};

	/** Sondea el trabajo del servidor cada 500 ms hasta que deja de estar en curso. */
	async function seguirIndexado() {
		if (indexando) return;
		indexando = true;
		let vueltas = 0;
		try {
			while (vivo) {
				await esperar(500);
				if (!vivo) break;
				const e = await api.indexarEstado();
				progresoIndexar = e;
				vueltas++;
				// La cobertura sale de SQLite y responde al instante aun con la
				// indexación corriendo: se refresca cada ~5 s para ver crecer las cifras.
				if (vueltas % 10 === 0 && estado.corpusActivo !== null && e.corpus_id === estado.corpusActivo) {
					void refrescarCobertura(estado.corpusActivo);
				}
				if (!e.en_curso) break;
			}
		} catch (err) {
			errorIndexar = mensajeDe(err);
		} finally {
			indexando = false;
			if (vivo && estado.corpusActivo !== null) void refrescarCobertura(estado.corpusActivo);
		}
	}

	async function indexar() {
		if (estado.corpusActivo === null) return;
		errorIndexar = null;
		deteniendo = false;
		try {
			// Sin limite siempre: acotar solo sirve para dejar fuera partes del
			// corpus que ya estaban indexadas, y con la cache de fallos y la stat
			// cache reindexar completo cuesta segundos, no horas.
			progresoIndexar = await api.indexarCorpus(estado.corpusActivo, null, null, device);
			await seguirIndexado();
		} catch (e) {
			errorIndexar = mensajeDe(e);
		}
	}

	async function detener() {
		deteniendo = true;
		try {
			progresoIndexar = await api.detenerIndexado();
		} catch (e) {
			errorIndexar = mensajeDe(e);
			deteniendo = false;
		}
	}

	const idxProgreso = $derived(
		progresoIndexar && progresoIndexar.total ? progresoIndexar.actual / progresoIndexar.total : 0
	);

	// =====================================================================
	// Paso 2 · Fotos de referencia (una persona de data/)
	// =====================================================================
	let personas = $state<Personas | null>(null);
	let persona = $state('');
	let subiendo = $state(false);
	let encima = $state(false);
	let avisoSubida = $state<string | null>(null);
	let inputArchivos: HTMLInputElement | undefined = $state();

	const fotosPersona = $derived(personas?.personas.find((p) => p.persona === persona)?.fotos ?? []);

	async function cargarPersonas() {
		try {
			personas = await api.personas();
			if (!persona && personas.personas.length) persona = personas.personas[0].persona;
		} catch (e) {
			avisoSubida = mensajeDe(e);
		}
	}

	async function subir(archivos: File[]) {
		const imagenes = archivos.filter((a) => a.type.startsWith('image/') || /\.(jpe?g|png|bmp|webp)$/i.test(a.name));
		if (!persona.trim()) {
			avisoSubida = 'Elige (o escribe) primero a qué persona pertenecen.';
			return;
		}
		if (!imagenes.length) {
			avisoSubida = 'Nada que subir: sólo se aceptan imágenes.';
			return;
		}
		subiendo = true;
		avisoSubida = null;
		try {
			const r = await api.subirFotos(persona.trim(), imagenes);
			avisoSubida = `${r.guardadas.length} ${r.guardadas.length === 1 ? 'foto guardada' : 'fotos guardadas'} en data/${r.persona}/.`;
			persona = r.persona;
			await cargarPersonas();
		} catch (e) {
			avisoSubida = mensajeDe(e);
		} finally {
			subiendo = false;
		}
	}

	function alSoltar(e: DragEvent) {
		e.preventDefault();
		encima = false;
		void subir(Array.from(e.dataTransfer?.files ?? []));
	}

	// =====================================================================
	// Paso 3 · Buscar
	// =====================================================================
	// Punto de partida: el threshold que ya calibraste en Labs. Editable —
	// aqui no hay pares etiquetados que lo recalculen solo.
	let umbral = $state(0.181);
	let topN = $state(15);
	let buscando = $state(false);
	let resultado = $state<Busqueda | null>(null);
	let errorBusqueda = $state<string | null>(null);

	async function buscar() {
		if (estado.corpusActivo === null || !persona) return;
		buscando = true;
		errorBusqueda = null;
		try {
			resultado = await api.buscar({
				corpus_id: estado.corpusActivo,
				persona,
				umbral,
				top_n: topN,
				device
			});
			await refrescarHistorial(estado.corpusActivo);
		} catch (e) {
			errorBusqueda = mensajeDe(e);
		} finally {
			buscando = false;
		}
	}

	async function verBusqueda(id: number) {
		errorBusqueda = null;
		try {
			const b = await api.busqueda(id);
			resultado = b;
			if (b.umbral !== null) umbral = b.umbral;
		} catch (e) {
			errorBusqueda = mensajeDe(e);
		}
	}

	// Corpus de las fotos del resultado: el de la búsqueda si lo trae.
	const corpusDelResultado = $derived(resultado?.corpus_id ?? estado.corpusActivo);

	// Por PROMEDIO y no por mejor score (el API ya lo entrega así; se reordena
	// por si acaso). El conteo n/n acompaña al borde: nunca sólo color.
	const consolidado = $derived(
		resultado
			? [...resultado.consolidado]
					.sort((a, b) => b.promedio - a.promedio)
					.map((c) => ({
						...c,
						sobre: Object.values(c.por_consulta).filter((s) => s >= umbral).length
					}))
			: []
	);

	// --- Historial: borrar con modal propio -----------------------------
	let aBorrar = $state<BusquedaResumen | null>(null);

	async function borrar() {
		if (!aBorrar) return;
		const id = aBorrar.id;
		try {
			await api.borrarBusqueda(id);
			if (resultado?.id === id) resultado = null;
			aBorrar = null;
			await refrescarHistorial(estado.corpusActivo);
		} catch (e) {
			errorBusqueda = mensajeDe(e);
			aBorrar = null;
		}
	}

	// --- Lightbox --------------------------------------------------------
	let lightbox = $state<{ src: string; titulo: string; detalle: string } | null>(null);

	function abrirCorpusFoto(corpusId: number | null, ruta: string, detalle: string) {
		if (corpusId === null) return;
		lightbox = { src: api.corpusFotoUrl(corpusId, ruta), titulo: ruta, detalle };
	}

	// =====================================================================
	onMount(() => {
		void cargarPersonas();
		// Si ya hay una indexacion corriendo (la arranco otra pestaña, o esta
		// misma antes de recargar), engancharse a ella en vez de mostrar la
		// pagina como si no pasara nada.
		api.indexarEstado().then(
			(e) => {
				if (e.en_curso) {
					progresoIndexar = e;
					void seguirIndexado();
				}
			},
			(err) => (errorIndexar = mensajeDe(err))
		);
	});

	onDestroy(() => {
		vivo = false;
	});
</script>

<svelte:head><title>Run · facid</title></svelte:head>

<header class="cabeza">
	<h1>Run</h1>
	<p class="tenue">Búsqueda 1:N: ¿en qué carpeta del corpus aparece esta persona?</p>
</header>

<section class="tarjeta">
	<SelectorCorpus />

	{#if errorCorpus}<p class="mal">{errorCorpus}</p>{/if}

	{#if cobertura}
		<div class="titulo-fila">
			<h2>Cobertura</h2>
			<Info etiqueta="De dónde salen estas cifras" ancho="26rem">
				<p>De la caché (<code>out/index.sqlite</code>), no del disco: responden al instante aunque haya una
					indexación corriendo.</p>
				<p><strong>Con margen</strong>: caras que sólo aparecieron al reintentar con borde agregado (50% o 100%).
					Un recorte pegado a la cara deja al detector sin contexto.</p>
				<p>El total es el del último recorrido <strong>completo</strong>: el corpus crece, así que no es un conteo
					al segundo.</p>
			</Info>
		</div>

		<div class="cifras">
			<button class="cifra" class:abierta={tira === 'con_rostro'} onclick={() => alternarTira('con_rostro')}>
				<span class="n">{fmt(cobertura.con_rostro)}</span>
				<span class="et">con rostro · <span class="ver">{rotuloVer('con_rostro')}</span></span>
			</button>
			<button class="cifra" class:abierta={tira === 'con_margen'} onclick={() => alternarTira('con_margen')}>
				<span class="n">{fmt(cobertura.con_margen)}</span>
				<span class="et">de ellas, con margen · <span class="ver">{rotuloVer('con_margen')}</span></span>
			</button>
			<button class="cifra" class:abierta={tira === 'sin_rostro'} onclick={() => alternarTira('sin_rostro')}>
				<span class="n">{fmt(cobertura.sin_rostro)}</span>
				<span class="et">sin rostro · <span class="ver">{rotuloVer('sin_rostro')}</span></span>
			</button>
			<div class="cifra">
				<span class="n">{cobertura.sin_procesar === null ? '—' : fmt(cobertura.sin_procesar)}</span>
				<span class="et">sin procesar</span>
			</div>
			<div class="cifra">
				<span class="n">{cobertura.total_corpus === null ? '—' : `~${fmt(cobertura.total_corpus)}`}</span>
				<span class="et">{cobertura.total_corpus === null ? 'total: falta un recorrido completo' : 'total del corpus'}</span>
			</div>

			{#if rebanadas.length}
				<svg
					class="pastel"
					viewBox="0 0 64 64"
					role="img"
					aria-label="Cobertura: {fmt(cobertura.con_rostro)} con rostro, {fmt(cobertura.sin_rostro)} sin rostro, {fmt(
						cobertura.sin_procesar ?? 0
					)} sin procesar, de {fmt(totalPastel)}."
				>
					<g transform="rotate(-90 32 32)">
						{#each rebanadas as s (s.clave)}
							{@const t = trazo(s)}
							<!-- El hover sólo muestra el callout; las mismas cifras ya están en
							     texto a la izquierda, así que no hace falta exponerlo al teclado. -->
							<!-- svelte-ignore a11y_no_static_element_interactions -->
							<circle
								cx={CX}
								cy={CY}
								r={s.r}
								fill="none"
								stroke={s.color}
								stroke-width={hover?.clave === s.clave ? GROSOR_ANILLO + 1 : GROSOR_ANILLO}
								stroke-dasharray={t.dasharray}
								stroke-dashoffset={t.dashoffset}
								onmouseenter={() => (hover = s)}
								onmouseleave={() => (hover = hover?.clave === s.clave ? null : hover)}
							/>
						{/each}
					</g>
					{#if callout}
						<g class="callout-pastel" pointer-events="none">
							<circle cx={callout.p1.x} cy={callout.p1.y} r="1.2" />
							<polyline points="{callout.p1.x},{callout.p1.y} {callout.p2.x},{callout.p2.y} {callout.p3.x},{callout.p3.y}" />
							<text x={callout.tx} y={callout.p3.y - 1} text-anchor={callout.anchor} class="c-et">{callout.s.etiqueta}</text>
							<text x={callout.tx} y={callout.p3.y + 5.6} text-anchor={callout.anchor} class="c-n">
								{fmt(callout.s.n)} · {pctDe(callout.s.n, totalPastel)}
							</text>
						</g>
					{/if}
				</svg>
			{/if}
		</div>

		{#if !rebanadas.length}
			<p class="tenue">Nada indexado todavía en este corpus.</p>
		{/if}

		{#if tira}
			<div class="tira">
				{#if tiraCargando}
					<p class="tenue">Cargando…</p>
				{:else if tiraFotos.length === 0}
					<p class="tenue">Ninguna.</p>
				{:else}
					<div class="miniaturas">
						{#each tiraFotos as f (f.ruta)}
							<button
								class="mini"
								class:sin={f.estado === 'sin_rostro'}
								onclick={() =>
									abrirCorpusFoto(
										estado.corpusActivo,
										f.ruta,
										f.estado === 'sin_rostro'
											? `sin rostro · ${f.error ?? ''}`
											: `det ${sc(f.det_score, 3)}${margenTxt(f.margen_agregado) ? ' · ' + margenTxt(f.margen_agregado) : ''}`
									)}
							>
								<img src={estado.corpusActivo !== null ? api.corpusFotoUrl(estado.corpusActivo, f.ruta) : ''} alt={f.ruta} loading="lazy" />
							</button>
						{/each}
					</div>
					<p class="tenue nota">
						{tiraFotos.length} de {fmt(tiraTotal)}.
						<a href="/corpus?estado={tira === 'sin_rostro' ? 'sin_rostro' : 'con_rostro'}{tira === 'con_margen' ? '&margen=1' : ''}">Ver todas en Corpus →</a>
					</p>
				{/if}
			</div>
		{/if}
	{/if}
</section>

<!-- ===================== Paso 1 ===================== -->
<section class="tarjeta" class:borde-mal={progresoIndexar?.etapa === 'error'}>
	<h2>1 · Indexar el corpus</h2>
	<p>
		<strong>Indexar</strong> va primero porque es lo lento — puede tardar horas — y porque no depende de nada: indexar
		sólo lee el corpus, no le importa a quién buscas. Arráncalo y prepara las fotos del paso 2 mientras corre.
	</p>
	{#if resumen}
		<p class="tenue">
			<code>{resumen.corpus_dir}</code> · {fmt(resumen.n_carpetas)} carpetas
			{#if !resumen.existe}<strong class="mal">· la carpeta no existe</strong>{/if}
		</p>
	{/if}
	<div class="controles">
		<label for="dev-idx" class="et">Device</label>
		<select id="dev-idx" bind:value={device} disabled={indexando}>
			<option value="cpu">cpu</option>
			<option value="cuda">cuda</option>
		</select>
		{#if indexando}
			<button onclick={detener} disabled={deteniendo}>{deteniendo ? 'Deteniendo…' : 'Detener'}</button>
		{:else}
			<button
				onclick={indexar}
				disabled={estado.corpusActivo === null || resumen?.existe === false || progresoIndexar?.en_curso === true}
				>Indexar</button
			>
		{/if}
	</div>
	{#if errorIndexar}<p class="mal">{errorIndexar}</p>{/if}
	{#if progresoIndexar && progresoIndexar.etapa}
		{@const p = progresoIndexar}
		<div class="progreso">
			{#if p.en_curso}
				<div class="barra-progreso" class:pausada={p.etapa === 'pausado'}>
					<div class="lleno" style="width: {(idxProgreso * 100).toFixed(1)}%"></div>
				</div>
			{/if}
			<p class="num">
				{ETAPAS_IDX[p.etapa] ?? p.etapa}
				{#if p.corpus_nombre}· <strong>{p.corpus_nombre}</strong>{/if}
				{#if p.total}· {fmt(p.actual)}/{fmt(p.total)}{/if}
				{#if p.archivo && p.en_curso}· <span class="tenue">{p.archivo}</span>{/if}
			</p>
			{#if p.en_curso && (p.en_cache || p.nuevas)}
				<!-- Sin el desglose, el contador corriendo se ve igual esté saltando
				     caché o extrayendo de verdad. -->
				<p class="tenue num desglose">
					{fmt(p.en_cache)} ya estaban en la caché · {fmt(p.nuevas)} nuevas
					({fmt(p.nuevas_ok)} con rostro, {fmt(p.nuevas_fallidas)} sin rostro)
				</p>
			{/if}
			{#if p.error}<p class="mal">{p.error}</p>{/if}
			{#if !p.en_curso && p.resultado}
				{@const r = p.resultado}
				<p class="num desglose">
					{fmt(r.carpetas_vistas)} carpetas · {fmt(r.fotos_vistas)} fotos vistas · {fmt(r.indexadas_ok)} con rostro ·
					{fmt(r.fallidas)} sin rostro · {fmt(r.en_cache)} de la caché, {fmt(r.nuevas)} nuevas
				</p>
			{/if}
		</div>
	{/if}
</section>

<!-- ===================== Paso 2 ===================== -->
<section class="tarjeta">
	<div class="titulo-fila">
		<h2>2 · Tus fotos de referencia</h2>
		<Info etiqueta="De dónde salen las referencias">
			<p>Son las fotos de una persona de <code>data/</code> (las mismas carpetas que usa la calibración). Cada una
				se compara por separado contra el corpus; con varias, el consolidado es más creíble.</p>
		</Info>
	</div>
	<div class="controles">
		<label for="persona" class="et">Persona</label>
		<input id="persona" type="text" list="personas-data" bind:value={persona} placeholder="carpeta de data/" />
		<datalist id="personas-data">
			{#each personas?.personas ?? [] as p (p.persona)}<option value={p.persona}></option>{/each}
		</datalist>
		<span class="tenue num">{fotosPersona.length} {fotosPersona.length === 1 ? 'foto' : 'fotos'}</span>
	</div>

	<div
		class="dropzone"
		class:encima
		role="region"
		aria-label="Soltar fotos para subirlas"
		ondragover={(e) => {
			e.preventDefault();
			encima = true;
		}}
		ondragleave={() => (encima = false)}
		ondrop={alSoltar}
	>
		{#if fotosPersona.length}
			<div class="miniaturas">
				{#each fotosPersona as f (f.ruta)}
					<img class="ref" src={api.fotoUrl(f.ruta)} alt={f.archivo} title={f.archivo} loading="lazy" style="object-position: {posicionDe(f.ruta)}" />
				{/each}
			</div>
		{/if}
		<p class="tenue">
			{#if subiendo}Subiendo…{:else}Arrastra fotos aquí para agregarlas a <code>data/{persona || '…'}/</code>, o
				<button class="enlace" onclick={() => inputArchivos?.click()}>elígelas</button>.{/if}
		</p>
		<input
			bind:this={inputArchivos}
			type="file"
			accept="image/*"
			multiple
			hidden
			onchange={(e) => {
				void subir(Array.from(e.currentTarget.files ?? []));
				e.currentTarget.value = '';
			}}
		/>
	</div>
	{#if avisoSubida}<p class="aviso-subida">{avisoSubida}</p>{/if}
</section>

<!-- ===================== Paso 3 ===================== -->
<section class="tarjeta">
	<div class="titulo-fila">
		<h2>3 · Buscar</h2>
		<Info etiqueta="Qué hace buscar" ancho="26rem">
			<p>Compara tus fotos de referencia contra lo <strong>ya indexado</strong>: es casi gratis, y nunca extrae del
				corpus nada que no se haya indexado antes. Si la indexación está corriendo, se pausa mientras dura la
				búsqueda y sigue sola al terminar.</p>
			<p>El <strong>umbral</strong> no filtra: sólo marca qué cuenta como coincidencia. Puedes moverlo después sin
				volver a buscar.</p>
		</Info>
	</div>
	<div class="controles">
		<label for="umbral" class="et">Umbral</label>
		<input id="umbral" type="number" step="0.001" min="-1" max="1" bind:value={umbral} />
		<label for="topn" class="et">Top N</label>
		<input id="topn" type="number" min="1" max="200" bind:value={topN} />
		<label for="dev-buscar" class="et">Device</label>
		<select id="dev-buscar" bind:value={device}>
			<option value="cpu">cpu</option>
			<option value="cuda">cuda</option>
		</select>
		<button onclick={buscar} disabled={buscando || estado.corpusActivo === null || !persona || !fotosPersona.length}>
			{buscando ? 'Buscando…' : 'Buscar'}
		</button>
	</div>
	{#if errorBusqueda}<p class="mal">{errorBusqueda}</p>{/if}
</section>

{#if resultado}
	<section class="tarjeta">
		<h2>Consolidado por persona del corpus</h2>
		<p class="tenue">
			Búsqueda #{resultado.id} · <strong>{resultado.persona}</strong> · {resultado.n_consultas_ok} de
			{resultado.consultas.length} referencias con rostro · contra {fmt(resultado.n_indexado)} caras de
			{fmt(resultado.n_carpetas_indexadas)} carpetas{#if resultado.creada_en}&nbsp;· {resultado.creada_en}{/if}
		</p>
		<p>
			Una fila por persona del corpus, juntando tus {resultado.consultas.length} foto(s) de referencia. Ordenado por
			<strong>promedio</strong>, no por el mejor score: alguien que coincide parejo con todas tus fotos es mucho más
			creíble que alguien con un solo acierto alto y el resto en cero.
		</p>
		{#if consolidado.length === 0}
			<p class="tenue">Sin resultados: ninguna referencia tuvo rostro, o no hay nada indexado.</p>
		{:else}
			<div class="consolidado">
				{#each consolidado as c (c.persona)}
					<div class="fila-cons" class:sobre={c.promedio >= umbral}>
						<button class="mini grande" onclick={() => abrirCorpusFoto(corpusDelResultado, c.mejor_ruta, `mejor ${sc(c.mejor)}`)}>
							{#if corpusDelResultado !== null}
								<img src={api.corpusFotoUrl(corpusDelResultado, c.mejor_ruta)} alt={c.persona} loading="lazy" />
							{/if}
						</button>
						<div class="cons-texto">
							<div class="cons-nombre">
								<span class="num tenue">#{c.orden}</span>
								<strong>{c.persona}</strong>
								{#if c.promedio >= umbral}<span class="badge">≥ umbral</span>{/if}
							</div>
							<div class="num">
								promedio <strong>{sc(c.promedio, 3)}</strong> · mejor {sc(c.mejor, 3)} ·
								<span title="referencias con score ≥ umbral">{c.sobre}/{c.n_consultas} sobre el umbral</span>
								· {fmt(c.n_fotos_corpus)} fotos en el corpus
							</div>
						</div>
					</div>
				{/each}
			</div>
		{/if}
	</section>

	<section class="tarjeta">
		<h2>Por referencia</h2>
		{#each resultado.consultas as q (q.consulta)}
			<div class="consulta" class:borde-mal={!!q.error}>
				<div class="q-cabeza">
					{#if q.ruta}
						<img class="ref" src={api.fotoUrl(q.ruta)} alt={q.consulta} style="object-position: {posicionDe(q.ruta)}" />
					{/if}
					<div>
						<strong>{q.consulta}</strong>
						{#if q.error}
							<p class="mal">{q.error}{q.error_message ? ` · ${q.error_message}` : ''}</p>
						{:else}
							<p class="tenue num">
								det {sc(q.det_score, 3)}
								{#if margenTxt(q.margen_agregado)}· <span class="ayuda">{margenTxt(q.margen_agregado)}</span>{/if}
							</p>
						{/if}
					</div>
				</div>
				{#if q.coincidencias.length}
					<div class="coincidencias">
						{#each q.coincidencias as m (m.ruta)}
							<button
								class="coinc"
								class:sobre={m.score >= umbral}
								onclick={() => abrirCorpusFoto(corpusDelResultado, m.ruta, `#${m.orden} · score ${sc(m.score)}`)}
							>
								{#if corpusDelResultado !== null}
									<img src={api.corpusFotoUrl(corpusDelResultado, m.ruta)} alt={m.ruta} loading="lazy" />
								{/if}
								<span class="c-persona">{m.persona}</span>
								<span class="num c-score">{sc(m.score, 3)}{m.score >= umbral ? ' ✓' : ''}</span>
							</button>
						{/each}
					</div>
				{/if}
			</div>
		{/each}
	</section>
{/if}

<section class="tarjeta">
	<h2>Historial de búsquedas</h2>
	{#if historial.length === 0}
		<p class="tenue">Todavía no hay búsquedas guardadas para este corpus.</p>
	{:else}
		<div class="tabla-scroll">
			<table>
				<thead>
					<tr><th>#</th><th>cuándo</th><th>persona</th><th>referencias</th><th>mejor candidato</th><th>umbral</th><th></th></tr>
				</thead>
				<tbody>
					{#each historial as b (b.id)}
						<tr class:actual={resultado?.id === b.id}>
							<td class="num">{b.id}</td>
							<td class="num">{b.creada_en}</td>
							<td>{b.persona}</td>
							<td class="num">{b.n_consultas}</td>
							<td>{b.mejor_persona ?? '—'} <span class="num tenue">{b.mejor_promedio !== null ? sc(b.mejor_promedio, 3) : ''}</span></td>
							<td class="num">{b.umbral !== null ? sc(b.umbral, 3) : '—'}</td>
							<td class="acciones">
								<button class="chico" onclick={() => verBusqueda(b.id)}>ver</button>
								<button class="chico" onclick={() => (aBorrar = b)}>borrar</button>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</section>

<Modal abierto={aBorrar !== null} cerrar={() => (aBorrar = null)} titulo="¿Borrar esta búsqueda?">
	{#if aBorrar}
		<p>
			Se borra del historial la búsqueda #{aBorrar.id} de <strong>{aBorrar.persona}</strong> ({aBorrar.creada_en}).
		</p>
		<p class="tenue">No toca el corpus, lo indexado ni tus fotos de referencia: sólo este registro.</p>
	{/if}
	{#snippet acciones()}
		<button onclick={() => (aBorrar = null)}>Cancelar</button>
		<button class="peligro" onclick={borrar}>Borrar</button>
	{/snippet}
</Modal>

<Modal abierto={lightbox !== null} cerrar={() => (lightbox = null)} titulo={lightbox?.titulo ?? ''} ancho="44rem">
	{#if lightbox}
		<img class="grande-img" src={lightbox.src} alt={lightbox.titulo} />
		<p class="num tenue">{lightbox.detalle}</p>
	{/if}
</Modal>

<style>
	.cabeza {
		margin: 0.4rem 0 0.8rem;
	}
	.titulo-fila {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin: 0.8rem 0 0.6rem;
	}
	.titulo-fila h2 {
		margin: 0;
	}
	.controles {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.8rem;
	}
	.controles input[type='number'] {
		width: 6.5rem;
	}
	.et {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--ink-3);
	}
	.mal {
		color: var(--mal);
	}
	.ayuda {
		color: var(--ayuda);
	}
	.nota {
		font-size: 0.82rem;
		margin-top: 0.4rem;
	}
	.chico {
		font-size: 0.8rem;
		padding: 0.22rem 0.6rem;
	}

	/* --- cifras + pastel --- */
	.cifras {
		display: flex;
		flex-wrap: wrap;
		align-items: stretch;
		gap: 0.6rem 1.4rem;
		margin: 0.2rem 0 0.6rem;
	}
	.cifra {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.1rem;
		padding: 0;
		text-align: left;
		background: none;
		border: none;
		border-radius: 0;
	}
	button.cifra:hover:not(:disabled) {
		background: none;
	}
	.cifra .n {
		font-family: ui-monospace, Consolas, monospace;
		font-variant-numeric: tabular-nums;
		font-size: 1.55rem;
		font-weight: 650;
		color: var(--ink);
	}
	.cifra .et {
		text-transform: uppercase;
	}
	.cifra .ver {
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.cifra.abierta .n {
		text-decoration: underline;
		text-decoration-thickness: 2px;
		text-underline-offset: 4px;
	}

	/* overflow: visible porque el callout de hover se sale del viewBox de
	   64x64 (el texto vive afuera del anillo, no adentro).

	   Los margenes NO son aire decorativo: reservan el lugar donde caen las
	   etiquetas, que salen del SVG por los dos lados segun donde quede el
	   segmento. Sin ellos el texto se encima con la ultima cifra por la
	   izquierda, o se sale de la tarjeta por la derecha.

	   Y el margin-left es fijo, no `auto`: con `auto` el pastel se pegaba al
	   borde derecho de la tarjeta y la distancia a las cifras dependia del
	   ancho de la ventana — justo lo que tiene que quedar acotado para que
	   la etiqueta de la izquierda no aterrice sobre "~102,032". Anclado a
	   las cifras, el espacio que sobra se va todo al lado derecho. */
	.pastel {
		width: 100px;
		height: 100px;
		flex: none;
		margin-left: 6rem;
		margin-right: 7rem;
		align-self: center;
		overflow: visible;
	}
	.pastel circle {
		cursor: default;
		transition: stroke-width 0.1s;
	}
	/* Callout del segmento bajo el mouse. El lado del texto (start/end) NO se
	   decide aquí: lo decide el ángulo del segmento en el script (cosA >= 0),
	   así que cae a la derecha o a la izquierda según dónde esté. */
	.callout-pastel {
		fill: var(--ink);
		stroke: none;
	}
	.callout-pastel polyline {
		fill: none;
		stroke: var(--ink-2);
		stroke-width: 0.5;
	}
	.c-et {
		font-size: 5.6px;
		fill: var(--ink-2);
	}
	.c-n {
		font-size: 5.6px;
		font-family: ui-monospace, Consolas, monospace;
		font-variant-numeric: tabular-nums;
		fill: var(--ink);
	}

	/* --- tiras --- */
	.tira {
		border: 1px solid var(--linea);
		border-radius: 12px;
		padding: 0.6rem;
		margin-bottom: 0.6rem;
		background: rgba(12, 28, 78, 0.92);
	}
	/* Sin esto el link hereda el azul default del browser, casi invisible sobre
	   el fondo azul oscuro. */
	.tira a,
	.enlace {
		color: #fbbf24;
	}
	.miniaturas {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.mini {
		padding: 0;
		width: 4.2rem;
		height: 4.2rem;
		border-radius: 8px;
		overflow: hidden;
		border: 1px solid var(--linea);
		background: rgba(0, 0, 0, 0.25);
	}
	/* Sin rostro: borde punteado además del color. */
	.mini.sin {
		border: 1px dashed var(--mal);
	}
	.mini img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.mini.grande {
		width: 4.8rem;
		height: 4.8rem;
		flex: none;
	}

	/* --- indexar --- */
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
	/* En pausa: la barra se atenúa y el texto dice por qué. */
	.barra-progreso.pausada .lleno {
		background: var(--ink-3);
	}
	.lleno {
		height: 100%;
		background: #fff;
		transition: width 0.3s ease-out;
	}
	.desglose {
		font-size: 0.85rem;
	}

	/* --- referencias --- */
	.dropzone {
		margin-top: 0.7rem;
		padding: 0.8rem;
		border: 1px dashed rgba(255, 255, 255, 0.4);
		border-radius: 12px;
		transition: background 0.15s;
	}
	.dropzone.encima {
		border-color: #fff;
		background: rgba(255, 255, 255, 0.08);
	}
	.dropzone p {
		margin: 0.5rem 0 0;
	}
	.ref {
		width: 4.2rem;
		height: 4.2rem;
		object-fit: cover;
		border-radius: 8px;
		display: block;
		flex: none;
	}
	.enlace {
		background: none;
		border: none;
		padding: 0;
		text-decoration: underline;
		font-size: inherit;
	}
	.aviso-subida {
		margin: 0.5rem 0 0;
		font-size: 0.88rem;
	}

	/* --- resultado --- */
	.consolidado {
		display: flex;
		flex-direction: column;
		gap: 0.45rem;
	}
	.fila-cons {
		display: flex;
		align-items: center;
		gap: 0.8rem;
		padding: 0.45rem 0.6rem;
		border-radius: 12px;
		border: 1px solid var(--linea);
	}
	/* Nunca sólo el borde: va con el badge «≥ umbral» y el conteo n/n. */
	.fila-cons.sobre {
		border: 2px solid #fff;
		background: rgba(255, 255, 255, 0.06);
	}
	.cons-nombre {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin-bottom: 0.15rem;
	}
	.cons-texto {
		font-size: 0.9rem;
		color: var(--ink-2);
	}
	.badge {
		font-size: 0.7rem;
		font-weight: 600;
		padding: 0.1rem 0.45rem;
		border-radius: 999px;
		border: 1px solid currentColor;
		color: var(--ink);
	}
	.consulta {
		border: 1px solid var(--linea);
		border-radius: 12px;
		padding: 0.6rem;
		margin-bottom: 0.6rem;
	}
	.q-cabeza {
		display: flex;
		align-items: center;
		gap: 0.7rem;
		margin-bottom: 0.5rem;
	}
	.q-cabeza p {
		margin: 0.15rem 0 0;
		font-size: 0.85rem;
	}
	.coincidencias {
		display: flex;
		gap: 0.4rem;
		overflow-x: auto;
		padding-bottom: 0.3rem;
	}
	.coinc {
		flex: none;
		width: 5.6rem;
		padding: 0.25rem;
		display: flex;
		flex-direction: column;
		align-items: stretch;
		gap: 0.15rem;
		border-radius: 9px;
		border: 1px solid var(--linea);
		background: rgba(0, 0, 0, 0.15);
	}
	.coinc.sobre {
		border: 2px solid #fff;
	}
	.coinc img {
		width: 100%;
		aspect-ratio: 1;
		object-fit: cover;
		border-radius: 6px;
		display: block;
	}
	.c-persona {
		font-size: 0.7rem;
		color: var(--ink-2);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.c-score {
		font-size: 0.76rem;
		color: var(--ink);
	}
	tr.actual td {
		color: var(--ink);
		background: rgba(255, 255, 255, 0.06);
	}
	.acciones {
		white-space: nowrap;
		display: flex;
		gap: 0.35rem;
	}
	.grande-img {
		display: block;
		max-width: 100%;
		max-height: 70vh;
		margin: 0 auto 0.6rem;
		border-radius: 10px;
	}
</style>
