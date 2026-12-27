# Pre-registro — Forward test en papel de momentum_4h + modelo local v1

> **Regla de oro:** se sella (`python -m analizador.prereg sellar --archivo PREREG_FORWARD.md`) antes
> de que empiece a contar. Hasta cumplirse la condición de parada solo se mira el RECUENTO de señales,
> nunca su rendimiento (`python -m analizador.forward` lo impone). Mirar antes y parar "cuando salga
> bien" anula la prueba.

Fecha de pre-registro: **2026-10-24** · Sello: local (`prereg_sellos.jsonl`)

---

## 1. Pregunta

En vivo, sin sesgo de supervivencia, ¿las señales de momentum_4h que el modelo local deja pasar
tienen expectativa positiva neta de costes, y rinden más que las que descarta?

## 2. Qué cuenta como dato (fijo)

- Señales de `momentum_4h` registradas por la app (scanner o tarjetas) con vela de señal **posterior
  al sello** de este documento. Las registradas antes no cuentan.
- Una por (par, vela): analizar la misma vela varias veces cuenta una vez.
- Resultado: el mismo motor del backtest. Entrada en el open de la vela siguiente, SL y TP a las
  distancias de la estrategia, timeout de 12 velas, comisión 0,05 % + slippage 0,02 % por lado.
- Modelo: exactamente `modelos/momentum_local_v1.json` (corte 0,516). "Pasa" = puntuación ≥ corte.
- Universo: el del scanner en cada momento (pares que cotizan ese día), sin elegir pares a mano.

## 3. Condición de parada (lo primero que ocurra)

- **400 señales resueltas que pasan el modelo**, o
- **caja de tiempo:** **12 semanas** (84 días desde el sello, hasta el 2027-01-16).

## 4. Métricas (solo al parar)

- **Primaria:** media de R neto de las señales que pasan, IC 95 % por bootstrap de bloques semanales
  (las señales llegan en racimos: muchas a la vez en la misma dirección).
- **Secundarias:** media de R de las descartadas, diferencia pasan − descartadas, acierto, calibración
  del modelo (probabilidad media frente a acierto real).

## 5. Criterio y decisión (pre-fijados)

**CONFIRMA** solo si TODO:

- Al menos **400** señales resueltas que pasan el modelo (si se para por tiempo con menos:
  NO concluyente).
- Media de R neto de las que pasan **≥ 0,05 R** y límite inferior del IC 95 % **> 0**.
- Media de las que pasan **mayor** que la de las descartadas.

Decisión:

- **CONFIRMA** → se puede plantear (decisión aparte) un piloto con dinero real pequeño y con tope de
  posiciones simultáneas en la capa de riesgo.
- **NO CONFIRMA / NO concluyente** → nada de dinero real; se revisa estrategia y modelo.

## 6. Limitaciones conocidas

- Mide cada señal por separado, no una cartera: en la práctica muchas señales coinciden en el tiempo
  y en la dirección, y operarlas todas multiplica el riesgo.
- Depende de que el scanner esté funcionando: los huecos (ordenador apagado) reducen la muestra pero
  no la sesgan, porque no se eligen a mano.
- El precio de entrada real (manual) puede diferir del open de la vela siguiente.

## 7. Qué invalida la prueba

- Mirar rendimientos antes de la condición de parada, o parar antes por ellos.
- Cambiar el modelo, el corte, la estrategia, los costes o el criterio durante la prueba.
- Elegir a mano qué señales cuentan.

---

## Registro de cambios posteriores

- **2026-10-26 — Universo del scanner de 40 a 80 pares** (`datos.scan_universe_limit`), a petición
  del usuario para tener más señales. No responde a ningún resultado: de esta prueba solo se ha
  mirado el recuento. Mismo filtro (USDT-M perpetuos, volumen ≥ 10M; el puesto 80 rondaba los 23M
  diarios). Las guardas de ejecución (spread, libro) siguen igual. Se sigue contando desde el
  PRIMER sello: re-sellar no reinicia la prueba ni su caja de tiempo (`prereg.first_seal`).
  Desde el mismo día, el scanner espera con el reloj real y reintenta si falla la red (antes
  podía perder cierres con el Mac en reposo): menos huecos, sin elegir señales a mano.
