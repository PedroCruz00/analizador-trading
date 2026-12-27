---
name: auditar-principios
description: Revisa el código del analizador contra los 6 principios no negociables (sin órdenes, todo en config, categorías a Jev, riesgo determinista, claves por entorno, stub primero). Usar antes de cerrar cualquier paso, antes de un commit, o cuando el usuario pida revisar/auditar.
---

# Auditoría de principios

Ejecuta cada comprobación. Informa con una tabla: principio, ✅/❌, evidencia (`archivo:línea`).
Un ❌ bloquea cerrar el paso: arréglalo o explícale al usuario por qué es un falso positivo.

## 1. Nunca ejecutar órdenes
```bash
grep -rnE "create_order|create_market|create_limit|cancel_order|fetch_balance|private_|withdraw|set_leverage|apiKey|secret" --include=*.py . | grep -v tests/
```
Debe salir vacío. Los clientes de exchange se crean sin credenciales. Ningún botón ni función de la UI
se llama "comprar", "ejecutar", "enviar orden".

## 2. Todo parámetro en config.yaml
- Busca literales numéricos sospechosos en `features/`, `risk/`, `jev_client/`, `backtest/`:
  `grep -rnE "[^a-zA-Z_][0-9]+\.?[0-9]*" features risk jev_client backtest --include=*.py`
  y revisa a mano: 0, 1, 100 para porcentajes y los índices son aceptables; umbrales, periodos, multiplicadores no.
- Pares, temporalidades y perfiles de riesgo no aparecen como strings en el código (salvo tests y defaults del esquema).
- Todo campo nuevo de config está en el esquema pydantic y documentado en `config.yaml`.

## 3. Categorías a Jev
- La firma del cliente Jev acepta `dict[str, str]` (o un modelo de categorías) y no floats.
- Comprueba que el esquema rechaza números: debe existir un test que pase un float y espere error.

## 4. Riesgo determinista
- `risk/` no importa nada de `jev_client`, `muse_client`, ni librerías de red/LLM.
- Stop, objetivo y tamaño de la tarjeta vienen solo de `risk/`. Muse puede comentar, nunca sobrescribir números.

## 5. Claves por entorno
```bash
grep -rnEi "(api[_-]?key|token|secret)\s*[:=]\s*['\"][^'\"]{8,}" . --include=*.py --include=*.yaml --include=*.toml
```
Vacío. `.env` en `.gitignore`; `.env.example` sin valores reales. Los logs no imprimen cabeceras ni claves.

## 6. Stub primero
- Config tiene `jev.mode` / `muse.mode` con `stub` por defecto.
- Si existe un cliente real: verifica que el paso 6 está aprobado en `HITO.md` y que el usuario dio permiso.
