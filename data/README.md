# data/ — las fotos del set de calibración

**Nada de esta carpeta se versiona** salvo este README y los `.gitkeep`. El
consentimiento cubre el experimento, no un repo git perpetuo.

## Reglas

- Sólo fotos **propias** o de personas que dieron **consentimiento explícito**
  para este experimento. Nada scrapeado, ningún dataset de terceros sin revisar
  su licencia.
- Todo corre local. Las fotos no salen de la máquina: el tablero escucha sólo en
  `127.0.0.1` y no tiene deploy, a propósito.
- Cuando el experimento termine, bórralas.

## Estructura

**Una subcarpeta = una persona.** La identidad la da la carpeta, no el nombre
del archivo:

```
data/
  yo/
    01_ancla.jpg
    02_otra_sesion.jpg
    03_luz_distinta.jpg
  hermano/
    01.jpg
  amiga/
    01.jpg
    02_con_lentes.jpg
```

`python -m facid init-manifest data` genera los pares a partir de esto: misma
carpeta = misma persona, carpeta distinta = personas distintas. En modo `ancla`
(el default) la **primera foto en orden alfabético** de cada persona es su
ancla — nómbrala para que quede primero (`01_ancla.jpg`).

## Qué fotos sirven

El set vale por los casos difíciles, no por los fáciles. Si todo sale bien, el
experimento no enseñó nada.

- **Misma persona**, variando: iluminación, ángulo, años de diferencia, lentes,
  peinado o barba, resolución baja vs alta.
- **Personas distintas**, incluyendo familiares o gente con parecido real (son
  los que rompen el threshold) y gente de rasgos muy distintos (el piso).

Y sobre todo: **más personas, no más fotos de las mismas**. Con `n` pares
non-match, la FMR más chica que puedes medir es `1/n`, y los pares que salen de
las mismas fotos no son evidencia independiente.

Formatos: `.jpg .jpeg .png .bmp .webp`.
