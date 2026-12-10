// Cliente del API de facid. Tipado a mano contra api/main.py — si algo no
// cuadra, svelte-check lo marca en build en vez de romperse en pantalla.
//
// La URL se puede mover con VITE_API_URL. Default 127.0.0.1 (no localhost):
// en Windows 'localhost' resuelve a ::1 primero y uvicorn escucha en IPv4, lo
// que produce un ECONNREFUSED que parece "el API no arranco" cuando si arranco.
const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://127.0.0.1:8007';

// ---------------------------------------------------------------------------
// Errores: dos clases, por diseño.
// ---------------------------------------------------------------------------

/** No hubo respuesta: uvicorn apagado, puerto equivocado, CORS bloqueado o timeout. */
export class ApiCaida extends Error {
	constructor(public causa: unknown) {
		super('El API no responde');
	}
}

/** El API respondió, pero con un error (4xx/5xx). Es un problema de datos, no de arranque. */
export class ApiError extends Error {
	constructor(
		public status: number,
		public detalle: string
	) {
		super(detalle || `HTTP ${status}`);
	}
}

// ---------------------------------------------------------------------------
// Tipos — espejo de lo que devuelve api/main.py (y facid/ detrás).
// ---------------------------------------------------------------------------

export type Intervalo = [number, number];

/** calibrate.describir() */
export interface Distribucion {
	n: number;
	min?: number;
	max?: number;
	media?: number;
	mediana?: number;
	std?: number;
	p25?: number;
	p75?: number;
}

/** calibrate.fmr_fnmr() — también es la respuesta de GET /api/tasas */
export interface Tasas {
	threshold: number;
	fmr: number | null;
	fnmr: number | null;
	falsas_aceptaciones: number;
	falsos_rechazos: number;
	n_nonmatch: number;
	n_match: number;
	fmr_ic: Intervalo;
	fnmr_ic: Intervalo;
}

/** calibrate.eer() */
export interface Eer extends Tasas {
	eer: number;
}

/** calibrate.puntos_de_operacion() */
export interface PuntoOperacion extends Tasas {
	etiqueta: string;
	objetivo: 'eer' | 'fmr' | 'fnmr';
	valor_objetivo: number | null;
	resolucion?: number;
	resolucion_insuficiente: boolean;
	eer?: number;
}

/** calibrate.zona_traslape() */
export interface Traslape {
	hay_traslape: boolean | null;
	zona: Intervalo | null;
	ancho: number | null;
	match_en_zona: number;
	nonmatch_en_zona: number;
	brecha: Intervalo | null;
	threshold_libre_de_error: number | null;
}

export interface Identidad {
	persona: string;
	fotos: number;
	pares_match: number;
	pares_nonmatch: number;
}

export interface Contradiccion {
	img_a: string;
	img_b: string;
	notes: string;
}

/** dependencia.estructura() */
export interface Estructura {
	n_pares: number;
	n_match: number;
	n_nonmatch: number;
	n_fotos: number;
	n_identidades: number;
	identidades: Identidad[];
	reuso_max: number;
	foto_mas_reusada: string | null;
	reuso_medio: number;
	contradicciones: Contradiccion[];
}

/** dependencia.jackknife_por_persona() */
export interface Fragilidad {
	persona: string;
	pares_quitados: number;
	n_match: number;
	n_nonmatch: number;
	threshold: number | null;
	fmr: number | null;
	fnmr: number | null;
}

/** Una fila del CSV, con sus fotos ya resueltas a rutas servibles de data/ (o null). */
export interface Par {
	fila: number;
	img_a: string;
	img_b: string;
	foto_a: string | null;
	foto_b: string | null;
	same_person: boolean;
	score: number | null;
	pair_ok: boolean;
	notes: string;
	det_score_a: number | null;
	det_score_b: number | null;
	error_a: string | null;
	error_b: string | null;
	face_selection_a: string | null;
	face_selection_b: string | null;
	provider_a: string | null;
	provider_b: string | null;
}

export interface ResultadosOk {
	ok: true;
	sin_datos: false;
	csv: string;
	n_filas: number;
	pares: Par[];
	match: Distribucion;
	nonmatch: Distribucion;
	descartados: number;
	traslape: Traslape;
	d_prime: number | null;
	eer: Eer | null;
	puntos: PuntoOperacion[];
	/** El barrido 0.00 -> 1.00 completo. Tipado, todavía sin pintar. */
	barrido?: Tasas[];
	estructura: Estructura;
	fragilidad: Fragilidad[];
	providers: Record<string, number> | null;
	fmr_minima_medible: number | null;
}

/** El CSV todavía no existe: el estado inicial real, no un error. */
export interface ResultadosSinDatos {
	ok: false;
	sin_datos: true;
	csv: string;
	error: string;
}

