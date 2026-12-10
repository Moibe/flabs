#!/usr/bin/env node
// `npm run dev` levanta LAS DOS COSAS: primero el API (uvicorn sobre
// api.main:app, en la raíz del repo), espera a que /health responda, y sólo
// entonces arranca Vite. Ctrl+C mata las dos. Un solo comando, logs con
// prefijo, hora y color:
//   [api] cian · [web] magenta · [dev] amarillo
//
// Árbol de decisión antes de lanzar uvicorn (ver probeRunningApi):
//   - lo tiene otro servicio (no es facid)  -> NO matarlo: avisar y salir con 1
//   - ya está arriba y es facid             -> skip spawn, directo a Vite
//   - es facid pero de versión vieja        -> matar lo que está en el puerto y relanzar
//   - no hay .venv                          -> instrucción exacta y salir con 1
//   - el puerto está libre                  -> lanzar uvicorn y esperar /health
//
// Todo se mueve por variables de entorno (defaults entre paréntesis):
//   API_DIR (..)  API_HOST (127.0.0.1)  API_PORT (8007)  API_HEALTH_PATH (/health)
//   API_ENTRYPOINT (api.main:app)  API_READY_TIMEOUT_MS (60000)  MIN_API_VERSION (0.1.0)
//
// `npm run dev:web-only` arranca sólo Vite, para cuando el API ya corre aparte.

import { execSync, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const WEB_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const API_DIR = path.resolve(WEB_DIR, process.env.API_DIR ?? '..');
const API_HOST = process.env.API_HOST ?? '127.0.0.1';
const API_PORT = Number(process.env.API_PORT ?? 8007); // el 8000 suele estar tomado
const API_HEALTH_PATH = process.env.API_HEALTH_PATH ?? '/health';
const API_ENTRYPOINT = process.env.API_ENTRYPOINT ?? 'api.main:app';
const API_READY_TIMEOUT_MS = Number(process.env.API_READY_TIMEOUT_MS ?? 60_000);
const MIN_API_VERSION = process.env.MIN_API_VERSION ?? '0.1.0';
/** El `title` de la FastAPI, que GET / devuelve como `name`. */
const API_NAME = 'facid api';

const BASE = `http://${API_HOST}:${API_PORT}`;
const ES_WINDOWS = process.platform === 'win32';

// ---------------------------------------------------------------------------
// Logs
// ---------------------------------------------------------------------------
const COLOR = { api: '\x1b[36m', web: '\x1b[35m', dev: '\x1b[33m' };
const RESET = '\x1b[0m';

function hora() {
	return new Date().toTimeString().slice(0, 8);
}

function log(quien, ...msg) {
	console.log(`${COLOR[quien]}[${quien}]${RESET} \x1b[2m${hora()}${RESET} ${msg.join(' ')}`);
}
const logApi = (...msg) => log('api', ...msg);
const logWeb = (...msg) => log('web', ...msg);
const logDev = (...msg) => log('dev', ...msg);

/** Reenvía la salida de un hijo línea por línea, con prefijo. */
function prefijar(logger, stream) {
	let resto = '';
	stream.setEncoding('utf8');
	stream.on('data', (trozo) => {
		const lineas = (resto + trozo).split(/\r?\n/);
		resto = lineas.pop() ?? '';
		for (const l of lineas) if (l.trim()) logger(l);
	});
	stream.on('end', () => {
		if (resto.trim()) logger(resto);
	});
}

const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------------------
// Sondeo del puerto
// ---------------------------------------------------------------------------
async function getJson(ruta) {
	const r = await fetch(BASE + ruta, { signal: AbortSignal.timeout(800) });
	if (!r.ok) throw new Error(`HTTP ${r.status}`);
	return r.json();
}

/** ¿Hay ALGO escuchando en el puerto, sea o no HTTP? */
function puertoOcupado() {
	return new Promise((resolve) => {
		const s = net.connect({ host: API_HOST, port: API_PORT });
		s.setTimeout(800);
		s.once('connect', () => {
			s.destroy();
			resolve(true);
		});
		s.once('timeout', () => {
			s.destroy();
			resolve(true); // aceptó el SYN pero no contesta: algo hay
		});
		s.once('error', () => resolve(false));
	});
}

/**
 * Sondea el puerto y decide si lo que contesta es NUESTRO API.
 *
 * Que /health responda 200 no alcanza: en esta máquina hay varios proyectos con
 * su propia FastAPI, y el puerto 8000 ya lo tenía otro. Sin verificar identidad,
 * el front se engancha a un API ajeno y muestra 404 o —peor— datos de otro
 * proyecto, sin que nada avise. Por eso se exige el `name` que sirve GET /.
 *
 * @returns {Promise<{estado: 'libre'} | {estado: 'nuestro', version: string} | {estado: 'ajeno', name: unknown, detalle: string}>}
 */
async function probeRunningApi() {
	// 1) ¿vivo?
	try {
		await getJson(API_HEALTH_PATH);
	} catch {
		// /health no contestó: o el puerto está libre, o lo tiene algo que no
		// habla nuestro HTTP (y eso tampoco se mata).
		return (await puertoOcupado())
			? { estado: 'ajeno', name: null, detalle: `${API_HEALTH_PATH} no responde` }
			: { estado: 'libre' };
	}
	// 2) ¿quién eres?
	try {
		const raiz = await getJson('/');
		if (raiz?.name === API_NAME) return { estado: 'nuestro', version: String(raiz.version ?? '0.0.0') };
		return { estado: 'ajeno', name: raiz?.name, detalle: `GET / respondió name=${JSON.stringify(raiz?.name ?? null)}` };
	} catch (e) {
		return { estado: 'ajeno', name: null, detalle: `GET / falló: ${e instanceof Error ? e.message : e}` };
	}
}

function versionMenor(a, b) {
	const pa = a.split('.').map((x) => parseInt(x, 10) || 0);
	const pb = b.split('.').map((x) => parseInt(x, 10) || 0);
	for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
		const d = (pa[i] ?? 0) - (pb[i] ?? 0);
		if (d !== 0) return d < 0;
	}
	return false;
}

