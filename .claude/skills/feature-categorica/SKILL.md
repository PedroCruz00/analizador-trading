---
name: feature-categorica
description: Cómo crear o cambiar una feature que convierte números de mercado en categorías nombradas para Jev (features/). Usar en el paso 3, al añadir un indicador nuevo, ajustar umbrales o revisar qué recibe Jev.
---

# Feature categórica

Jev solo ve categorías con nombre. Cada feature es: número crudo -> categoría de un vocabulario cerrado.

## Receta
1. **Cálculo crudo** (función pura sobre el DataFrame de velas cerradas): p. ej. RSI, pendiente de EMA,
   ATR relativo al precio, volumen relativo a su media, distancia a máximos/mínimos recientes.
   Periodos en config.
2. **Normaliza** para que los umbrales sirvan en cualquier par y precio: ratios, % o percentil
   dentro de una ventana móvil (sin usar datos futuros). Evita umbrales en unidades de precio.
3. **Categoriza** con umbrales de `config.yaml`:
   ```yaml
   features:
     rsi:
       period: 14
       bins: [30, 45, 55, 70]
       labels: [sobreventa, debil, neutral, fuerte, sobrecompra]
   ```
   `len(labels) == len(bins) + 1`, bins crecientes: valídalo en el esquema pydantic.
   Bordes semiabiertos `[a, b)`, documentado y testeado.
4. **Registra** la feature en un registro (dict nombre -> función) para que el pipeline, el backtest
   y la tarjeta la usen sin cambios de código.

## Vocabulario
- Etiquetas en minúsculas, `snake_case`, en español y con significado (`tendencia_alcista_fuerte`, no `bin_3`).
- Si no hay suficientes velas para calcular -> categoría `sin_datos`, nunca un valor inventado.
- Cambiar etiquetas o umbrales cambia lo que aprende Jev: sube `features.version` en config;
  la versión va en la tarjeta y en los logs.

## Salida
`dict[str, str]`, más los valores crudos por separado (solo para logging/tarjeta, **nunca** para Jev).

## Tests obligatorios
- Valor justo en cada borde de bin cae en la categoría esperada.
- `sin_datos` con historial corto.
- Sin lookahead: calcular sobre `df[:t]` da lo mismo que sobre `df` completo y recortar en `t`.