export type Resultados = ResultadosOk | ResultadosSinDatos;

export interface FotoData {
	ruta: string;
	archivo: string;
}

export interface PersonaData {
	persona: string;
	fotos: FotoData[];
}

export interface Personas {
	data_dir: string;
	personas: PersonaData[];
}

/** GET /api/entorno — la huella de runtime.EnvFingerprint + lo que agrega el API. */
export interface Entorno {
	facid_version: string;
	python_version: string;
	platform: string;
	numpy_version: string | null;
	insightface_version: string | null;
	onnxruntime_version: string | null;
	onnxruntime_paquete: string;
	providers_compilados: string[];
	providers_pedidos: string[];
	providers_activos: Record<string, string[]>;
	provider_activo: string;
	device: string;
	model_pack: string;
	model_dir: string;
	modelos: Record<string, string>;
	det_size: [number, number];
	pedido: string;
	cayo_a_cpu: boolean;
	rec_model_file: string | null;
	det_model_file: string | null;
}

export interface StoreResumen {
	db: string;
	embeddings_dir: string;
	embeddings: number;
	fallos: number;
	stat_cache: number;
	fallos_por_error: Record<string, number>;
	por_provider: Record<string, number>;
	por_margen: Record<string, number>;
	por_modelo: { model_pack: string; rec_model_sha256: string; det_size: string; n: number }[];
}

export interface Aviso {
	codigo: string;
	detalle: string;
}

/** POST /api/manifiesto — harness.init_manifest() + el nombre del archivo. */
export interface ManifiestoResultado {
	salida: string;
	manifiesto: string;
	modo: 'ancla' | 'todos';
	personas: number;
	fotos: number;
	excluidas: number;
	pares: number;
	match: number;
	nonmatch: number;
	fmr_minima_medible: number | null;
	avisos: Aviso[];
}

/** harness.run_manifest() + csv_nombre */
export interface ResumenCorrida {
	csv: string;
	csv_nombre: string;
	pares: number;
	pares_ok: number;
	descartados: number;
	imagenes_unicas: number;
	en_cache: number;
	nuevas: number;
	errores: Record<string, number>;
	providers: Record<string, number>;
}

export interface CorridaEstado {
	en_curso: boolean;
	etapa: string;
	actual: number;
	total: number;
	archivo: string;
	resultado: ResumenCorrida | null;
	error: string | null;
}

export interface MoverResultado {
	movido: boolean;
	motivo?: string;
	de: string;
	a: string;
}

export interface SubirResultado {
	persona: string;
	guardadas: string[];
}

export interface CorpusRegistrado {
	id: number;
	nombre: string;
	ruta: string;
	creado_en: string;
	existe: boolean;
}

export interface CorpusResumen {
	existe: boolean;
	corpus_dir: string;
	n_carpetas: number;
}

/** busqueda.indexar_corpus() */
export interface ResultadoIndexado {
	corpus_dir: string;
	existe: boolean;
	carpetas_vistas: number;
	fotos_vistas: number;
	procesadas: number;
	indexadas_ok: number;
	fallidas: number;
	en_cache: number;
	nuevas: number;
	nuevas_ok: number;
	nuevas_fallidas: number;
	detenido: boolean;
	limite_carpetas: number | null;
	limite_por_carpeta: number | null;
}

export interface IndexarEstado {
	en_curso: boolean;
	etapa: string;
	corpus_id: number | null;
	corpus_nombre: string | null;
	actual: number;
	total: number;
	archivo: string;
	en_cache: number;
	nuevas: number;
	nuevas_ok: number;
	nuevas_fallidas: number;
	resultado: ResultadoIndexado | null;
	error: string | null;
}

/** Una fila de la tabla `corridas`. */
export interface Corrida {
	id: number;
	tipo: string;
	corpus_dir: string | null;
	limite_carpetas: number | null;
	limite_por_carpeta: number | null;
	carpetas_vistas: number | null;
	fotos_vistas: number | null;
	indexadas_ok: number | null;
	fallidas: number | null;
	en_cache: number | null;
	nuevas: number | null;
	detenido: number | null;
	error: string | null;
	iniciada_en: string;
	terminada_en: string | null;
	corpus_id: number | null;
}

/** historial.cobertura() + corpus_id */
export interface Cobertura {
	corpus_id: number;
	corpus_dir: string;
	con_rostro: number;
	sin_rostro: number;
	procesadas: number;
	con_margen: number;
	por_margen: Record<string, number>;
	fallos_por_error: Record<string, number>;
	total_corpus: number | null;
	sin_procesar: number | null;
	ultima_corrida: Corrida | null;
}

export type EstadoFoto = 'todas' | 'con_rostro' | 'sin_rostro';

