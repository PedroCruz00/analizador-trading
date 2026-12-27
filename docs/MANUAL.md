# Manual de uso

> Portada del proyecto, método y resultados: [README](../README.md). Este manual cubre el uso, la
> configuración y cada capa en detalle.

Herramienta **bajo demanda** para Binance Futures USDT-M: eliges par y perfil de riesgo,
pulsas **Analizar** y recibes una tarjeta con dirección, probabilidad, entrada, stop-loss,
objetivos, tamaño de posición y el porqué. **Nunca ejecuta órdenes**: la decisión y la
ejecución son siempre manuales.

## Uso

La forma más sencilla: un solo script que crea el entorno virtual (`.venv`) si no existe, instala
las dependencias solo si faltan o si cambió `requirements.txt`, valida la configuración y arranca.

```bash
./iniciar.sh            # interfaz + scanner del forward test en segundo plano (recomendado)
./iniciar.sh app        # solo la interfaz (./iniciar.sh app --real para usar Muse real)
./iniciar.sh estado     # ¿corre el scanner? + recuento del forward test
./iniciar.sh detener    # detiene el scanner en segundo plano
./iniciar.sh tests      # batería de tests
```

El scanner sigue corriendo aunque cierres la interfaz (registro en `logs/scanner.log`). Manualmente:

```bash
pip install -r requirements.txt
python -m analizador            # abre la interfaz en el navegador (http://127.0.0.1:8765)
python run_tests.py             # todos los tests, sin red
```

Otros modos:

```bash
python -m analizador.scanner --once                 # escaneo del universo por consola
python -m analizador.backtest --months 6 --pairs BTCUSDT ETHUSDT
python -m analizador.scanner --strategy momentum_4h # escanea al cierre de cada vela de 4h y registra (forward test)
python -m analizador.forward                        # resuelve las señales registradas: pasan vs descartadas
python -m analizador --strategy momentum_4h --real # con Jev y Muse reales (claves en .env; gasta dinero)
python -m analizador.check_models                   # una llamada de prueba a cada API (coste mínimo)
python -m analizador --config otra.yaml --no-browser
python -m analizador.backtest --strategy momentum_4h --months 36 --pairs <pares>   # cualquier comando acepta --strategy
```

Python 3.9+. Datos públicos de Binance (sin API key).

## Flujo

```
Analizar ─► datos (velas 4h, order book, funding, en paralelo)
         ─► estrategia activa: momentum_4h (setup y niveles)
         ─► features → categorías (palabras, sin números)
         ─► modelo local v1: descarta el tercio bajo y da la probabilidad
         ─► [Jev desactivado: NO APORTA] · [Muse: solo con --real, si hay entrada]
         ─► límites de pérdida · cartera · guardas de ejecución
         ─► riesgo: tamaño y redondeo a las reglas del par (determinista)
         ─► tarjeta ─► tú decides
```

**Cuándo hay señales.** momentum_4h solo da señal con el RSI(14, 4h) en zona extrema (~9 % de
las velas de cada par) y solo se puede operar en la hora siguiente a cada cierre de 4h. Analizar
un par cualquiera a una hora cualquiera da entrada ~1 de cada 65 veces: lo normal es dejar el
scanner en segundo plano (te avisa) y mirar el panel **"Señales de la última vela"** de la
interfaz, que muestra su último escaneo y un botón para el análisis fresco.

**Perfil de riesgo.** Solo cambia el tamaño (lo que pierdes si salta el stop: 0,5 / 1 / 2 % del
capital); dirección, probabilidad y niveles son los mismos. La tarjeta muestra la misma operación
con los tres perfiles, también cuando la descarta.

**Señal repetida.** Mientras el RSI siga en zona extrema, cada vela vuelve a dar señal. Si la
operación de una señal anterior del mismo par seguiría abierta, la tarjeta lo avisa: no dupliques.

Reglas de combinación (en `pipeline.py`):
- Sin setup de la estrategia no hay entrada: la tarjeta dice **esperar** y por qué.
- La entrada solo se muestra si Jev da a esa dirección al menos `jev.min_prob`.
- Muse nunca sube la probabilidad ni toca niveles. Si veta → esperar; si rebaja → prob × `downgrade_factor`.
  Si Muse falla, la tarjeta sale igual con el aviso "sin revisión de contexto".