/** Mata lo que escucha en `port`. Sólo se usa cuando ya se verificó que es facid. */
function killProcessOnPort(port) {
	try {
		if (ES_WINDOWS) {
			const salida = execSync('netstat -ano -p TCP', { encoding: 'utf8' });
			const pids = new Set();
			for (const linea of salida.split(/\r?\n/)) {
				const cols = linea.trim().split(/\s+/);
				// Proto  Local  Remota  Estado  PID
				if (cols.length >= 5 && cols[1].endsWith(`:${port}`) && cols[3] === 'LISTENING') pids.add(cols[4]);
			}
			for (const pid of pids) {
				logDev(`taskkill PID ${pid} (puerto ${port})`);
				execSync(`taskkill /PID ${pid} /F /T`, { stdio: 'ignore' });
			}
		} else {
			// -sTCP:LISTEN: sólo quien escucha, no los clientes conectados al puerto.
			const pids = execSync(`lsof -ti:${port} -sTCP:LISTEN || true`, { encoding: 'utf8' }).trim();
			for (const pid of pids.split(/\s+/).filter(Boolean)) {
				logDev(`kill -9 ${pid} (puerto ${port})`);
				execSync(`kill -9 ${pid}`, { stdio: 'ignore' });
			}
		}
	} catch (e) {
		logDev(`no pude liberar el puerto ${port}: ${e instanceof Error ? e.message : e}`);
	}
}

// ---------------------------------------------------------------------------
// Procesos hijos
// ---------------------------------------------------------------------------
/** @type {import('node:child_process').ChildProcess | null} */
let api = null;
/** @type {import('node:child_process').ChildProcess | null} */
let web = null;
let saliendo = false;

function matar(hijo) {
	if (!hijo || hijo.exitCode !== null || hijo.pid === undefined) return;
	try {
		// En Windows, con shell:true el pid es el del cmd.exe: /T se lleva el árbol.
		if (ES_WINDOWS) execSync(`taskkill /PID ${hijo.pid} /F /T`, { stdio: 'ignore' });
		else hijo.kill('SIGTERM');
	} catch {
		// ya había muerto
	}
}

function salir(codigo) {
	if (saliendo) return;
	saliendo = true;
	matar(web);
	matar(api);
	process.exit(codigo);
}

process.on('SIGINT', () => {
	logDev('Ctrl+C: apagando API y web');
	salir(0);
});
process.on('SIGTERM', () => salir(0));

