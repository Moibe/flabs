"""facid — instrumento de medición para verificación facial, no servicio de producción.

Qué hace:

- **Verificación 1:1** (el encargo original): dos fotos -> score de similitud
  coseno, más un harness que convierte un manifiesto de pares etiquetados en
  un CSV y ese CSV en un threshold defendible, con intervalos de confianza
  honestos (Clopper-Pearson), la resolución del set declarada y un jackknife
  por persona que mide cuánto depende el resultado de una sola identidad.
- **Búsqueda 1:N** (`busqueda`), que creció encima: indexar un corpus externo
  grande y sin clasificar, y buscar a una persona dentro de él comparando sólo
  contra lo ya indexado. El historial de corridas y búsquedas vive en
  `historial`, en la misma base SQLite que la caché de embeddings.

Lo que sostiene a las dos: la caché por contenido (sha256 de la imagen + sha256
del modelo + det_size), los errores esperables como códigos y no como
excepciones, y el reintento con margen en `extract`, sin el cual nueve de cada
diez caras de un corpus de recortes no se detectan.

Fuera de alcance, a propósito: liveness / PAD, captura desde cámara o video,
fine-tuning, cualquier integración con nube. Todo corre local; la única vez que
se toca la red es la descarga inicial de los pesos (research-only, no
comerciales).
"""

__version__ = "0.1.0"
