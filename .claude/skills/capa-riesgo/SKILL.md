---
name: capa-riesgo
description: Reglas para la capa determinista de riesgo (risk/) que calcula stop-loss, objetivo y tamaño de posición desde el perfil de riesgo. Usar en el paso 4, al añadir un perfil, cambiar la fórmula de niveles o tamaño, o depurar números de la tarjeta.
---

# Capa de riesgo determinista

Funciones puras: mismas entradas -> mismas salidas. Sin red, sin aleatoriedad, sin modelos.
No importa nada de `jev_client` ni `muse_client`.

## Entradas
- `direction`: `compra` | `venta` (si es `esperar`, no se calcula nada y se devuelve vacío).
- `entry_price`: último cierre (o el que defina config).
- `atr` (o la medida de volatilidad elegida), del mismo DataFrame que las features.
- `profile`: de `config.yaml`, p. ej.
  ```yaml
  risk:
    capital: 1000          # en la moneda cotizada (USDT)
    profiles:
      conservador: {risk_pct: 0.5, stop_atr: 2.0, reward_risk: 2.0, max_position_pct: 20}
      moderado:    {risk_pct: 1.0, stop_atr: 1.5, reward_risk: 1.8, max_position_pct: 35}
      agresivo:    {risk_pct: 2.0, stop_atr: 1.2, reward_risk: 1.5, max_position_pct: 50}
    market: {qty_step: 0.00001, price_tick: 0.01, min_notional: 5}
  ```
  Los valores de arriba son ejemplos: el usuario decide los suyos.

## Fórmulas
- Distancia de stop: `d = stop_atr * atr`.
- Compra: `stop = entry - d`, `target = entry + reward_risk * d`. Venta: al revés.
- Riesgo en dinero: `R = capital * risk_pct / 100`.
- Cantidad: `qty = R / d`, después limitada por `max_position_pct` del capital (`qty * entry`).
- Redondeo: `qty` **hacia abajo** a `qty_step`; stop y objetivo a `price_tick` **hacia la entrada**
  (el stop nunca se aleja, así la pérdida real no supera `R`; el objetivo nunca promete más de lo calculado).
- Si `qty * entry < min_notional` o `d <= 0` -> resultado `no_operable` con motivo, nunca un tamaño falso.
- Usa `Decimal` para dinero y precios; convierte a float solo para mostrar.

## Salida
Dataclass inmutable: `stop, target, qty, notional, risk_amount, reward_risk_real, motivo`.
`reward_risk_real` se recalcula tras redondear.

## Tests (obligatorios en este paso)
- Casos fijos calculados a mano para compra y venta en cada perfil.
- Propiedades (`hypothesis`): pérdida en stop `<= R` siempre; compra -> `stop < entry < target`;
  venta -> al revés; `qty` múltiplo de `qty_step`; notional `<= max_position_pct`.
- Bordes: ATR 0, capital diminuto (-> `no_operable`), perfil inexistente (-> error de config).
