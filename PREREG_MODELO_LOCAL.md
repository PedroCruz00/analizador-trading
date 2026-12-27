# Pre-registro — Modelo local v1 para ordenar señales de momentum_4h

> **Regla de oro:** se sella (`python -m analizador.prereg sellar --archivo PREREG_MODELO_LOCAL.md`)
> ANTES de entrenar o evaluar nada. Después no se cambian variables, modelo, partición, métrica ni
> criterios. Cualquier cambio va fechado al final y se re-sella.

Fecha de pre-registro: **2026-10-24** · Sello: local (`prereg_sellos.jsonl`)

---

## 1. Procedencia

- La medición de Jev (PREREG_JEV.md, 2026-10-24) dio **NO APORTA**: su probabilidad no separa las
  señales (Δ −0,006 R, AUC 0,504). Rama acordada: probar un modelo propio con datos que el barrido
  de la estrategia no usa.

## 2. Pregunta

¿Un modelo local entrenado con datos históricos ordena las señales de momentum_4h de forma que el
tercio con mejor puntuación rinda claramente más que el tercio con peor puntuación, en datos que
el modelo no ha visto?

## 3. Variables (fijas, todas categóricas y disponibles en histórico)

- De la estrategia, en la vela de señal: dirección, tendencia, volatilidad, fuerza de tendencia,
  volumen, extensión, impulso 24 h, impulso 7 días (mismas categorías y umbrales de `config.yaml`).
- Funding: categoría del último funding publicado antes de la señal (umbrales de `features`).
- Régimen de BTC (nuevo): tendencia de BTC en 4h (cierre frente a su EMA de 50), impulso de BTC en
  7 días (mismos tramos que `impulse_long_bins`) y alineación de la señal con la tendencia de BTC
  (a favor / en contra).
- Sin símbolo ni fecha como variables. No entran open interest ni libro (no hay histórico largo).

## 4. Modelo (fijo, sin ajuste de hiperparámetros)

- Regresión logística con codificación one-hot, regularización L2 con C = 1,0, objetivo = acierto
  (R neto > 0). Puntuación = probabilidad predicha de acierto.

## 5. Datos y partición (por pares)

- **Entrenamiento:** señales de los 10 pares de descubrimiento + la mitad de los pares retirados
  (elegida al azar por símbolo, semilla 20261024).
- **Prueba:** señales de los 40 pares de la validación + la otra mitad de los retirados.
- Señales y resultados: los del backtest de momentum_4h (entrada en el open de t+1, costes estándar,
  máx. 1 posición por par). Ningún par está a la vez en entrenamiento y prueba.

## 6. Métricas (en el conjunto de prueba)

- **Primaria:** Δ = media de R del tercio alto por puntuación − media de R del tercio bajo, con
  IC 95 % por bootstrap de bloques semanales (10.000 remuestreos).
- **Secundarias (informativas):** Δ por grupo, Δ por mitad temporal, AUC, Brier frente a la tasa
  base, calibración por deciles.

## 7. Criterio y decisión (pre-fijados)

**APORTA** solo si TODO:

- Δ ≥ **0,05 R** y límite inferior del IC 95 % **> 0**.
- Δ **> 0** en supervivientes y en retirados.
- Δ **> 0** en ambas mitades temporales del conjunto de prueba.

Decisión:

- **APORTA** → nivel 1 del árbol v1: se descartan las señales por debajo del corte del tercio bajo
  **calculado en entrenamiento**; el titular de la tarjeta pasa a la probabilidad del modelo solo
  si su Brier en prueba es mejor que el de la tasa base.
- **NO APORTA** → la estrategia sigue sola (titular = acierto histórico) y se empieza a guardar open
  interest y libro de cada análisis para un forward test.

## 8. Caja de tiempo y ejecución

Presupuesto: **3 días (hasta el 2026-10-27)**. Una sola pasada: `python -m analizador.local_model --ejecutar` (exige este
archivo sellado y se niega a repetir si ya existe `local_model_out/resultado.json`).

## 9. Limitaciones conocidas

- Los 40 pares de prueba ya se usaron en la validación y en la medición de Jev (se conoce su
  resultado agregado), aunque el modelo no se entrena con ellos.
- Partición por pares, no por tiempo: el régimen de BTC es el mismo para todos los pares en cada
  momento, así que el modelo podría aprender "épocas". Por eso el criterio exige ambas mitades
  temporales.
- Si la ventaja de momentum es pequeña, es probable que ningún modelo con estas variables la amplíe.

## 10. Qué invalida la prueba

- Cambiar variables, modelo, C, partición, semilla, métrica o criterio tras ver resultados.
- Evaluar en prueba más de una vez o probar variantes "para ver".

---

## Registro de cambios posteriores

- **2026-10-24 — Fallo de datos y re-ejecución única.** La primera ejecución (sello del 2026-10-24
  15:41 UTC) dio APORTA (Δ +0,27 R), pero con datos contaminados: Binance sirve velas de pares
  deslistados tras su `deliveryDate` con volumen cero y precio congelado, y el backtest generaba
  señales falsas en ellas (RSI 100, ATR → 0). Afectaba a los pares retirados de entrenamiento y de
  prueba (en prueba, 492 casos con R medio −0,64; coeficiente dominante `volumen_sin_datos`).
  **Corrección (objetiva, no depende del resultado):** los backtests descartan las velas con volumen
  cero y las posteriores al deslistado (`binance.drop_untradable`); se regeneraron los trades de
  pares retirados. **Lo ya visto antes de re-ejecutar:** el veredicto contaminado y un diagnóstico
  en el conjunto de prueba sin esos casos (Δ +0,23, IC [+0,15, +0,32]). No cambia nada más: mismas
  variables, modelo, C, partición, semilla, métrica y criterio. Se re-ejecuta **una sola vez** y ese
  resultado es el que cuenta. Salida contaminada guardada en `local_model_out_v1_contaminado/`.

- **2026-10-25 — Fallo del motor de backtest y re-ejecución única.** Los trades de entrenamiento
  y prueba salían de `backtest.run_portfolio`, que miraba el futuro (ver el registro de cambios de
  Preregistration.md del mismo día). **Corrección:** regla de solapamiento estricta. **Lo ya visto
  antes de re-ejecutar:** solo el diagnóstico de esa entrada (no se ha mirado el modelo con los
  trades corregidos). **Cómo se re-ejecuta:** trades regenerados con el motor corregido, mismos
  pares (los 10 de descubrimiento, los 40 de la validación y los 96 retirados de
  `robustness_out/trades_retirados.csv`, mismo reparto por semilla), datos cortados en
  2026-10-23T23:10:09Z (un día antes que la ejecución original, para usar la misma ventana que la
  validación). Mismas variables, modelo, C, partición, semilla, métrica y criterio. Una sola
  pasada (`python -m analizador.rerun_motor --ejecutar`). Salida anterior en
  `local_model_out_v2_motor_con_fallo/` y `robustness_out_v2_motor_con_fallo/`. **El modelo en vivo
  no cambia:** el forward test (PREREG_FORWARD.md) fija `momentum_local_v1.json`; si este da
  APORTA, el nuevo se exporta aparte y solo se usaría tras el forward test.
