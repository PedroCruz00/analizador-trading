# Pre-registro — Tercio alto del modelo y modo sombra de Jev y Muse (en vivo)

> **Regla de oro:** se sella (`python -m analizador.prereg sellar --archivo PREREG_SOMBRA.md`) antes
> de que cuente ninguna señal. Hasta la condición de parada solo se mira el RECUENTO, nunca
> rendimientos ni veredictos de los modelos frente a resultados.

Fecha de pre-registro: **2026-10-26** · Sello: local (`prereg_sellos.jsonl`)

---

## 1. Procedencia

- Tras corregir el motor de backtest (2026-10-25), momentum_4h sola es **NO-GO** (−0,0065 R) y el
  modelo local **APORTA** (Δ tercios +0,19 R): sabe sobre todo qué NO operar. Con su corte, las que
  pasan dan +0,030 R (IC95 [−0,017, +0,077]): sin ventaja demostrada.
- En la prueba ya vista, el tercio alto dio +0,074 R. Es una pista elegida después de mirar: solo
  vale como hipótesis para datos NUEVOS. Los datos del forward test aún no se han mirado (solo su
  recuento), así que sirven.
- Jev se midió en histórico (PREREG_JEV.md, NO APORTA). Muse nunca se ha medido. El usuario quiere
  saber si ambos, que son baratos, mejoran la selección de entradas. Aquí se miden en vivo, sin
  que decidan nada (modo sombra).

## 2. Qué cuenta como dato (fijo)

- Señales de `momentum_4h` registradas por el **scanner** con vela de señal **posterior al sello**
  de este documento; una por (par, vela). Mismo motor y costes que PREREG_FORWARD.md
  (`forward.resolve`: entrada en el open siguiente, SL/TP de la estrategia, 12 velas,
  0,05 % + 0,02 % por lado). Cada señal se resuelve por separado.
- Puntuación: la del modelo en vivo `modelos/momentum_local_v1.json`, registrada en la tarjeta.
- Jev y Muse: lo registrado en `logs/sombra.jsonl` para esa (par, vela). A Muse no se le pasa la
  probabilidad del modelo (`p=n/d`); prompt versión 3; modelo `muse-spark-1.3-contributor`,
  `reasoning_effort: low`. Jev: `jev-latest`, misma pregunta de entrada que en PREREG_JEV.md.
- Las señales sin revisión de un modelo (error, tope por escaneo) quedan fuera SOLO de la hipótesis
  de ese modelo.

## 3. Hipótesis y criterios (pre-fijados)

Bootstrap por bloques semanales, 10.000 remuestreos, IC 95 % (sin corrección: son 3 preguntas
distintas con decisiones independientes, declarado aquí).

**H1 · Tercio alto.** Señales con puntuación v1 **≥ 0,5629** (2/3 de las puntuaciones v1 en el
entrenamiento corregido: 14.570 señales, calculado el 2026-10-26 antes del sello).
**CONFIRMA** si: n ≥ 300 resueltas, media R ≥ 0,05 y límite inferior del IC > 0.

**H2 · Muse como veto.** Entre todas las señales revisadas: Δ = media R(`confirma`) − media
R(`rebaja` o `veta`).
**APORTA** si: n ≥ 100 en cada grupo, Δ ≥ 0,05 R, límite inferior del IC de Δ > 0 y Δ > 0 también
entre las que pasan el corte del modelo (0,516).

**H3 · Jev como ordenador.** Δ = media R del tercio alto − tercio bajo según la probabilidad que
Jev da a la dirección de la señal (terciles dentro de la muestra, empates al azar con semilla
20261024).
**APORTA** si: n ≥ 300 revisadas, Δ ≥ 0,05 R y límite inferior del IC > 0.

En cualquier otro caso: NO CONFIRMA / NO APORTA; con n por debajo del mínimo: NO concluyente.

## 4. Condición de parada

Lo primero que ocurra: **300 señales resueltas del tercio alto** (H1), o la caja de tiempo de
**6 meses desde el sello (hasta el 2027-04-26)**. Las tres hipótesis se evalúan juntas, una sola
vez, al parar.

## 5. Decisión

- H1 CONFIRMA → se puede plantear (decisión aparte) que la tarjeta solo muestre el tercio alto.
- H2 / H3 APORTA → ese modelo puede pasar a filtrar en la tarjeta (decisión aparte, con el mismo
  papel medido: Muse veta; Jev ordena). NO APORTA → se apaga su modo sombra.
- Nada de esto cambia el forward test de PREREG_FORWARD.md, que sigue con sus propias reglas.

## 6. Coste

Aprobado por el usuario (2026-10-26). Cada señal = 1 llamada a Jev + 1 a Muse; tope de 30 señales
por escaneo. Estimado: céntimos de dólar al mes. `config.sombra.enabled: false` lo apaga (y la
prueba queda NO concluyente con lo que haya).

