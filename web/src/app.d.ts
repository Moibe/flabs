// See https://svelte.dev/docs/kit/types#app.d.ts
declare global {
	namespace App {
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		// interface PageState {}
		// interface Platform {}
	}

	interface ImportMetaEnv {
		/** URL del API de facid. Default http://127.0.0.1:8007 (ver src/lib/api.ts). */
		readonly VITE_API_URL?: string;
	}
}

export {};
