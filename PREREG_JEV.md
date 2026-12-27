# Pre-registro — Medición de Jev (TypeSafe) sobre momentum_4h

> **Regla de oro:** este archivo se sella (`python -m analizador.prereg sellar --archivo PREREG_JEV.md`)
> ANTES de hacer ninguna llamada de medición. Una vez sellado no se cambian la muestra, lo que ve
> Jev, la métrica ni los criterios. Cualquier cambio posterior va fechado al final y se re-sella.

Fecha de pre-registro: **2026-10-24** · Sello: local (`prereg_sellos.jsonl`)

---

## 1. Pregunta

¿La probabilidad que Jev asigna a la dirección de la señal (`p_lado`) separa las señales buenas
de las malas con fuerza suficiente para usarla como filtro de momentum_4h?

## 2. Qué ve Jev (fijo)

- Estado: descripción de la estrategia + significado de cada categoría + categorías: señal, zona
  de RSI, tendencia, volatilidad, fuerza de tendencia, volumen, extensión, impulso 24 h, impulso
  7 días y funding (histórico, el último publicado antes de la señal). Spread y presión del libro
  = `sin_datos` (no hay histórico). **Sin símbolo ni fecha**: Jev no puede recordar el precio.
- Preguntas: Choice `entrada` (compra / venta / esperar) y, con señal, tres Noul informativas
  (continuación, agotamiento, condiciones normales). Modelo `jev-latest`; se registra la versión.

## 3. Muestra

- 2.500 señales de pares supervivientes (`validation_out/trades.csv`) + 2.500 de pares retirados
  (`robustness_out/trades_retirados.csv`), al azar con semilla 20261024.
- Resultado de cada caso: R neto del trade simulado (mismos costes que la validación).
- Se descartan, y se reportan, los casos cuya vela ya no exista o cuya señal no coincida con la
  del trade (efecto de borde del RSI justo en el umbral).
- Una llamada por situación distinta (los casos idénticos comparten respuesta).

## 4. Métricas

- **Primaria:** Δ = media de R del tercio alto por `p_lado` − media de R del tercio bajo.
  IC 95 % por bootstrap de bloques semanales (10.000 remuestreos). Empates de `p_lado` resueltos
  al azar con semilla fija.
- **Secundarias (solo informativas):** Δ por grupo (supervivientes / retirados), AUC de acierto,
  Brier frente a la tasa base, calibración por deciles, Δ de cada pregunta Noul.

## 5. Criterio y decisión (pre-fijados)

**APORTA** solo si TODO:

- Δ ≥ **0,05 R**.
- Límite inferior del IC 95 % **> 0**.
- Δ **> 0** tanto en supervivientes como en retirados.

Decisión:

- **APORTA** → `jev.role: filtro`, descartando el tercio bajo: `jev.min_prob` = valor de `p_lado`
  en el corte del tercio bajo de esta medición. El umbral se vuelve a comprobar en el forward test.
- **NO APORTA** → Jev sigue `informativo` (no filtra) y se valora quitarlo para ahorrar latencia.
- Las preguntas Noul **no** se usan para decidir nada en esta medición.

## 6. Caja de tiempo y ejecución

Presupuesto: **3 días (hasta el 2026-10-27)**. Coste estimado con el piloto (100 llamadas en pares de
descubrimiento, fuera de la muestra): ~1.560 llamadas × ~1.263 tokens de entrada + ~99 de salida. Una sola pasada: `python -m analizador.jev_eval --ejecutar` (exige este
archivo sellado y se niega a repetir si ya existe `jev_eval_out/resultado.json`).

## 7. Limitaciones conocidas

- Sin histórico del libro de órdenes: en vivo Jev verá spread y presión del libro; aquí no.
- Los trades son los de la validación y la robustez (ya vistos), pero Jev no los ha visto y con
  ellos no se ajusta nada salvo el umbral pre-fijado de la sección 5.
- La versión de Jev puede cambiar con el tiempo; el resultado vale para la versión registrada.

## 8. Qué invalida la medición

- Cambiar categorías, contexto, instrucciones, muestra o métrica tras ver respuestas de Jev.
- Repetir llamadas o elegir otra combinación para "mejorar" el resultado.

---

## Registro de cambios posteriores

-
