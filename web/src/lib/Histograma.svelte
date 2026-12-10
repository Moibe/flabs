<script lang="ts">
	// Distribución de scores: misma persona vs personas distintas.
	//
	// Decisiones de diseño (guía dataviz):
	// - Barras AGRUPADAS, no superpuestas con transparencia: el traslape es el
	//   resultado del experimento, y mezclar colores lo vuelve ilegible justo
	//   donde importa. Hay 2px de separación entre rellenos vecinos.
	// - El área de plot tiene su PROPIA superficie oscura (--plot-surface) en vez
	//   de heredar el gradiente. Sobre el extremo claro del gradiente los dos
	//   colores de serie caen a 2.6:1 y 2.1:1 de contraste; sobre esta superficie
	//   pasan 3:1. La paleta está validada contra este color, no contra el fondo.
	// - La porción de cada barra que el threshold actual clasifica MAL se marca
	//   con textura + contorno, nunca sólo con color: así el error se distingue
	//   en impresión, en daltonismo y en forced-colors.
	// - El texto usa tinta, nunca el color de la serie.

	let {
		match,
		nonmatch,
		threshold,
		bins = 22,
		onUmbral
	}: {
		match: number[];
		nonmatch: number[];
		threshold: number;
		bins?: number;
		onUmbral?: (t: number) => void;
	} = $props();

	const uid = $props.id();

	const W = 900;
	const H = 330;
	const M = { top: 18, right: 16, bottom: 46, left: 46 };
	const pw = W - M.left - M.right;
	const ph = H - M.top - M.bottom;
	const GAP = 2;

	// El dominio INCLUYE el threshold, para que la línea nunca salga del plot.
	const dominio = $derived.by(() => {
		const todos = [...match, ...nonmatch, threshold];
		let lo = Math.min(...todos);
		let hi = Math.max(...todos);
		if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
			lo = 0;
			hi = 1;
		}
		const rango = hi - lo || 0.1;
		const pad = rango * 0.06;
		return { lo: lo - pad, hi: hi + pad };
	});

	const xDe = (v: number) => M.left + ((v - dominio.lo) / (dominio.hi - dominio.lo)) * pw;

	const cubetas = $derived.by(() => {
		const { lo, hi } = dominio;
		const ancho = (hi - lo) / bins;
		const ms = match;
		const nms = nonmatch;
		return Array.from({ length: bins }, (_, i) => {
			const bLo = lo + i * ancho;
			const bHi = bLo + ancho;
			// El último bin incluye su borde derecho para no perder el máximo.
			const dentro = (v: number) => (i === bins - 1 ? v >= bLo && v <= bHi : v >= bLo && v < bHi);
			const m = ms.filter(dentro);
			const nm = nms.filter(dentro);
			return {
				bLo,
				bHi,
				m: m.length,
				nm: nm.length,
				// Un par match con score BAJO el threshold se rechaza: falso rechazo.
				mMal: m.filter((v) => v < threshold).length,
				// Un par non-match con score SOBRE el threshold se acepta: falsa aceptación.
				nmMal: nm.filter((v) => v >= threshold).length
			};
		});
	});

	const yMax = $derived(Math.max(1, ...cubetas.map((c) => Math.max(c.m, c.nm))));
	const alto = (c: number) => (c / yMax) * ph;
	const base = M.top + ph;

	const ticksY = $derived.by(() => {
		const paso = Math.max(1, Math.ceil(yMax / 5));
		const t: number[] = [];
		for (let v = 0; v <= yMax; v += paso) t.push(v);
		return t;
	});

	const ticksX = $derived.by(() => {
		const rango = dominio.hi - dominio.lo;
		const pasos = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1];
		const paso = pasos.find((p) => rango / p <= 9) ?? 1;
		const t: number[] = [];
		for (let v = Math.ceil(dominio.lo / paso) * paso; v <= dominio.hi + 1e-9; v += paso) {
			t.push(Math.round(v * 1000) / 1000);
		}
		return t;
	});

	// Esquinas redondeadas sólo arriba, ancladas a la base.
	function barra(x: number, y: number, w: number, h: number, r = 4): string {
		if (h <= 0 || w <= 0) return '';
		const rr = Math.min(r, w / 2, h);
		return `M${x},${y + h} L${x},${y + rr} Q${x},${y} ${x + rr},${y} L${x + w - rr},${y} Q${x + w},${y} ${x + w},${y + rr} L${x + w},${y + h} Z`;
	}

	const sw = $derived(pw / bins);
	const bw = $derived((sw - 2 * GAP) / 2);

	function clic(e: MouseEvent) {
		if (!onUmbral) return;
		const svg = e.currentTarget as SVGSVGElement;
		const rect = svg.getBoundingClientRect();
		const sx = ((e.clientX - rect.left) / rect.width) * W;
		if (sx < M.left || sx > M.left + pw) return;
		const t = dominio.lo + ((sx - M.left) / pw) * (dominio.hi - dominio.lo);
		onUmbral(Math.max(-1, Math.min(1, Math.round(t * 1000) / 1000)));
	}

	const malTotal = $derived(cubetas.reduce((a, c) => a + c.mMal + c.nmMal, 0));
</script>

