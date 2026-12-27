---
name: backtest-calibracion
description: Cómo medir si las probabilidades de las señales están calibradas sobre histórico (backtest/), sin lookahead, con Brier, ECE y diagrama de fiabilidad. Usar en el paso 7, al evaluar un cambio de features/umbrales/modelo o cuando el usuario pregunte si las probabilidades son fiables.
---

# Backtest de calibración

Pregunta que responde: "cuando la herramienta dice 70 %, ¿acierta alrededor del 70 %?".
No es un backtest de rentabilidad (eso puede venir después).

## Definir "acierto" (en config, decidir con el usuario)
Para una señal de compra en la vela `t`: acierto si el precio toca `target` antes que `stop`
en las siguientes `horizon` velas (niveles de `risk/` con el perfil elegido). Venta: simétrico.
Si no toca ninguno en el horizonte -> `sin_resolver` (contarlo aparte, no como fallo silencioso).
Si una misma vela toca ambos -> contar como fallo (conservador) y documentarlo.

## Reglas anti-trampa
- Mismo código que en vivo: misma función de features, mismo cliente (stub o real), mismo `risk/`.
- En cada `t` solo se usan velas cerradas hasta `t`. Test: añadir datos futuros no cambia la señal en `t`.
- Umbrales ajustados con datos de un periodo se evalúan en otro posterior (walk-forward / out-of-sample).
- Con el **cliente real**, un backtest hace muchas llamadas: **pregunta antes** (coste y número de llamadas)
  y cachea respuestas por hash de categorías.

## Métricas
- **Brier score** y **log loss** de la probabilidad de la dirección emitida.
- **Diagrama de fiabilidad**: bins de probabilidad (p. ej. 10 bins, en config), tasa de acierto real
  y número de señales por bin (con intervalo de Wilson; bins con pocas señales se marcan).
- **ECE** (error de calibración esperado).
- Contexto: número de señales, % `esperar`, % `sin_resolver`, tasa base de acierto.
  Compara con una referencia ingenua (siempre predecir la tasa base).
- Opcional: separar por régimen/categoría para ver dónde se descalibra.

## Salida
`backtest/reports/<fecha>_<versiones>/`: `summary.json`, `signals.csv`, `reliability.png`.
Incluye en el informe las versiones (features, modelo, config hash) y el rango de fechas.
Muestra al usuario el resumen y el diagrama, y una conclusión en lenguaje llano.

## Tests
Señales sintéticas con calibración conocida (p. ej. probabilidad p y resultado Bernoulli(p)) ->
ECE cercano a 0; probabilidades sesgadas -> ECE alto. Resolución target/stop con velas de ejemplo.
