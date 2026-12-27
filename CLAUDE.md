# Analizador de probabilidad de entrada

Herramienta bajo demanda: el usuario elige par + perfil de riesgo, pulsa "Analizar"
y recibe una tarjeta (dirección, probabilidad, entrada, stop, objetivos, tamaño, porqué).
Flujo (`analizador/pipeline.py`): data -> estrategia activa (`estrategia_activa`:
momentum_4h, interfaz en `strategy_base.py`) -> features (categorías) -> Jev (probabilidad)
-> nivel 1: modelo local validado (`ranker.py`, `modelos/momentum_local_v1.json`; filtra el tercio bajo
y da la probabilidad calibrada) -> Muse (contexto/veto, solo si hay entrada) -> risk -> tarjeta.
Jev está desactivado (`jev.enabled: false`): su medición pre-registrada dio NO APORTA.
Pre-registros sellados: Preregistration.md (validación: NO-GO tras corregir el motor de backtest,
re-ejecución única 2026-10-26), PREREG_JEV.md (NO APORTA), PREREG_MODELO_LOCAL.md (APORTA también con
el motor corregido), PREREG_FORWARD.md y PREREG_SOMBRA.md (en curso: no mirar rendimientos).
No repetir ninguno. Modo sombra (`sombra.py`): Jev y Muse reales opinan sin filtrar (gasta dinero).
`momentum_4h` implementa PREREGISTRATION.md: no cambiar su señal tras ver resultados de la validación.
Lo retirado (SMC, `research`, `rerun_motor`, salidas con fallo que citan los pre-registros) está en
`archivo/antes_de_limpieza_2026-11-03.tar.gz`. `trend_window` no se usa pero NO se quita: cambiaría el
hash `momentum_4h@…` de los registros en plena prueba sellada.
Estructura y cómo extender: ver docs/MANUAL.md (el README es la portada de investigación).

## Principios no negociables
1. NUNCA ejecutar órdenes. Ningún import ni llamada a endpoints privados/de trading de un exchange.
2. Todo parámetro vive en `config.yaml` (validado por `analizador/config.py`). Nada de números mágicos.
   `tests/test_config.py` falla si un campo del esquema no está en el YAML.
3. A Jev solo se le pasan categorías nombradas, nunca números crudos (`validate_categories`).
4. Niveles y tamaño los calcula `risk.py` de forma determinista. Muse no sube probabilidades ni toca niveles.
5. Claves de API solo por entorno o `.env` (`TYPESAFE_API_KEY` para Jev, `MODEL_API_KEY` para Muse),
   leídas en `apikeys.py`. Nunca en código, config, logs ni en el chat.
6. Jev (TypeSafe, `jev/real.py`) y Muse (Meta Model API, `muse/real.py`) tienen cliente real, pero la
   config va en `stub` por defecto. Cualquier llamada real gasta dinero: pedir permiso antes.

## Forma de trabajar
- Preguntar ANTES de cualquier cosa que gaste dinero o toque una cuenta real.
- Tests: `python run_tests.py` (sin pytest, sin red). Mantener la estrategia idéntica en vivo y en
  backtest (`evaluate` vs `generate_signal`, testeado).
- Optimizar llamadas a modelos: Muse solo con entrada, prompts compactos, cachés en los clientes.
- Antes de cerrar un cambio, pasar la skill `auditar-principios`.
