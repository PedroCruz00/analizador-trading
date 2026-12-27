---
name: cliente-ia
description: Diseño de los clientes intercambiables jev_client (probabilidad de entrada) y muse_client (contexto y revisión), con stub y real. Usar en el paso 5, al tocar la interfaz de Jev o Muse, al diseñar el prompt de Muse, o cuando llegue el momento de conectar las APIs reales.
---

# Clientes Jev y Muse

## Interfaz común (`typing.Protocol`)
```python
class JevClient(Protocol):
    def decide(self, categories: dict[str, str]) -> JevDecision: ...
# JevDecision: probs {compra, venta, esperar} que suman 1, model_version, raw (para logs)

class MuseClient(Protocol):
    def review(self, categories, decision: JevDecision, market_meta) -> MuseReview: ...
# MuseReview: regimen, contexto (texto corto), veredicto {confirma, rebaja, veta}, motivos, model_version
```
Fábrica `make_jev(config)` / `make_muse(config)` según `mode: stub | real`. El resto del código
solo conoce el Protocol.

## Stubs
- **Deterministas**: la misma entrada da la misma salida (p. ej. reglas simples sobre categorías o
  hash de las categorías como semilla). Así los tests y la UI son reproducibles.
- `model_version: "stub-<n>"`, que se ve en la tarjeta para que nunca se confunda con un modelo real.
- El stub de Jev valida que todos los valores son strings del vocabulario: si recibe un número, error.

## Reglas de combinación (en el pipeline, no en los clientes)
- La dirección es la clase de mayor probabilidad si supera `jev.min_prob` (config); si no, `esperar`.
- Muse **no sube** la probabilidad ni cambia stop/objetivo/tamaño. Solo puede: confirmar,
  rebajar (p. ej. multiplicador de config) o vetar (-> `esperar`). Queda registrado qué hizo y por qué.
- Si Muse falla o tarda más de `muse.timeout_s`, la tarjeta sale igual con la marca "sin revisión de contexto".

## Prompt de Muse (cuando sea real)
- Salida estructurada (JSON con esquema) y validada; si no valida -> tratar como fallo.
- Darle categorías, la decisión de Jev y metadatos (par, hora). Pedirle régimen y riesgos de noticias,
  con instrucción explícita de no inventar noticias si no tiene fuente.
- Versiona el prompt (`muse.prompt_version`) y regístralo en cada análisis.

## Conectar las APIs reales (solo tras el paso 6 aprobado)
1. **Pregunta al usuario** antes: coste por llamada, cuenta que se usará, límite de gasto.
2. Pide/lee la documentación oficial de Jev y de Muse; no supongas endpoints ni formatos.
3. Claves solo por entorno (`JEV_API_KEY`, `MUSE_API_KEY`), leídas en la fábrica; error claro si faltan.
4. Timeout, reintentos limitados, y nunca loguear cabeceras ni claves.
5. Tests del cliente real con respuestas grabadas (sin red). Una sola prueba en vivo, con permiso.
