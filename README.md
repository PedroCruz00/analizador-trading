# Analizador de probabilidad de entrada

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-sin%20red%2C%20sin%20pytest-2ea44f)
![Estado](https://img.shields.io/badge/estado-investigaci%C3%B3n-8250df)
![Licencia](https://img.shields.io/badge/licencia-MIT-blue)

Herramienta de análisis para futuros perpetuos de Binance (USDT-M): eliges un par y un perfil de
riesgo, pulsas **Analizar** y recibes una tarjeta con dirección, probabilidad calibrada, entrada,
stop-loss, objetivo, tamaño de posición y el porqué. **Nunca ejecuta órdenes.**

Más que la herramienta, este repositorio documenta **cómo se pone a prueba una idea de trading
sin engañarse**: cada hipótesis se pre-registró y selló con un hash *antes* de ver los datos, se
midió una sola vez y se publica el resultado tal cual, también cuando dice que no.

> [!WARNING]
> **La estrategia no tiene ventaja demostrada** (validación pre-registrada: NO-GO). Esto es un
> proyecto de investigación, no asesoramiento financiero ni un servicio de señales. No lo uses
> para operar con dinero real. El trading con apalancamiento puede liquidar tu capital.

<details>
<summary><b>English summary</b></summary>

A research-grade signal analyzer for Binance USDT-M perpetual futures (Python, stdlib web UI, no
order execution). Every hypothesis was **pre-registered and SHA-256 sealed before looking at test
data**, run exactly once, and reported as-is:

- **Momentum strategy (RSI 4h): NO-GO** — −0.006 R per trade, 95% CI [−0.045, +0.030], n = 10,904.
  An earlier GO (+0.068 R) was traced to a **look-ahead bug in the backtest engine**, fixed,
  documented and re-run once under a renewed seal.
- **LLM zero-shot probability (Jev): DOES NOT ADD VALUE** — AUC 0.504, says 64–91% and is right ~50%.
- **Local logistic model: ADDS VALUE** — top-vs-bottom tercile Δ +0.19 R, CI [+0.09, +0.29], well
  calibrated; it mostly tells you what *not* to trade.
- A blind forward test and a shadow test of the LLMs are running; their results stay hidden until
  their pre-registered stopping rule.

</details>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/preregistros-oscuro.png">
    <img src="docs/img/preregistros-claro.png" alt="Estimación e IC95 de las tres pruebas pre-registradas frente al umbral de +0,05 R" width="820">
  </picture>
</p>

## Contenido

- [Qué hace](#qué-hace)
- [Arquitectura](#arquitectura)
- [La estrategia](#la-estrategia)
- [Método: cómo se evita engañarse](#método-cómo-se-evita-engañarse)
- [Resultados](#resultados)
- [Dos fallos encontrados y cómo se trataron](#dos-fallos-encontrados-y-cómo-se-trataron)
- [Pruebas en curso](#pruebas-en-curso)
- [Probarlo](#probarlo)
- [Limitaciones y próximos pasos](#limitaciones-y-próximos-pasos)

## Qué hace

Cada análisis pasa por capas independientes y termina en una tarjeta. La tarjeta dice "esperar"
con su motivo cuando no hay entrada (lo normal: la estrategia da señal en ~1 de cada 65 análisis),
y siempre muestra el aviso del estado de la validación.

<p align="center">
  <img src="docs/img/ui-tarjeta.png" alt="Tarjeta de análisis: dirección, probabilidad del modelo local, niveles, tamaño por perfil y comprobaciones de cada capa" width="760">
</p>

- **Escaneo** del universo (80 pares en ~5 s) con el porqué de cada descarte.
- **Riesgo determinista**: el tamaño hace que la pérdida en el stop, comisiones incluidas, nunca
  supere el % de riesgo del perfil; cantidades redondeadas a las reglas del par.
- **Capas de protección**: límites de cartera (1 por par, 3 abiertas, 2 por dirección, 3 % de
  riesgo total), límites de pérdida (medio tamaño tras rachas, pausa con drawdown), guardas de
  ejecución (deriva del precio, spread, profundidad del libro, ventana de 60 min tras el cierre).
- **Diario manual** ("La abrí"), avisos de macOS y Telegram, respaldo diario. Interfaz web local
  sin dependencias (librería estándar de Python).

<details>
<summary>Ver la interfaz completa</summary>
<p align="center"><img src="docs/img/ui-completa.png" alt="Interfaz completa: señales de la última vela, análisis, tarjeta, escaneo y posiciones" width="820"></p>
</details>

## Arquitectura

```mermaid
flowchart LR
    A["Datos públicos de Binance<br/>velas 4h · libro · funding<br/>(en paralelo)"] --> B["Estrategia activa<br/>momentum_4h<br/>setup y niveles"]
    B --> C["Features → categorías<br/>vocabulario cerrado,<br/>sin números crudos"]
    C --> D["Modelo local v1<br/>logística calibrada:<br/>filtra el tercio bajo"]
    D --> E["Muse / Jev (LLM)<br/>opcionales · solo opinan,<br/>nunca suben probabilidades"]
    E --> F["Cartera · límites ·<br/>guardas de ejecución"]
    F --> G["Riesgo determinista<br/>tamaño y redondeo<br/>(Decimal)"]
    G --> H(["Tarjeta → decides tú"])
```

Principios no negociables, comprobados por tests y por una auditoría antes de cada cambio:

1. **Nunca ejecutar órdenes**: ningún endpoint privado ni de trading.
2. **Todo parámetro en [`config.yaml`](config.yaml)**, validado al arrancar; un test falla si el
   esquema tiene un campo que el YAML no documenta.
3. **A los LLM solo categorías con nombre**, nunca números crudos (limita alucinaciones y fugas).
4. **Niveles y tamaño solo los calcula [`risk.py`](analizador/risk.py)**, de forma determinista.
5. **Claves solo por entorno** (`.env`), nunca en código, config ni logs.
6. **Modelos de pago en `stub` por defecto**: nada gasta dinero sin activarlo a propósito.

La estrategia es idéntica en vivo y en backtest (`generate_signal` frente a `evaluate`, con test de
paridad), y hay tests específicos de que el backtest no mira el futuro.

## La estrategia

`momentum_4h` ([definición sellada](Preregistration.md)): continuación tras un RSI extremo.

| Elemento | Valor fijado |
|---|---|
| Señal | `RSI(14, 4h) ≥ 70` → compra · `RSI(14, 4h) ≤ 30` → venta |
| Salida | stop y objetivo a 1,5 × ATR(14) (R simétrico); máximo 12 velas (2 días) |
| Entrada | apertura de la vela siguiente; operable solo en la hora tras cada cierre de 4h |
| Costes | taker 0,05 % + slippage 0,02 % por lado |

**Por qué 4h.** Las comisiones son un % del nocional y el stop es un múltiplo del ATR: cuanto más
corta la vela, más estrecho el stop y más pesan los costes medidos en R. En BTC y ETH, por debajo
de 4h el coste de ida y vuelta (0,09–0,34 R) supera cualquier ventaja realista:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/costes-oscuro.png">
    <img src="docs/img/costes-claro.png" alt="Coste de ida y vuelta en R por temporalidad para BTCUSDT y ETHUSDT" width="760">
  </picture>
</p>

La idea vino de una fase de descubrimiento en 10 pares (24 meses): con RSI en sobrecompra el precio
tendía a seguir subiendo (+0,06 R), pero con un error típico del mismo tamaño. **No concluyente**:
por eso se validó en datos nuevos. Antes se había descartado otra estrategia (SMC, 15m) cuya mejor
variante de 144 seguía en ≈ 0 R incluso sin costes ([detalle](docs/MANUAL.md#historial-estrategia-smc-descartada-sin-ventaja-demostrada)).

## Método: cómo se evita engañarse

| Riesgo | Cómo se controla |
|---|---|
| Ajustar criterios después de ver los resultados | **Pre-registro**: hipótesis, datos, criterios y decisión escritos antes ([5 documentos](#documentos-pre-registrados)). |
| Retocar el documento sin que se note | **Sellado**: `python -m analizador.prereg sellar` guarda su SHA-256 con fecha en [`prereg_sellos.jsonl`](prereg_sellos.jsonl) (14 sellos); `verificar` detecta cualquier cambio. |
| Sobreajuste a los pares del descubrimiento | **Partición por pares**: la validación usa 40 pares nuevos; los 10 del descubrimiento quedan "quemados". |
| Probar muchas variantes hasta que una salga | **Una sola combinación** (RSI 70 / 1,5 ATR) y **una sola pasada**. |
| Intervalos demasiado optimistas | **Bootstrap por bloques temporales**: las señales simultáneas se correlacionan; un IC ingenuo sería estrecho. |
| Sesgo de supervivencia | Medición aparte en **96 pares retirados** de Binance. |
| Que la ventaja dependa de un periodo | Criterio exigido **en ambas mitades** temporales. |
| Re-ejecutar hasta obtener otro resultado | Si aparece un fallo, se corrige con un criterio objetivo, se documenta en el registro de cambios, se **re-sella** y se re-ejecuta **una vez**. |

## Resultados

Todos los resultados están en el repo, con los trades de cada prueba para poder verificarlos.

| Prueba | Pregunta | Criterio fijado antes | Resultado | Veredicto |
|---|---|---|---|---|
| [Validación](Preregistration.md) · [datos](validation_out/) | ¿La señal gana neta de costes en pares nuevos? | media ≥ +0,05 R, IC95 > 0, ≥ 60 % de pares positivos, ambas mitades | **−0,006 R** · IC95 [−0,045, +0,030] · n = 10.904 · 18/40 pares positivos | **NO-GO** |
| Robustez · [datos](robustness_out/) | ¿Y en pares retirados? | los mismos | **−0,034 R** · IC95 [−0,075, +0,004] · n = 18.206 · 33/96 | NO-GO |
| [Jev](PREREG_JEV.md) · [datos](jev_eval_out/) | ¿La probabilidad de un LLM zero-shot ordena las señales? | Δ tercio alto − bajo ≥ +0,05 R, IC95 > 0, en supervivientes y retirados | **Δ −0,006 R** · IC95 [−0,086, +0,071] · AUC 0,504 · n = 5.000 | **NO APORTA** |
| [Modelo local v1](PREREG_MODELO_LOCAL.md) · [datos](local_model_out/) | ¿Una logística sobre las categorías ordena las señales? | el mismo que Jev + ambas mitades | **Δ +0,194 R** · IC95 [+0,092, +0,295] · AUC 0,554 · n = 19.921 | **APORTA** |

**Lectura honesta del modelo local.** Separa de verdad (positivo en supervivientes, retirados y en
las dos mitades) y está calibrado, pero sobre todo sabe **qué no operar**: con su corte de
entrenamiento, lo que descarta pierde −0,118 R (IC95 [−0,187, −0,050]) y lo que deja pasar queda en
+0,030 R (IC95 [−0,017, +0,077]), indistinguible de cero. Por eso está integrado como filtro y
como titular de probabilidad, pero no convierte la estrategia en rentable.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/calibracion-oscuro.png">
    <img src="docs/img/calibracion-claro.png" alt="Diagrama de fiabilidad: el modelo local sigue la diagonal; Jev predice 64-91 % y acierta cerca del 50 %" width="760">
  </picture>
</p>

**El LLM sonaba seguro y no sabía.** Jev daba probabilidades altas y variadas (48 valores
distintos), pero su acierto es plano en ~50 % en todos los deciles y su Brier (0,326) es peor que
predecir siempre la tasa base (0,250). Una regresión logística de 44 coeficientes sobre 12
categorías, en cambio, está calibrada. Es
la razón de un principio del diseño: los LLM pueden opinar, nunca subir una probabilidad.

**Qué hacen las reglas de riesgo sin ventaja** (descriptivo, conjunto de prueba del modelo, 1 %
por trade; [`cartera_bt`](analizador/cartera_bt.py)):

| Configuración | Trades | Media R | Máx. drawdown |
|---|---|---|---|
| Todas las señales, sin límites | 19.921 | −0,020 | −99,7 % |
| Filtro del modelo + límites de cartera | 2.222 | +0,010 | −52,6 % |
| … con 0,5 % por trade + límites de pérdida | 1.998 | +0,013 | **−20,1 %** |

Las reglas no crean rentabilidad; acotan el daño. Un sistema sin ventaja con buena gestión del
riesgo sigue sin ventaja, pero tarda mucho más en arruinarte.

## Dos fallos encontrados y cómo se trataron

**1. El motor de backtest miraba el futuro.** La primera validación dio **GO** (+0,068 R, IC95
[+0,029, +0,106]). Revisando el código después apareció el fallo: `run_portfolio` liberaba un par
si la operación anterior cerraba *durante* la vela de entrada de la nueva, algo que al entrar no se
puede saber. El 31 % de los trades entraba así, y de ellos salía casi toda la ventaja:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/fallo-motor-oscuro.png">
    <img src="docs/img/fallo-motor-claro.png" alt="R medio de los trades afectados por el fallo (+0,236) frente al resto (-0,008)" width="760">
  </picture>
</p>

La corrección es objetiva (el par sigue ocupado hasta que la vela de salida haya cerrado antes de
la entrada), no depende del resultado y tiene test. Se documentó en el [registro de cambios del
pre-registro](Preregistration.md#registro-de-cambios-posteriores-al-pre-registro) **antes** de
re-ejecutar, se re-selló y se re-ejecutó una sola vez con los mismos pares y la misma ventana:
**NO-GO**. El GO anterior era un artefacto del motor.

**2. Velas fantasma de pares deslistados.** Binance sigue sirviendo velas de pares retirados con
volumen cero y precio congelado: RSI 100, ATR → 0 y señales falsas. Contaminaban el 4,8 % de los
trades de retirados y 118 casos de la medición de Jev. Corregido con `binance.drop_untradable`,
aplicado en todos los backtests, y documentado en cada pre-registro afectado.

## Pruebas en curso

| Prueba | Qué mide | Parada (lo primero que ocurra) |
|---|---|---|
| [Forward test](PREREG_FORWARD.md) | El modelo local en vivo: ¿las señales que pasan ganan ≥ +0,05 R con IC95 > 0 y más que las descartadas? | 400 señales resueltas que pasan o 84 días desde el sello (enero de 2027) |
| [Modo sombra](PREREG_SOMBRA.md) | Jev y Muse reales opinan sobre cada señal sin filtrar: ¿sus vetos, probabilidades o razonamiento encadenado (Muse → Jev) habrían mejorado el resultado? Cinco hipótesis. | 300 señales del tercio alto o 2027-04-26 |

**Están ciegas por diseño**: hasta la parada solo se miran recuentos, y sus registros no se publican
en este repositorio, porque permitirían calcular los rendimientos antes de tiempo e invalidar las
pruebas.

## Probarlo

No hace falta ninguna clave: análisis, escaneo, backtest y tests usan datos públicos de Binance.

```bash
git clone <este-repo> && cd <este-repo>
./iniciar.sh app          # crea el entorno, instala lo que falte y abre la interfaz (127.0.0.1:8765)
./iniciar.sh tests        # batería completa, sin red
```

O a mano (Python 3.9+):

```bash
pip install -r requirements.txt
python run_tests.py                                  # tests, sin red ni pytest
python -m analizador                                 # interfaz web local
python -m analizador.scanner --once                  # escaneo del universo por consola
python -m analizador.backtest --months 6 --pairs BTCUSDT ETHUSDT
python -m analizador.prereg verificar --archivo PREREG_FORWARD.md   # comprueba un sello
python docs/graficos.py                              # regenera los gráficos de este README
```

- Las claves opcionales (Jev, Muse, Telegram) van en `.env`: ver [`.env.example`](.env.example).
- Los ajustes de tu máquina van en un `config.local.yaml` (no versionado), que se aplica encima de
  `config.yaml` y no puede tocar la estrategia, para no cambiar el hash de las pruebas.
- El scanner en segundo plano (`./iniciar.sh`) escanea al cierre de cada vela de 4h y avisa.

Uso detallado, configuración por capa, estructura de módulos y cómo extender: **[docs/MANUAL.md](docs/MANUAL.md)**.

### Estructura

| Ruta | Contenido |
|---|---|
| [`analizador/`](analizador/) | Datos, estrategia, features, modelo local, LLM (stub y real), riesgo, cartera, pipeline, UI, scanner, backtest, validación, forward, sombra |
| [`tests/`](tests/) | 26 módulos: principios, paridad vivo/backtest, sin look-ahead, riesgo, UI, pre-registros… |
| `*_out/` | Resultados cerrados de cada prueba, con sus trades |
| [`modelos/`](modelos/) | Modelo local v1 exportado a JSON (coeficientes verificados contra la prueba) |
| `PREREG*.md`, [`Preregistration.md`](Preregistration.md) | Los pre-registros, con su registro de cambios |
| [`docs/`](docs/) | Manual, gráficos y el script que los genera |
| [`.claude/`](.claude/) | Agentes y skills con los que se desarrolla el proyecto (orquestador, revisor, guardián de pre-registros…) |

### Documentos pre-registrados

[`Preregistration.md`](Preregistration.md) (validación) · [`PREREG_JEV.md`](PREREG_JEV.md) ·
[`PREREG_MODELO_LOCAL.md`](PREREG_MODELO_LOCAL.md) · [`PREREG_FORWARD.md`](PREREG_FORWARD.md) ·
[`PREREG_SOMBRA.md`](PREREG_SOMBRA.md). Los sellos son locales (SHA-256 con fecha): este
repositorio se publicó después, así que las fechas de commit no prueban el orden; la prueba es la
coherencia entre cada documento, su hash y los resultados.

## Limitaciones y próximos pasos

**Limitaciones**

- Todo lo validado es backtest; el forward test es la única prueba sin sus sesgos y aún no ha terminado.
- Señales muy correlacionadas: cuando muchos pares dan señal a la vez, en la práctica es una sola apuesta.
- El precio de entrada manual puede diferir de la apertura de la vela siguiente.
- Solo Binance; el histórico de posicionamiento que publica es de ~30 días.

**Próximos pasos**

1. **Veredicto del forward test** (enero de 2027) y, después, de la sombra: deciden si el modelo
   local merece filtrar en vivo y si algún LLM aporta algo.
2. **Modelo local v2** con datos de posicionamiento (interés abierto, largos/cortos, flujo
   agresivo): se archivan cada hora para todo el universo desde el 2026-10-15, porque Binance solo
   guarda ~30 días. Con meses de datos, nuevo pre-registro.
3. **Reducir costes** con órdenes límite (maker): en 4h los costes son ~0,04–0,08 R, del mismo
   orden que cualquier ventaja realista.
4. **Plan B** previsto en el pre-registro tras el NO-GO: pasar de "señal de entrada" a
   "analizador de contexto" que ayude a no operar en malas condiciones, que es justo lo que el
   modelo local hace bien.

## Licencia y aviso

[MIT](LICENSE). Software de análisis con fines de investigación y educativos. **No es
asesoramiento financiero**, no ejecuta órdenes y la estrategia no tiene ventaja demostrada. Usarlo
para operar es responsabilidad exclusiva de quien lo haga.