export interface FotoCorpus {
	ruta: string;
	persona: string;
	archivo: string;
	estado: 'con_rostro' | 'sin_rostro';
	det_score: number | null;
	margen_agregado: number | null;
	error: string | null;
}

export interface FotosCorpus {
	/** Total del FILTRO, no de la página. */
	total: number;
	offset: number;
	limite: number;
	fotos: FotoCorpus[];
}

export interface PersonaCorpus {
	persona: string;
	con_rostro: number;
	sin_rostro: number;
	con_margen: number;
}

export interface Coincidencia {
	persona: string;
	archivo: string;
	/** Relativa a la raíz del corpus: persona/archivo. */
	ruta: string;
	score: number;
	orden: number;
}

export interface Consulta {
	consulta: string;
	/** Relativa a data/ en una búsqueda recién hecha; null al releer del historial. */
	ruta: string | null;
	error: string | null;
	error_message: string | null;
	det_score: number | null;
	margen_agregado: number | null;
	coincidencias: Coincidencia[];
}

export interface Consolidado {
	persona: string;
	mejor: number;
	promedio: number;
	n_consultas: number;
	n_fotos_corpus: number;
	mejor_ruta: string;
	por_consulta: Record<string, number>;
	orden: number;
}

/**
 * Una búsqueda: la MISMA forma sale de POST /api/corpus/buscar (recién hecha)
 * y de GET /api/busquedas/{id} (releída del historial), para pintar las dos
 * con el mismo código.
 */
export interface Busqueda {
	id: number;
	persona: string;
	corpus_dir: string;
	corpus_id: number | null;
	umbral: number | null;
	creada_en: string | null;
	n_indexado: number | null;
	n_carpetas_indexadas: number | null;
	top_n: number | null;
	n_consultas_ok: number;
	consultas: Consulta[];
	consolidado: Consolidado[];
}

export interface BusquedaResumen {
	id: number;
	persona: string;
	corpus_dir: string;
	corpus_id: number | null;
	umbral: number | null;
	n_indexado: number | null;
	n_carpetas_indexadas: number | null;
	creada_en: string;
	n_consultas: number;
	mejor_persona: string | null;
	mejor_promedio: number | null;
}

// ---------------------------------------------------------------------------
// Transportes. Cada uno repite el parseo del error a propósito: son tres
// caminos con timeouts y cuerpos distintos, y un helper compartido escondería
// justo esa diferencia.
// ---------------------------------------------------------------------------

async function pedir<T>(ruta: string, params?: Record<string, string | number | boolean | null | undefined>): Promise<T> {
	const url = new URL(BASE + ruta);
	for (const [k, v] of Object.entries(params ?? {})) {
		if (v !== null && v !== undefined) url.searchParams.set(k, String(v));
	}
	let r: Response;
	try {
		r = await fetch(url, { signal: AbortSignal.timeout(120_000) });
	} catch (causa) {
		// Distinguir "no hay API" de "el API dijo que no" importa: el primero se
		// arregla arrancando uvicorn, el segundo es un problema de datos.
		throw new ApiCaida(causa);
	}
	if (!r.ok) {
		let detalle = '';
		try {
			const j = await r.json();
			detalle = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
		} catch {
			detalle = `HTTP ${r.status}`;
		}
		throw new ApiError(r.status, detalle);
	}
	return (await r.json()) as T;
}

async function enviar<T>(ruta: string, cuerpo: unknown): Promise<T> {
	let r: Response;
	try {
		r = await fetch(BASE + ruta, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(cuerpo ?? {}),
			signal: AbortSignal.timeout(30 * 60_000) // una corrida puede tardar
		});
	} catch (causa) {
		throw new ApiCaida(causa);
	}
	if (!r.ok) {
		let detalle = '';
		try {
			const j = await r.json();
			detalle = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
		} catch {
			detalle = `HTTP ${r.status}`;
		}
		throw new ApiError(r.status, detalle);
	}
	return (await r.json()) as T;
}

