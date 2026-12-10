// Svelte Action para reencuadrar una miniatura arrastrándola.
//
// La miniatura es un <img> con object-fit: cover dentro de una caja cuadrada;
// el reencuadre es su object-position, guardado por ruta en estado.recortes
// (localStorage: preferencia de ESTE browser, no dato del dominio).
//
// object-fit:cover escala la imagen (uniforme) hasta que cubre la caja, y
// object-position: x% y% decide qué franja del sobrante queda fuera. A x=0%
// se ve el borde IZQUIERDO/SUPERIOR de la imagen (el sobrante recorta a la
// derecha/abajo); a x=100% se ve el borde derecho/inferior.
//
// Arrastrar hacia la derecha debe sentirse como mover la FOTO con el cursor
// (la foto "sigue" al mouse), lo que implica que la franja visible se
// desplaza hacia la IZQUIERDA dentro de la imagen — por eso el signo negativo
// en dx/exceso más abajo. Verificado a mano con los casos límite 0%/100%.
//
// Preview en vivo escribiendo al $state; la persistencia a localStorage ocurre
// AL SOLTAR, no en cada frame. Doble clic restaura el centrado.

import type { Action } from 'svelte/action';
import { estado, guardarRecortes } from './estado.svelte';

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export const arrastrarRecorte: Action<HTMLImageElement, { ruta: string }> = (node, params) => {
	let ruta = params.ruta;
	let arrastrando = false;
	let x0 = 0;
	let y0 = 0;
	let inicioX = 50;
	let inicioY = 50;
	let excesoX = 0;
	let excesoY = 0;

	// El handle de mover (HTML5 drag-and-drop) vive en otro elemento; la imagen
	// no debe iniciar su propio drag nativo o chocaría con estos pointer events.
	node.draggable = false;
	node.style.cursor = 'grab';
	node.style.touchAction = 'none';

	function abajo(e: PointerEvent) {
		if (e.button !== 0 || !node.naturalWidth) return;
		const rect = node.getBoundingClientRect();
		const escala = Math.max(rect.width / node.naturalWidth, rect.height / node.naturalHeight);
		excesoX = node.naturalWidth * escala - rect.width;
		excesoY = node.naturalHeight * escala - rect.height;
		const actual = estado.recortes[ruta] ?? { x: 50, y: 50 };
		inicioX = actual.x;
		inicioY = actual.y;
		x0 = e.clientX;
		y0 = e.clientY;
		arrastrando = true;
		node.setPointerCapture(e.pointerId);
		node.style.cursor = 'grabbing';
		e.preventDefault();
	}

	function mover(e: PointerEvent) {
		if (!arrastrando) return;
		const dx = e.clientX - x0;
		const dy = e.clientY - y0;
		const x = excesoX > 1 ? clamp(inicioX - (dx / excesoX) * 100, 0, 100) : inicioX;
		const y = excesoY > 1 ? clamp(inicioY - (dy / excesoY) * 100, 0, 100) : inicioY;
		estado.recortes[ruta] = { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10 };
	}

	function arriba(e: PointerEvent) {
		if (!arrastrando) return;
		arrastrando = false;
		node.style.cursor = 'grab';
		if (node.hasPointerCapture(e.pointerId)) node.releasePointerCapture(e.pointerId);
		guardarRecortes();
	}

	function restaurar() {
		if (estado.recortes[ruta]) {
			const { [ruta]: _, ...resto } = estado.recortes;
			estado.recortes = resto;
			guardarRecortes();
		}
	}

	node.addEventListener('pointerdown', abajo);
	node.addEventListener('pointermove', mover);
	node.addEventListener('pointerup', arriba);
	node.addEventListener('pointercancel', arriba);
	node.addEventListener('dblclick', restaurar);

	return {
		update(p) {
			ruta = p.ruta;
		},
		destroy() {
			node.removeEventListener('pointerdown', abajo);
			node.removeEventListener('pointermove', mover);
			node.removeEventListener('pointerup', arriba);
			node.removeEventListener('pointercancel', arriba);
			node.removeEventListener('dblclick', restaurar);
		}
	};
};
