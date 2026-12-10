// Estado compartido entre páginas: qué CSV se está viendo y en qué threshold.
//
// El threshold vive aquí y no en cada página a propósito: mover el slider en el
// panorama y saltar a "pares" tiene que mostrar los mismos aciertos y errores.
// Si cada página tuviera el suyo, verías dos verdades distintas del mismo set.
//
// localStorage = preferencia de ESTE browser, nunca dato del dominio. Hay dos
// claves y nada más: facid.fotosExcluidas y facid.recortes. Lo demás (csv,
// threshold, datos, corpus activo) se re-elige al recargar, siempre al primero
// de la lista.

import { api, ApiCaida, type CorpusRegistrado, type Resultados, type ResultadosOk } from './api';

export interface Recorte {
	/** object-position horizontal, en % (0 = borde izquierdo visible). */
	x: number;
	/** object-position vertical, en % (0 = borde superior visible). */
	y: number;
}

const CLAVE_EXCLUIDAS = 'facid.fotosExcluidas';
const CLAVE_RECORTES = 'facid.recortes';

// Ojo: esto toca localStorage en el top-level del módulo. Sólo funciona porque
// la app es puro cliente (ssr = false en +layout.ts); el try es por si el
// browser lo tiene bloqueado (modo privado estricto).
function leerExcluidasGuardadas(): string[] {
	try {
		const v = JSON.parse(localStorage.getItem(CLAVE_EXCLUIDAS) ?? '[]');
		return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [];
	} catch {
		return [];
	}
}

function leerRecortesGuardados(): Record<string, Recorte> {
	try {
		const v = JSON.parse(localStorage.getItem(CLAVE_RECORTES) ?? '{}');
		return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
	} catch {
		return {};
	}
}

export const estado = $state({
	csv: 'scores.csv',
	csvs: [] as string[],
	threshold: 0.45,
	/** true = el usuario ya movió el slider; deja de auto-ajustarse al EER. */
	thresholdTocado: false,
	datos: null as Resultados | null,
	cargando: false,
	/** Mensaje de error de datos (el API respondió, pero con un problema). */
	error: null as string | null,
	/** true = uvicorn no está arriba. Es un problema distinto y se resuelve distinto. */
	apiCaida: false,
	versionApi: null as string | null,
	/**
	 * Fotos que el usuario sacó de la siguiente corrida (picker en «El set»), por
	 * ruta relativa a data/. Vive en localStorage y no en el API: es una
	 * preferencia de ESTE browser para probar subconjuntos sin tocar data/ ni
	 * pedirle nada al backend hasta que de verdad se genere un manifiesto.
	 */
	fotosExcluidas: leerExcluidasGuardadas(),
	/** Reencuadre de cada miniatura (object-position), por ruta relativa a data/. */
	recortes: leerRecortesGuardados() as Record<string, Recorte>,
	/**
	 * Corpus elegido en Run y Corpus (lo comparten). No se persiste.
	 * Se re-elige al recargar, siempre al primero de la lista.
	 */
	corpusActivo: null as number | null,
	corpusRegistrados: [] as CorpusRegistrado[]
});

/** Los datos del CSV actual, sólo si el análisis está completo. */
export function datosOk(): ResultadosOk | null {
	return estado.datos?.ok ? estado.datos : null;
}

/** Scores de los pares que sí tienen score, separados por tipo. */
export function scoresDe(d: ResultadosOk): { match: number[]; nonmatch: number[] } {
	const match: number[] = [];
	const nonmatch: number[] = [];
	for (const p of d.pares) {
		if (!p.pair_ok || p.score === null) continue;
		(p.same_person ? match : nonmatch).push(p.score);
	}
	return { match, nonmatch };
}

function guardarExcluidas() {
	try {
		localStorage.setItem(CLAVE_EXCLUIDAS, JSON.stringify(estado.fotosExcluidas));
	} catch {
		// privado o cuota llena: se pierde al recargar, no es critico
	}
}

export function guardarRecortes() {
	try {
		localStorage.setItem(CLAVE_RECORTES, JSON.stringify(estado.recortes));
	} catch {
		// privado o cuota llena: se pierde al recargar, no es critico
	}
}

export function toggleFotoExcluida(ruta: string) {
	estado.fotosExcluidas = estado.fotosExcluidas.includes(ruta)
		? estado.fotosExcluidas.filter((r) => r !== ruta)
		: [...estado.fotosExcluidas, ruta];
	guardarExcluidas();
}