async function enviarArchivos<T>(ruta: string, form: FormData): Promise<T> {
	let r: Response;
	try {
		// Sin Content-Type: lo pone el browser, con el boundary del multipart.
		r = await fetch(BASE + ruta, { method: 'POST', body: form, signal: AbortSignal.timeout(120_000) });
	} catch (causa) {
		throw new ApiCaida(causa);
	}
	if (!r.ok) {
		let detalle = '';
		try {
			const j = await r.json();
			detalle = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
		} catch {
			detalle = `HTTP ${r.status}`;
		}
		throw new ApiError(r.status, detalle);
	}
	return (await r.json()) as T;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export const api = {
	/** Sólo para que el banner de "API caída" imprima a dónde se intentó llegar. */
	base: BASE,

	version: () => pedir<{ name: string; version: string }>('/'),
	health: () => pedir<{ status: string; version: string }>('/health'),

	// --- Calibración -------------------------------------------------------
	personas: () => pedir<Personas>('/api/personas'),
	fotoUrl: (ruta: string) => `${BASE}/api/foto?ruta=${encodeURIComponent(ruta)}`,
	csvs: async () => (await pedir<{ csvs: string[] }>('/api/csvs')).csvs,
	resultados: (csv: string) => pedir<Resultados>('/api/resultados', { csv }),
	tasas: (csv: string, threshold: number) => pedir<Tasas>('/api/tasas', { csv, threshold }),
	entorno: (device: string) => pedir<Entorno>('/api/entorno', { device }),
	store: () => pedir<StoreResumen>('/api/store'),

	crearManifiesto: (salida: string, modo: 'ancla' | 'todos', excluir: string[]) =>
		enviar<ManifiestoResultado>('/api/manifiesto', { salida, modo, excluir }),
	correr: (p: { manifiesto: string; salida: string; device: string; face_policy: string; force: boolean }) =>
		enviar<CorridaEstado>('/api/corrida', p),
	corridaEstado: () => pedir<CorridaEstado>('/api/corrida/estado'),
	moverFoto: (ruta: string, persona: string) => enviar<MoverResultado>('/api/mover-foto', { ruta, persona }),
	subirFotos: (persona: string, archivos: File[]) => {
		const form = new FormData();
		form.append('persona', persona);
		for (const a of archivos) form.append('archivos', a, a.name);
		return enviarArchivos<SubirResultado>('/api/subir-fotos', form);
	},

	// --- Run / Corpus ------------------------------------------------------
	corpusRegistrados: async () => (await pedir<{ corpus: CorpusRegistrado[] }>('/api/corpus/registrados')).corpus,
	registrarCorpus: (nombre: string, ruta: string) =>
		enviar<CorpusRegistrado>('/api/corpus/registrar', { nombre, ruta }),
	renombrarCorpus: (id: number, nombre: string) =>
		enviar<CorpusRegistrado>(`/api/corpus/${id}/renombrar`, { nombre }),
	olvidarCorpus: (id: number) => enviar<{ olvidado: boolean; id: number }>(`/api/corpus/${id}/olvidar`, {}),
	resumenCorpus: (corpusId: number) => pedir<CorpusResumen>('/api/corpus/resumen', { corpus_id: corpusId }),
	corpusFotoUrl: (corpusId: number, ruta: string) =>
		`${BASE}/api/corpus/foto?corpus_id=${corpusId}&ruta=${encodeURIComponent(ruta)}`,
	indexarCorpus: (
		corpusId: number,
		limiteCarpetas: number | null,
		limitePorCarpeta: number | null,
		device: string
	) =>
		enviar<IndexarEstado>('/api/corpus/indexar', {
			corpus_id: corpusId,
			limite_carpetas: limiteCarpetas,
			limite_por_carpeta: limitePorCarpeta,
			device
		}),
	indexarEstado: () => pedir<IndexarEstado>('/api/corpus/indexar/estado'),
	detenerIndexado: () => enviar<IndexarEstado>('/api/corpus/indexar/detener', {}),
	buscar: (p: { corpus_id: number; persona: string; umbral: number; top_n: number; device: string }) =>
		enviar<Busqueda>('/api/corpus/buscar', p),
	cobertura: (corpusId: number) => pedir<Cobertura>('/api/corpus/cobertura', { corpus_id: corpusId }),
	fotosCorpus: (
		corpusId: number,
		f: { estado?: EstadoFoto; persona?: string | null; solo_con_margen?: boolean; offset?: number; limite?: number }
	) =>
		pedir<FotosCorpus>('/api/corpus/fotos', {
			corpus_id: corpusId,
			estado: f.estado ?? 'todas',
			persona: f.persona || null,
			solo_con_margen: f.solo_con_margen ?? false,
			offset: f.offset ?? 0,
			limite: f.limite ?? 100
		}),
	personasCorpus: async (corpusId: number) =>
		(await pedir<{ corpus_id: number; personas: PersonaCorpus[] }>('/api/corpus/personas', { corpus_id: corpusId }))
			.personas,
	busquedas: async (corpusId: number | null, limite = 20) =>
		(await pedir<{ busquedas: BusquedaResumen[] }>('/api/busquedas', { limite, corpus_id: corpusId })).busquedas,
	busqueda: (id: number) => pedir<Busqueda>(`/api/busquedas/${id}`),
	borrarBusqueda: (id: number) => enviar<{ borrada: boolean; id: number }>(`/api/busquedas/${id}/borrar`, {})
};
