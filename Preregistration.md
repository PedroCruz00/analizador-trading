# Pre-registro — Validación de momentum en 4h

> **Regla de oro:** este archivo se commitea ANTES de correr la validación.
> Una vez commiteado, no se edita la hipótesis ni los umbrales. Si algo cambia
> después de ver resultados, se registra como una entrada nueva fechada al final,
> explicando qué cambió y por qué. Cambiar los criterios después de ver los
> números anula la validación.

Fecha de pre-registro: **2026-10-23** · Commit: **Sello local** (sin git: SHA-256 del archivo en `prereg_sellos.jsonl`)

---

## 1. Procedencia (fase de descubrimiento, ya realizada)

- Dataset de descubrimiento: 4h, ~41.190 velas, 24 meses, 10 pares prioritarios.
- Hallazgo: con RSI en sobrecompra el precio tiende a **seguir subiendo** (+0,06 R
  en ambos sub-periodos). Es momentum/continuación, lo contrario de la tesis SMC
  original (reversión a la media).
- Estado estadístico del hallazgo: error típico (~0,06 R) ≈ tamaño de la ventaja.
  **No concluyente.** Por eso se valida en datos nuevos.

Estos datos ya están "quemados": no vuelven a usarse para decidir nada.

## 2. Hipótesis (bloqueada, falsable)

**H1.** En futuros perpetuos USDT-M, en 4h, una condición de momentum alcista
predice retornos futuros positivos netos de coste; y su espejo bajista, negativos.

Definición EXACTA de la señal (sin parámetros libres añadidos durante la validación):

- Condición de entrada LONG: `RSI(14, 4h) >= UMBRAL_RSI` (continuación).
- Condición de entrada SHORT: `RSI(14, 4h) <= 100 - UMBRAL_RSI`.
- `UMBRAL_RSI` se fija aquí y ahora en: **70** _(ajústalo antes de commitear; una vez fijado, no se mueve)._
- Gestión simétrica y fija: SL y TP a `K_ATR = 1.5 × ATR(14, 4h)` (R simétrico ≈ 1).
  Timeout: 12 velas de 4h. Entrada en el open de t+1. Mismos costes del backtester
  (taker 0,05% + slippage 0,02% por lado).
- Sin filtros adicionales, sin SMC, sin optimizar. Esto es un test de UNA hipótesis.

Si quieres probar una rejilla pequeña (p. ej. `UMBRAL_RSI ∈ {65,70,75}` y
`K_ATR ∈ {1.0,1.5,2.0}` = 9 combinaciones), se permite, pero entonces aplica la
corrección por pruebas múltiples de la sección 4. Declara aquí el tamaño de la
rejilla: **1 combinación** (`UMBRAL_RSI = 70`, `K_ATR = 1.5`; sin corrección por pruebas
múltiples: IC del 95 %).

## 3. Datos y partición

- Universo de validación: 30–40 pares USDT-M PERPETUAL TRADING, filtro de volumen
  estándar, excluyendo los 10 prioritarios usados en descubrimiento **y** cualquier
  par ya mirado. Los pares de descubrimiento NO entran en la validación.
- Histórico: todo el disponible (objetivo 3+ años de 4h).
- Partición (elige una y márcala):
  - [x] **Held-out por pares:** validar solo en los pares nuevos (recomendado,
        porque el descubrimiento fue por condición, no por par).
  - [ ] **Walk-forward temporal** con _purga_ y _embargo_ (≥ 1 vela de separación
        entre train y test para no filtrar información por el solape de ventanas).
- Una sola pasada de validación. No se re-mira tras ajustar.

### 3b. Detalles de ejecución (fijados antes de sellar)

- Universo: los 40 pares de mayor volumen 24h el día de la ejecución que sean
  PERPETUAL / TRADING / USDT, con volumen ≥ 10M USDT y ≥ 1 año de historial,
  excluyendo los 10 prioritarios y los ya mirados (ZILUSDT, MANAUSDT, GRTUSDT).
  Si quedan menos de 30 pares: NO concluyente.
- Histórico: hasta 6 años hacia atrás (todo el disponible).
- Trades: todos los de la señal, máx. 1 abierto por par y sin tope global de
  posiciones (se mide la hipótesis por señal, no una cartera de 2 huecos).