- Tamaño: la pérdida en el SL, **comisiones incluidas**, nunca supera `risk_pct` del capital.
  Cantidad redondeada hacia abajo al paso del par; SL/TP redondeados hacia la entrada.

## Velocidad y consumo

| Medida | Valor |
|---|---|
| Análisis de un par | ~0,3 s (4 peticiones en paralelo, 1 sola llamada por dato) |
| Escaneo de 40 pares | ~2,5 s (velas para todos; libro, Jev y Muse solo para los que tienen setup) |
| Muse por llamada | ~190 tokens de entrada, ~30 de salida |

Ahorro de modelos:
- **Muse solo con entrada**: si no hay setup o Jev no confirma, no se llama.
- **Prompt compacto**: el de sistema es fijo (cacheable en el proveedor); el de usuario es
  una línea `clave=valor` sin valores neutros; la respuesta es JSON con claves de una letra.
- **Cachés LRU**: Jev por conjunto de categorías, Muse por (par, vela, dirección).
  Re-analizar la misma vela no gasta.
- **Escanear**: Muse solo revisa las `muse.scan_top_n` mejores.
- `jev.skip_without_signal: true` evita llamar a Jev cuando la estrategia no da setup.

Cada análisis se registra en `logs/analyses.jsonl` con tiempos por capa y tokens.

## Configuración

Todo está en `config.yaml`, una sección por capa: `estrategia`, `datos`, `features`, `riesgo`,
`jev`, `muse` y `ui`. Al arrancar se valida: una clave desconocida, un tipo incorrecto o un riesgo
por encima del 2 % dan error. Las claves de API **nunca** van ahí: irán por variables de entorno
(`TYPESAFE_API_KEY` para Jev, `MODEL_API_KEY` para Muse, en `.env`).

## Estructura