/**
 * Cuando una foto cambia de persona (arrastrarla en "El set" mueve el
 * archivo de verdad), las preferencias de ESTE browser quedaban guardadas
 * bajo la ruta VIEJA. Sin esto, el recorte y la exclusión se "pierden" en
 * cuanto la foto se reclasifica, aunque la foto siga siendo la misma.
 */
export function migrarFoto(rutaVieja: string, rutaNueva: string) {
	if (rutaVieja === rutaNueva) return;
	if (estado.fotosExcluidas.includes(rutaVieja)) {
		estado.fotosExcluidas = estado.fotosExcluidas.map((r) => (r === rutaVieja ? rutaNueva : r));
		guardarExcluidas();
	}
	const recorte = estado.recortes[rutaVieja];
	if (recorte) {
		const { [rutaVieja]: _, ...resto } = estado.recortes;
		estado.recortes = { ...resto, [rutaNueva]: recorte };
		guardarRecortes();
	}
}

/** object-position de una miniatura (centrada si nadie la ha reencuadrado). */
export function posicionDe(ruta: string | null | undefined): string {
	const r = ruta ? estado.recortes[ruta] : undefined;
	return r ? `${r.x}% ${r.y}%` : '50% 50%';
}

export type Veredicto = 'correcto' | 'falsa_aceptacion' | 'falso_rechazo' | 'sin_score';

/** Veredicto de un par en el threshold dado. */
export function veredicto(score: number | null, samePerson: boolean, threshold: number): Veredicto {
	// misma regla que decide.py: score >= t
	if (score === null) return 'sin_score';
	const aceptado = score >= threshold;
	if (aceptado === samePerson) return 'correcto';
	return aceptado ? 'falsa_aceptacion' : 'falso_rechazo';
}

/**
 * Traduce un error de una llamada a texto para la tarjeta, y de paso levanta
 * la bandera de API caída si fue eso (el layout entonces muestra el banner).
 */
export function mensajeDe(e: unknown): string {
	if (e instanceof ApiCaida) {
		estado.apiCaida = true;
		return e.message;
	}
	return e instanceof Error ? e.message : String(e);
}

export async function cargarCsvs() {
	estado.csvs = await api.csvs();
}

export async function cargarCorpusRegistrados() {
	const lista = await api.corpusRegistrados();
	estado.corpusRegistrados = lista;
	if (!lista.some((c) => c.id === estado.corpusActivo)) {
		estado.corpusActivo = lista[0]?.id ?? null;
	}
}

/** Una carga al arrancar (desde el layout) o al cambiar de CSV. */
export async function cargar(csv?: string) {
	const primeraVez = estado.datos === null && !csv;
	if (csv) estado.csv = csv;
	estado.cargando = true;
	estado.error = null;
	try {
		const raiz = await api.version();
		estado.versionApi = raiz.version;
		estado.apiCaida = false;
		await cargarCsvs();
		// Al recargar se re-elige, siempre al primero de la lista (el más reciente).
		if ((primeraVez || !estado.csvs.includes(estado.csv)) && estado.csvs.length) {
			estado.csv = estado.csvs[0];
		}
		const d = await api.resultados(estado.csv);
		estado.datos = d;
		if (!d.ok) {
			// sin_datos es el estado inicial real (nadie ha corrido el pipeline):
			// Panorama lo pinta como tal, con los comandos de la CLI, antes de
			// mirar estado.error. Cualquier otro problema del CSV llega como
			// HTTP 4xx -> catch.
			estado.error = d.error;
			return;
		}
		// Arrancar en el EER da un punto de partida con sentido en vez de un 0.45
		// arbitrario. Se respeta la elección del usuario en cuanto toca el slider.
		if (!estado.thresholdTocado && d.eer?.threshold != null) estado.threshold = d.eer.threshold;
	} catch (e) {
		if (e instanceof ApiCaida) estado.apiCaida = true;
		else estado.error = e instanceof Error ? e.message : String(e);
	} finally {
		estado.cargando = false;
	}
}

/** Formato de porcentaje con una decimal, o '—'. */
export function pct(x: number | null | undefined, dec = 1): string {
	return x === null || x === undefined ? '—' : `${(x * 100).toFixed(dec)}%`;
}

/** Formato de score: 4 decimales. */
export function sc(x: number | null | undefined, dec = 4): string {
	return x === null || x === undefined ? '—' : x.toFixed(dec);
}