## 7. Limitaciones conocidas

- Potencia: con σ(R) ≈ 0,93, 300 señales dan un error típico ≈ 0,054 R; solo una ventaja clara
  (≳ 0,1 R) saldría CONFIRMA. Es deliberado: mejor perder una ventaja pequeña que operar una falsa.
- Las señales llegan en racimos (misma dirección a la vez): por eso el bootstrap es por semanas.
- El umbral 0,5629 sale del mismo modelo v1 que se entrenó con trades del motor con fallo; es fijo
  y no se recalcula.

## 8. Qué invalida la prueba

- Mirar rendimientos o veredictos frente a resultados antes de parar, o parar antes por ellos.
- Cambiar el umbral, los modelos, el prompt, la pregunta de Jev, los costes o los criterios durante
  la prueba.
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
- **2026-10-26 — Muse con prompt v4 (a petición del usuario; antes de mirar ningún resultado).**
  Cambia SOLO lo que recibe y devuelve Muse en el modo sombra: (1) guía de criterio en el prompt de
  sistema (cuándo confirmar, rebajar o vetar, con principios generales de mercado); (2) contexto
  que el modelo local no tiene: cambio del interés abierto en 24 h, cuentas largas / cortas,
  presión compradora / vendedora agresiva en 4 h (Binance `/futures/data`, público) y cuántos
  pares dan señal en la misma dirección en ese escaneo; tramos en `config.yaml > features`;
  (3) `reasoning_effort: medium` (antes `low`); (4) Muse devuelve además `p`, su probabilidad de
  tocar el objetivo antes que el stop. Jev no cambia. **Consecuencias:** H2 cuenta SOLO las
  revisiones con prompt 4 (las ~10 revisiones v3 previas quedan fuera). Se añade **H4 · Muse como
  ordenador:** Δ = media R del tercio alto − tercio bajo según `p` (mismas reglas de terciles que
  H3); APORTA si n ≥ 300 revisiones v4, Δ ≥ 0,05 R y límite inferior del IC > 0. La decisión de H4
  es la de H3 (puede pasar a ordenar en la tarjeta, decisión aparte). Condición de parada, inicio
  (primer sello) y resto sin cambios. Búsqueda web de Muse: no incluida (solo existe en otra API,
  sin precio publicado; el modelo decide si busca, lo que impide medirlo de forma limpia).
- **2026-10-26 — Cadena Muse → Jev, Muse v5 y posicionamiento de todas las señales (a petición
  del usuario; antes de mirar ningún resultado).** (1) **Muse prompt 5:** además de `v` y `p`,
  devuelve factores de vocabulario cerrado respecto a la dirección: saturacion (no/leve/alta),
  agotamiento (no/posible/claro), btc y flujo (a_favor/neutral/en_contra). H2 y H4 cuentan SOLO
  revisiones con prompt 5 (las anteriores, v3 y una v4, quedan fuera). (2) **Cadena:** Jev recibe
  las categorías del par + posicionamiento + factores de Muse y responde UNA pregunta sí/no
  ligada a la dirección ("la operación alcanza su objetivo antes que su stop"); se registra `p`
  y su confianza |2p − 1|. La pregunta de Jev de H3 no cambia (se hacen las dos). Sin vuelta
  extra cuando Jev duda: con una ventaja de base pequeña casi todas las señales rondan 0,5 y se
  activaría casi siempre (más coste sin razón para esperar más calidad). Se añade **H5 · cadena
  como ordenador:** Δ = media R del tercio alto − tercio bajo según la `p` de la cadena (mismas
  reglas de terciles que H3); APORTA si n ≥ 300 cadenas completas, Δ ≥ 0,05 R y límite inferior
  del IC > 0. Su decisión es la de H3. (3) **Posicionamiento de TODAS las señales nuevas**
  (también las que superan el tope de revisiones), gratis: base de un futuro modelo local v2
  con su propio pre-registro; aquí no se evalúa. Condición de parada, inicio y resto sin cambios.

- **2026-11-03 — `muse.timeout_s` de 20 a 60 s.** Con `reasoning_effort: medium`, 27 de 120
  revisiones acabaron en ReadTimeout y esas señales quedaron sin opinión de Muse ni cadena, lo que
  puede sesgar H2, H4 y H5 si las señales difíciles tardan más. El motivo son los mensajes de error
  del registro: no se ha mirado ningún rendimiento. Prompt, modelo, hipótesis, criterios y parada
  no cambian; las revisiones ya hechas siguen contando. Se sigue contando desde el PRIMER sello.
  Del 2026-10-30 al 2026-11-03 el usuario paró el scanner: esos cierres no se revisaron.