function pythonDelVenv() {
	const p = ES_WINDOWS ? path.join(API_DIR, '.venv', 'Scripts', 'python.exe') : path.join(API_DIR, '.venv', 'bin', 'python');
	return existsSync(p) ? p : null;
}

function startApi(python) {
	logDev(`lanzando uvicorn ${API_ENTRYPOINT} en ${BASE} (cwd ${API_DIR})`);
	api = spawn(python, ['-m', 'uvicorn', API_ENTRYPOINT, '--host', API_HOST, '--port', String(API_PORT)], {
		cwd: API_DIR,
		env: { ...process.env, PYTHONUNBUFFERED: '1' },
		stdio: ['ignore', 'pipe', 'pipe']
	});
	// stdout Y stderr van a [api] (uvicorn loguea a stderr).
	prefijar(logApi, api.stdout);
	prefijar(logApi, api.stderr);
	api.on('exit', (code) => {
		if (saliendo) return;
		logDev(`el API terminó (código ${code}); apago todo`);
		salir(code ?? 1);
	});
}

async function waitForHealth(timeoutMs) {
	const inicio = Date.now();
	while (Date.now() - inicio < timeoutMs) {
		if (api && api.exitCode !== null) return false;
		try {
			await getJson(API_HEALTH_PATH);
			logDev(`API lista en ${((Date.now() - inicio) / 1000).toFixed(1)} s`);
			return true;
		} catch {
			await esperar(500);
		}
	}
	return false;
}

function startWeb() {
	logDev('arrancando Vite (tablero en http://localhost:5200)');
	// Windows requiere shell:true para resolver .cmd/.bat (npm, vite); en POSIX no hace daño.
	web = spawn('npm run dev:web-only', {
		cwd: WEB_DIR,
		shell: true,
		// Si se movió el API de puerto, el front tiene que saberlo.
		env: { ...process.env, VITE_API_URL: process.env.VITE_API_URL ?? BASE },
		stdio: ['inherit', 'pipe', 'pipe']
	});
	prefijar(logWeb, web.stdout);
	prefijar(logWeb, web.stderr);
	web.on('exit', (code) => {
		if (saliendo) return;
		logDev(`Vite terminó (código ${code})`);
		salir(code ?? 0);
	});
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------
const sondeo = await probeRunningApi();

if (sondeo.estado === 'ajeno') {
	// Alguien más tiene el puerto. NO se mata: no es nuestro proceso, y matar a
	// ciegas el servicio de otro proyecto es peor que no arrancar.
	logDev(`el puerto ${API_PORT} lo tiene otro servicio, no ${API_NAME} (${sondeo.detalle}).`);
	logDev('No lo mato. Usa otro puerto:');
	logDev('    API_PORT=8008 npm run dev');
	logDev('    VITE_API_URL=http://127.0.0.1:8008   (para el front; npm run dev ya lo deriva de API_PORT)');
	process.exit(1);
}

if (sondeo.estado === 'nuestro' && !versionMenor(sondeo.version, MIN_API_VERSION)) {
	logDev('✓ API de facid ya estaba arriba — skip spawn');
	logDev(`  v${sondeo.version} en ${BASE}`);
	startWeb();
} else {
	if (sondeo.estado === 'nuestro') {
		logDev(`${API_NAME} v${sondeo.version} es más vieja que MIN_API_VERSION=${MIN_API_VERSION}: la reinicio.`);
		// Sólo se llega aquí con identidad confirmada: el proceso ES nuestro.
		killProcessOnPort(API_PORT);
		await esperar(800);
	}
	const python = pythonDelVenv();
	if (!python) {
		logDev(`no hay .venv en ${API_DIR}. Desde la raíz del repo:`);
		logDev('    ./setup.sh');
		logDev('    pip install -r api/requirements.txt   (con el .venv activado)');
		logDev('En Windows setup.sh no corre: ver la sección Windows del README de la raíz.');
		logDev('O, si el API corre aparte: npm run dev:web-only');
		process.exit(1);
	}
	startApi(python);
	const lista = await waitForHealth(API_READY_TIMEOUT_MS);
	if (!lista) {
		logDev(`el API no respondió ${API_HEALTH_PATH} en ${API_READY_TIMEOUT_MS / 1000} s; apago todo.`);
		salir(1);
	} else {
		startWeb();
	}
}
