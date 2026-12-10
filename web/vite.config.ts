import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

// No existe svelte.config.js: la config de SvelteKit vive aqui, inline en el
// plugin (soportado desde @sveltejs/kit 2.62). Si alguien corre `npx sv create`
// encima, va a generar un svelte.config.js que hay que fusionar aqui o borrar
// (si existe, SvelteKit lo ignora y avisa).
export default defineConfig({
	// Fijo en vez del 5173 default (5200 en el inventario de puertos del
	// usuario). strictPort: false porque si algun dia esta ocupado, preferimos
	// que Vite corra en otro puerto avisando en consola a que la sesion de dev
	// truene — el CORS del API cubre 5200-5299, asi que el corrimiento no se ve
	// como "API apagada".
	server: { port: 5200, strictPort: false },
	preview: { port: 5200, strictPort: false },
	plugins: [
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// adapter-static con fallback = SPA. Esta app es un tablero LOCAL que
			// lee todo del API en runtime, asi que no hay nada que renderizar en
			// servidor: sin fallback, adapter-auto intentaria prerenderizar rutas
			// que dependen de fetch al API y el build tronaria.
			adapter: adapter({ fallback: 'index.html' })
		})
	]
});