| Módulo | Capa |
|---|---|
| `analizador/data/` | `binance.py` (HTTP, velas, libro, funding, filtros del par, caché) · `snapshot.py` (foto de mercado en paralelo) |
| `analizador/strategy_base.py` | Interfaz común de estrategias (`prepare`, `evaluate_at`, `categories` → `generate_signal`, `extract_categories`) y esquema de señal |
| `analizador/strategies/` | Registro por nombre: `momentum_4h` (PREREGISTRATION.md) |
| `analizador/indicators.py` | Indicadores causales (RSI, ATR, ADX, EMA) |
| `analizador/features.py` | Números → categorías (vocabulario cerrado) |
| `analizador/jev/` | Interfaz, caché y stub. El cliente real irá en `jev/real.py` |
| `analizador/muse/` | Interfaz, prompt compacto, parser, caché y stub. El cliente real irá en `muse/real.py` |
| `analizador/risk.py` | Tamaño y niveles deterministas (Decimal) |
| `analizador/pipeline.py` | `Analyzer.analyze()` y `Analyzer.scan()`: orquesta todas las capas |
| `analizador/card.py` | Contrato de la tarjeta (lo único que ve la UI) |
| `analizador/ui/` | Servidor local (stdlib) + página única |
| `analizador/metrics.py` | Registro JSONL |
| `analizador/telegram_bot.py` | Consultas desde el chat («escaneo» o un par): resumen corto, sin registrar ni gastar |
| `analizador/notify.py` | Avisos de macOS y, opcional, Telegram (`avisos.telegram`; claves `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en `.env`) |
| `analizador/backtest.py` | Backtester (misma estrategia, sin look-ahead, grid search) |
| `analizador/posicionamiento.py` | Archivo de posicionamiento horario (interés abierto, largos/cortos, top traders, taker) de todo el universo en `datos/posicionamiento_1h.parquet`, para un futuro modelo v2. Binance solo guarda ~30 días: el scanner lo actualiza una vez al día (`config.posicionamiento`); a mano, `python -m analizador.posicionamiento` |
| `analizador/config.py`, `paths.py` | Esquema/validación de la config y rutas (un solo sitio para empaquetar) |

### Modelos reales

- **Jev** (TypeSafe, `jev/real.py`): `POST https://api.typesafe.ai/v1/systemone`, una pregunta *choice*
  compra / venta / esperar con las categorías como estado. Clave: `TYPESAFE_API_KEY`.
- **Muse** (Meta Model API, `muse/real.py`): `POST https://api.meta.ai/v1/chat/completions` con
  `muse-spark-1.3`, salida estructurada (esquema estricto), `reasoning_effort: minimal` y caché de
  prefijo. Clave: `MODEL_API_KEY`. Coste estimado en la tarjeta con los precios de config.
- Claves en `.env` (ver `.env.example`). `--real` los activa para la sesión; `jev.mode` / `muse.mode`
  en `config.yaml` los deja fijos. Si Jev falla, la tarjeta dice "esperar" con aviso; si falla Muse,
  sale "sin revisión de contexto".

### Cómo extender

- **Nueva estrategia**: una clase que implemente `Strategy` en `strategies/`, su clase de config en
  `config.py` (con `strategy_name`) y su bloque en `estrategias:` del YAML. Tarjeta, riesgo, Jev,
  Muse y el backtest la usan sin cambios. Se elige con `estrategia_activa` o `--strategy`.
- **Nueva feature**: añadir sus umbrales en `features` (config) y la categoría en el `categories()`
  de la estrategia (o en `build_features` si es común a todas). Sube `features.version`.
- **Otro exchange**: implementar las funciones de `data/binance.py` en un módulo hermano y
  apuntar `snapshot.py` a él.
- **Empaquetar**: cambiar `paths.py` a la carpeta de usuario; la UI no tiene dependencias externas.

## Cartera y diario de posiciones

En la tarjeta, **"La abrí"** registra en un diario local (`diario/posiciones.jsonl`) lo que abres a
mano; el panel **"Mis posiciones"** lo lista y permite cerrarlo con tu precio real (calcula el R).
Con eso, la capa de cartera (`portfolio.py`, reglas en `config.yaml > cartera`, fijadas por principio)
limita cada nueva tarjeta: 1 posición por par, máx. 3 abiertas, máx. 2 en la misma dirección y riesgo
total abierto ≤ 3 % del capital (si no cabe entera, se reduce el tamaño). En el escaneo los huecos se
reparten por probabilidad del modelo. No afecta al forward test.

Efecto medido en el conjunto de prueba del modelo local (`python -m analizador.cartera_bt`, 1 % por
trade, descriptivo):

| Configuración | Trades | Media R | Máx. drawdown | Peor racha | Meses + |
|---|---|---|---|---|---|
| Todas, sin límites | 19.921 | −0,020 | −99,7 % | 71 | 38 % |
| Filtro del modelo | 7.670 | +0,062 | −81,5 % | 46 | 44 % |
| Límites de cartera, sin filtro | 4.992 | −0,020 | −80,6 % | 14 | 49 % |
| **Filtro + límites** | **2.222** | **+0,010** | **−52,6 %** | **12** | **49 %** |

Regenerado el 2026-12-27 con el motor corregido (las cifras anteriores usaban los trades del fallo).

## Tamaño dinámico y límites de pérdida

Con tus operaciones reales del diario (`limits.py`, reglas en `config.yaml > limites`, fijadas por
principio): el tamaño se calcula sobre el capital actual (inicial + PnL realizado); medio tamaño tras
4 pérdidas seguidas o con drawdown ≥ 10 %; pausa de entradas nuevas con drawdown ≥ 20 % o pérdidas
≥ 3 % del capital en 7 días. Perfil por defecto: conservador (0,5 % por trade).

Efecto medido (`python -m analizador.cartera_bt`, filtro del modelo + cartera, capital compuesto;
los retornos totales de un backtest compuesto de 5 años no son creíbles, compara el drawdown):

| Configuración | Trades | Media R | Máx. drawdown | A medio tamaño | Omitidos por pausa |
|---|---|---|---|---|---|
| 1 % por trade | 2.222 | +0,010 | −53,1 % | — | — |
| 0,5 % por trade | 2.222 | +0,010 | −30,9 % | — | — |
| **0,5 % + límites de pérdida** | **1.998** | **+0,013** | **−20,1 %** | 29 % | 224 |

Sin ventaja demostrada, las reglas de riesgo no crean rentabilidad: lo que hacen es acotar el
drawdown (−53 % → −20 %) a cambio de omitir el 10 % de los trades.

## Modo sombra (PREREG_SOMBRA.md)

Con `sombra.enabled: true`, el scanner pide a Jev y Muse **reales** su opinión sobre cada señal
(también las que el modelo descarta) y la guarda en `logs/sombra.jsonl`. No cambian la tarjeta ni
filtran nada. Al parar (300 señales del tercio alto o 2027-04-26) se mide una sola vez si el tercio
alto del modelo (puntuación ≥ 0,5629) tiene ventaja, si los vetos de Muse habrían mejorado el
resultado, si la probabilidad de Jev ordena las señales y si la de Muse (`p`) las ordena.
Desde el 2026-10-26 Muse usa el prompt v4: guía de criterio, razonamiento `medium` y contexto que
el modelo local no tiene (interés abierto 24 h, cuentas largas / cortas, presión agresiva 4 h de
Binance `/futures/data`, y cuántos pares dan señal en la misma dirección).
**Cadena Muse → Jev (H5, prompt 5):** Muse razona y devuelve factores de vocabulario cerrado
(saturación, agotamiento, BTC, flujo); Jev los juzga con una sola pregunta sí/no ligada a la
dirección ("¿objetivo antes que stop?"). Además, cada señal nueva guarda su posicionamiento
(gratis), base de un futuro modelo local v2. Necesita las claves en `.env` y gasta
dinero (céntimos al mes; tope de 30 señales por escaneo).

## Respaldo

Tras cada escaneo, el scanner copia una vez al día `logs/analyses.jsonl` (el forward test),
el diario y los sellos a `respaldos/AAAA-MM-DD/` y conserva 30 días (`config.yaml > respaldo`).
Para protegerte de un fallo del disco, apunta `carpeta` a un disco externo. `./iniciar.sh` lanza
además `caffeinate` mientras viva el scanner, para que el Mac no se duerma y no se pierdan cierres.

## Avisos

El scanner lanza una notificación de macOS cuando hay entradas que pasan todas las capas (están
dentro de su ventana de 1 h) y otra si un escaneo falla (`config.yaml > avisos`). Un fallo puntual de
red ya no detiene el scanner: lo registra y reintenta en el siguiente cierre.

## Guardas de ejecución

Comprueban que lo que vas a operar a mano sigue siendo el trade validado (`execution.py`, reglas en
`config.yaml > ejecucion`, fijadas por principio). La tarjeta dice "no entrar" si el precio se alejó
más de 0,5 ATR de la señal, si la vela de la señal cerró hace más de 60 min (lo validado entra en la
apertura siguiente) o si el spread supera 10 pb. Reduce el tamaño si el libro (20 niveles) no tiene
5 veces tu nocional o si el apalancamiento implícito supera el máximo seguro, y te indica ese máximo
para el exchange (margen aislado): por encima, la liquidación llegaría antes que el stop.

**Consecuencia práctica:** en momentum_4h las entradas solo son operables en la primera hora tras
cada cierre de vela de 4h (00, 04, 08, 12, 16 y 20 h UTC).

## Nivel 1 del árbol v1: modelo local (momentum_4h)

Regresión logística sobre las categorías de momentum + funding + régimen de BTC, validada con
pre-registro (`PREREG_MODELO_LOCAL.md`; cifras de la re-ejecución con el motor corregido): en pares
que no vio, el tercio alto rinde +0,19 R más que el bajo (IC95 [+0,09, +0,29]), en supervivientes y
retirados y en ambas mitades temporales, y está calibrada. En la tarjeta descarta las señales bajo
el corte fijado en entrenamiento: en prueba, las que pasan +0,030 R (IC95 [−0,017, +0,077]) y las
descartadas −0,118 R. Su probabilidad es el titular.
El modelo es un JSON de coeficientes (`modelos/momentum_local_v1.json`, verificado contra la prueba).
Pendiente: forward test en vivo (`analizador.forward`), la única prueba sin sesgos de backtest.

Jev (TypeSafe) se midió con pre-registro (`PREREG_JEV.md`) y NO APORTA: su probabilidad no separa
señales (AUC 0,50) y está inflada ~25 puntos; está desactivado.

**Fallo de datos corregido (2026-10-24):** Binance sirve velas de pares deslistados tras su retirada,
con volumen cero y precio congelado; generaban señales falsas. Los backtests ahora las descartan
(`binance.drop_untradable`). Con datos limpios y el motor corregido, en pares retirados momentum da −0,034 R.

## Historial: estrategia SMC (descartada, sin ventaja demostrada)

Eliminada del código el 2026-11-03. El código retirado (`smc.py`, `strategy.py`, `research.py`,
`rerun_motor.py`) y las salidas `*_motor_con_fallo/`, `*_con_fallo_deslistado/` y
`*_contaminado/` que citan los pre-registros se archivaron en local (no están en este repositorio).

Backtest de 12 meses (oct 2025 – oct 2026), 10 pares prioritarios, 15m, entrada en el open
siguiente, comisión taker 0,05 % + slippage 0,02 % por lado, máx. 2 posiciones. Elección de
parámetros con los primeros 8,5 meses (in-sample) y validación ciega con los 3,5 siguientes.

Expectativa por trade, en R:

| Configuración | Trades (total) | Dentro de muestra | Fuera de muestra |
|---|---|---|---|
| Especificación original | 21.009 | −0,36 | −0,34 |
| + SL mínimo 1 ATR + filtro de costes 0,2 R (config actual) | 3.909 | −0,18 | −0,18 |
| Mejor de 144 variantes en 15m (SL 3 ATR, TP 6 ATR, score 7, timeout 32) | 1.557 | −0,04 | −0,01 |
| Mejor de 96 variantes en 1h / tendencia 4h | 1.112 | −0,12 | −0,07 |
| 3 variantes representativas **sin ningún coste** | 3.331–17.046 | −0,06 a −0,02 | +0,01 a +0,07 |

Conclusión: incluso sin comisiones la expectativa es ≈ 0, es decir, las señales no anticipan la
dirección mejor que el azar con este esquema de SL/TP; los costes la vuelven negativa. Ajustar
parámetros no lo arregla: hace falta cambiar la lógica de entrada (y validarla con el backtest)
antes de operar con estas señales.

### Análisis por componentes (`analizador.research`)

Para cada vela: las categorías que ve Jev y el resultado de entrar largo/corto con SL = TP =
1,5 ATR (sin ventaja ⇒ media ≈ 0 R). Se compara cada condición con la media, dentro y fuera de muestra.

- **15m (12 meses, 343.590 velas)**: ningún componente SMC supera ±0,04 R de ventaja; el coste a
  superar es ~0,22 R. Con comisiones taker, la temporalidad de 15m no es viable con estas señales.
- **4h (24 meses, 41.190 velas)**: el coste baja a ~0,04 R y aparecen condiciones consistentes de
  0,04–0,11 R, sobre todo de *momentum* (RSI en sobrecompra ⇒ continuación alcista). La señal
  actual de la estrategia es negativa para largos. Muestra pequeña (error típico ≈ 0,06 R):
  es una pista que hay que validar con más pares e histórico, no una prueba.

Para repetirlo: `python -m analizador.backtest --months 12 --pairs <pares> --grid`
(SMC calculado una vez por vela y compartido entre variantes, un proceso por par:
~3,5 s por variante con 10 pares × 12 meses).

## Aviso

**Re-ejecución con el motor corregido (2026-10-25, una sola pasada, `analizador.rerun_motor`).**
Mismos pares y misma ventana de datos. Validación de momentum_4h: **NO-GO** (10.904 trades,
−0,0065 R, IC95 [−0,045, +0,031], 18/40 pares positivos; antes GO con +0,068 R). Retirados:
−0,034 R. Modelo local v1: **APORTA** (Δ tercios +0,19 R, IC95 [+0,09, +0,29], positivo en
supervivientes, retirados y ambas mitades); con su corte de entrenamiento, las que pasan dan
+0,030 R (IC95 [−0,017, +0,077]) y las descartadas −0,118 R (IC95 [−0,187, −0,050]). Lectura: el
modelo sabe sobre todo qué NO operar; lo que deja pasar no tiene ventaja demostrada. El modelo en
vivo sigue siendo v1 (lo fija el forward test). Salidas con el fallo en `*_motor_con_fallo/`.

**Fallo del motor de backtest encontrado el 2026-10-25 (corregido).** `run_portfolio`
libera el par si la operación anterior cierra *durante* la vela de entrada de la nueva, algo que
al entrar no se sabe: mira el futuro. Afecta al ~30 % de los trades aceptados y a ellos se debe
casi toda la ventaja medida (validación: +0,24 R esos frente a −0,008 R el resto; pares de
descubrimiento con regla estricta: +0,014 R, ET 0,013). El forward test NO está afectado: resuelve
cada señal por separado. Las tablas de cartera y de límites de arriba ya están regeneradas con el motor corregido.

Software de análisis, no asesoría de inversión. Los modelos están en modo **stub**: sus
probabilidades son reglas fijas de prueba, no predicciones (la tarjeta lo indica). El trading con
apalancamiento puede liquidar tu capital.