<figure class="histo">
	<!-- El clic en la gráfica es un ATAJO de puntero redundante: el mismo
	     threshold se ajusta con el slider `input[type=range]` de la página,
	     que ya es enfocable y operable con teclado. Por eso el SVG no
	     necesita su propio manejo de teclado. -->
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<svg
		viewBox="0 0 {W} {H}"
		role="img"
		aria-label="Histograma de scores: {match.length} pares de la misma persona y {nonmatch.length} de personas distintas; con el threshold {threshold.toFixed(3)} quedan {malTotal} mal clasificados."
		onclick={clic}
		class:clicable={!!onUmbral}
	>
		<defs>
			<!-- 45° en una serie y 135° en la otra, para que no se confundan entre sí. -->
			<pattern id="{uid}-tex-m" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
				<line x1="0" y1="0" x2="0" y2="6" stroke="#fff" stroke-width="2" />
			</pattern>
			<pattern id="{uid}-tex-nm" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(135)">
				<line x1="0" y1="0" x2="0" y2="6" stroke="#fff" stroke-width="2" />
			</pattern>
		</defs>

		<rect x="0" y="0" width={W} height={H} rx="12" fill="var(--plot-surface)" />

		{#each ticksY as v (v)}
			<line x1={M.left} x2={M.left + pw} y1={base - alto(v)} y2={base - alto(v)} stroke="var(--linea)" />
			<text x={M.left - 8} y={base - alto(v) + 4} text-anchor="end" class="eje">{v}</text>
		{/each}
		{#each ticksX as v (v)}
			<line x1={xDe(v)} x2={xDe(v)} y1={base} y2={base + 5} stroke="var(--ink-3)" />
			<text x={xDe(v)} y={base + 19} text-anchor="middle" class="eje">{v.toFixed(2)}</text>
		{/each}
		<text x={M.left + pw / 2} y={H - 6} text-anchor="middle" class="eje">score (similitud coseno)</text>

		{#each cubetas as c, i (i)}
			{@const x0 = M.left + i * sw + GAP / 2}
			{@const xm = x0}
			{@const xn = x0 + bw + GAP}
			<g class="grupo">
				<title
					>{c.bLo.toFixed(3)} – {c.bHi.toFixed(3)}: {c.m} misma persona{c.mMal ? ` (${c.mMal} rechazados)` : ''}, {c.nm}
					personas distintas{c.nmMal ? ` (${c.nmMal} aceptados)` : ''}</title
				>
				{#if c.m}
					<path d={barra(xm, base - alto(c.m), bw, alto(c.m))} fill="var(--serie-match)" />
				{/if}
				{#if c.nm}
					<path d={barra(xn, base - alto(c.nm), bw, alto(c.nm))} fill="var(--serie-nonmatch)" />
				{/if}
				{#if c.mMal}
					<path
						d={c.mMal === c.m
							? barra(xm, base - alto(c.m), bw, alto(c.m))
							: `M${xm},${base} h${bw} v${-alto(c.mMal)} h${-bw} Z`}
						fill="url(#{uid}-tex-m)"
						stroke="#fff"
						stroke-width="1.5"
						pointer-events="none"
					/>
				{/if}
				{#if c.nmMal}
					<path
						d={c.nmMal === c.nm
							? barra(xn, base - alto(c.nm), bw, alto(c.nm))
							: `M${xn},${base} h${bw} v${-alto(c.nmMal)} h${-bw} Z`}
						fill="url(#{uid}-tex-nm)"
						stroke="#fff"
						stroke-width="1.5"
						pointer-events="none"
					/>
				{/if}
			</g>
		{/each}

		<line x1={M.left} x2={M.left + pw} y1={base} y2={base} stroke="var(--ink-3)" />

		<!-- El threshold es anotación, no serie — va en tinta. -->
		<line
			x1={xDe(threshold)}
			x2={xDe(threshold)}
			y1={M.top - 4}
			y2={base}
			stroke="#fff"
			stroke-width="2"
			stroke-dasharray="5 4"
			pointer-events="none"
		/>
		<text
			x={xDe(threshold) + (xDe(threshold) > M.left + pw - 90 ? -6 : 6)}
			y={M.top + 10}
			text-anchor={xDe(threshold) > M.left + pw - 90 ? 'end' : 'start'}
			class="etq-t">t = {threshold.toFixed(3)}</text
		>
	</svg>
	<figcaption class="leyenda">
		<span><i class="sw" style="background: var(--serie-match)"></i>misma persona ({match.length})</span>
		<span><i class="sw" style="background: var(--serie-nonmatch)"></i>personas distintas ({nonmatch.length})</span>
		<span><i class="sw tex"></i>clasificado mal con este threshold ({malTotal})</span>
		{#if onUmbral}<span class="tenue">clic en la gráfica para mover el threshold</span>{/if}
	</figcaption>
</figure>

<style>
	.histo {
		margin: 0;
	}
	svg {
		width: 100%;
		height: auto;
		display: block;
	}
	svg.clicable {
		cursor: crosshair;
	}
	.eje {
		fill: var(--ink-3);
		font-size: 12px;
		font-family: ui-monospace, Consolas, monospace;
	}
	.etq-t {
		fill: var(--ink);
		font-size: 13px;
		font-weight: 600;
		font-family: ui-monospace, Consolas, monospace;
	}
	.grupo:hover path {
		filter: brightness(1.15);
	}
	.leyenda {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem 1.2rem;
		font-size: 0.8rem;
		color: var(--ink-2);
		margin-top: 0.5rem;
	}
	.leyenda span {
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
	}
	.sw {
		width: 0.85rem;
		height: 0.85rem;
		border-radius: 3px;
		display: inline-block;
	}
	.sw.tex {
		border: 1.5px solid #fff;
		background: repeating-linear-gradient(45deg, #fff 0 2px, transparent 2px 5px), var(--plot-surface);
	}
</style>