- IC 95 %: bootstrap por bloques semanales (10.000 remuestreos): los trades de una
  misma semana se remuestrean juntos, porque los pares cripto se mueven juntos.
- Mitades temporales: corte en el punto medio del calendario entre la primera y la
  última entrada.
- Par positivo: media de R neto del par > 0.
- Script: `python -m analizador.validation --ejecutar` (exige sello válido; una sola
  pasada; guarda pares, trades y veredicto en `validation_out/`).

## 4. Estadística y decisión

- Métrica primaria: **media de R neto por trade**, con intervalo de confianza del
  95% por bootstrap (≥ 10.000 remuestreos).
- Métricas de apoyo: profit factor, % de pares individualmente positivos,
  estabilidad entre la primera y la segunda mitad temporal.
- Potencia: con desviación típica de R ≈ σ, el error típico es σ/√n. Para detectar
  una ventaja de 0,05 R con el IC excluyendo el cero hacen falta del orden de
  **n ≳ 1.600 trades** (si σ ≈ 1). Declara el σ observado y recalcula n.
- Corrección por pruebas múltiples: si se probó una rejilla de `m` combinaciones,
  el umbral del IC se ajusta (Bonferroni: usar IC del `95/m %`) o se reporta el
  Deflated Sharpe. Reporta el resultado de la **mejor** combinación ya corregida.

### Criterio GO / NO-GO (pre-fijado)

**GO** (seguir hacia una estrategia candidata, aún sin dinero real) solo si TODO:

- Media de R neto OOS ≥ **0,05**.
- Límite inferior del IC 95% (corregido) **> 0**.
- Nº de trades OOS ≥ **400** (piso de potencia; por debajo = NO concluyente, no GO).
- Positiva en **ambas** mitades temporales.
- **≥ 60%** de los pares individualmente positivos.

**NO-GO** en cualquier otro caso. "No concluyente" cuenta como NO-GO: se cierra
la vía de momentum y se pasa al plan B (herramienta como analizador de contexto).

## 5. Caja de tiempo

Presupuesto para esta validación: **1 semana (hasta el 2026-10-30)**. Si al vencer no
hay un GO limpio según la sección 4, se para. Nada de "una corrida más".

## 6. Qué invalida la prueba

- Tocar los pares/fechas de validación durante el ajuste.
- Cambiar `UMBRAL_RSI`, `K_ATR`, el timeout o los costes después de ver resultados.
- Añadir filtros nuevos para "rescatar" un resultado flojo.
- Reportar una combinación de rejilla sin la corrección por pruebas múltiples.

---

## Registro de cambios posteriores al pre-registro

_(solo si fuera imprescindible; cada entrada fechada y justificada)_

- **2026-10-25 — Fallo del motor de backtest y re-ejecución única.** `backtest.run_portfolio`
  liberaba el par cuando la operación anterior cerraba *durante* la vela de entrada de la nueva
  (`exit_time > entry_time`): al entrar eso no se sabe, así que la selección de trades miraba el
  futuro (el 31 % de los trades de la validación entraba así). **Corrección (objetiva, no depende
  del resultado):** el par sigue ocupado hasta que la vela de salida haya cerrado antes de la
  entrada (`>=`); lo mismo en `cartera_bt`. **Lo ya visto antes de re-ejecutar:** en los trades de
  esta validación, los afectados daban +0,236 R y el resto −0,008 R; en los 10 pares de
  descubrimiento, la regla corregida da +0,014 R (ET 0,013). **Cómo se re-ejecuta:** los mismos 40
  pares de `validation_out/resultado.json`, la misma ventana de datos (72 meses hasta
  2026-10-23T23:10:09Z), misma señal, costes, bootstrap y criterios GO / NO-GO. Una sola pasada:
  `python -m analizador.rerun_motor --ejecutar`; su veredicto sustituye al anterior. Salida
  anterior guardada en `validation_out_v1_motor_con_fallo/`. Diferencia conocida: ahora los
  backtests descartan velas sin volumen (`drop_untradable`, corrección del 2026-10-24).
