---
name: tarjeta-senal
description: Contrato de la tarjeta de resultado y del flujo "Analizar" (ui/ + pipeline + metrics/). Usar en el paso 6, al cambiar qué muestra la tarjeta, al tocar la interfaz o el logging de análisis.
---

# Tarjeta de señal y botón Analizar

## Pipeline (una función, independiente de la UI)
`analyze(symbol, profile, config) -> SignalCard`:
data -> features -> Jev -> Muse -> risk -> card -> log en `metrics/`.
La UI solo llama a `analyze` y pinta el resultado, para poder probar todo sin interfaz.
Ejecútalo fuera del hilo de la UI; muestra "Analizando..." y desactiva el botón mientras corre.

## Contrato `SignalCard` (pydantic, inmutable)
| Campo | Notas |
|-------|-------|
| `direction` | `compra` / `venta` / `esperar` |
| `probability` | % de la dirección mostrada (Jev, tras la revisión de Muse) |
| `entry`, `stop`, `target`, `qty`, `notional`, `risk_amount`, `reward_risk` | de `risk/`; vacíos si `esperar` o `no_operable` |
| `categories` | dict de categorías usado (el "porqué") |
| `context` | régimen + texto de Muse + veredicto (o "sin revisión de contexto") |
| `warnings` | datos obsoletos, Muse caído, no operable... |
| `symbol`, `timeframe`, `profile` | |
| `candle_time`, `generated_at` | UTC; la UI los muestra también en hora local |
| `versions` | app, features, jev model, muse model, prompt, hash de config |

## Presentación
- Dirección grande con color (compra verde, venta rojo, esperar gris) **y** texto, no solo color.
- Pie fijo visible: "Solo análisis. No es una orden ni asesoramiento. La ejecución es manual."
- No hay ningún botón de ejecutar/comprar. Como mucho "Copiar datos" al portapapeles.
- Errores (red, config) se muestran como mensaje claro, nunca como una tarjeta a medias.

## Logging (`metrics/`)
Cada análisis añade una línea JSONL en `metrics/logs/analyses.jsonl` con la tarjeta completa y los
valores crudos de las features. Sirve para medir más tarde la calibración real (comparar la probabilidad
con lo que pasó después). Sin claves ni datos personales.

## UI
Elige un framework empaquetable (ver skill `empaquetar`); pregunta al usuario si tiene preferencia
antes de empezar el paso 6. Selectores rellenados desde `config.yaml` (pares y perfiles).

## Test end-to-end
Con datos de fixture y stubs: `analyze` produce una tarjeta válida para compra, venta y esperar.
