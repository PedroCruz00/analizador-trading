"""Configuración: esquema (dataclasses), valores por defecto y carga validada del YAML.

`AppConfig` agrupa una dataclass por capa del flujo. Cada estrategia tiene su clase
de config (base común + parámetros propios); `estrategia_activa` elige cuál usan el
pipeline, el scanner y el backtester.

Los valores por defecto de la dataclass son los de la especificación; `AppConfig()`
los usa tal cual y sirve para los tests, que no deben depender de lo que el usuario
edite en el YAML.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import typing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import ClassVar, Dict, List, Optional

import yaml

from . import paths

VALID_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")


class ConfigError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Estrategias. Base común (timeframes, universo, backtest) + una clase por estrategia.
# --------------------------------------------------------------------------- #
@dataclass
class BaseStrategyConfig:
    """Campos que usan el backtester, el pipeline y los datos con cualquier estrategia.

    En el YAML: `estrategia_comun` aporta los valores compartidos y cada bloque de
    `estrategias.<nombre>` puede sobrescribirlos. Las subsecciones son organización.
    """
    _flat_sections = True
    strategy_name: ClassVar[str] = ""

    # --- Timeframes / ventanas ---
    signal_tf: str = "15m"
    trend_tf: str = "1h"
    signal_window: int = 200        # velas del TF de señal que necesita la estrategia
    trend_window: int = 60          # velas del TF de tendencia

    # --- RR mínimo (también lo usa el backtester al re-anclar en el open de t+1) ---
    min_rr: float = 1.3

    # --- Universo ---
    min_volume_24h_usdt: float = 10_000_000.0
    # Pares prioritarios: siempre pasan el filtro de universo (aunque no cumplan volumen).
    priority_pairs: List[str] = field(default_factory=lambda: [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
        "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT",
    ])
    # Substrings que excluyen un símbolo del universo (tokens apalancados, etc.)
    exclude_substrings: List[str] = field(default_factory=lambda: [
        "UP", "DOWN", "BULL", "BEAR", "HALF", "HEDGE",
    ])

    # --- Gestión de riesgo / backtest ---
    risk_per_trade: float = 0.01    # 1% del equity (1-2% recomendado)
    max_concurrent: int = 2
    max_per_symbol: int = 1
    initial_equity: float = 10_000.0
    max_leverage: float = 5.0       # tope de nocional / equity, como el perfil en vivo

    # --- Simulación ---
    # exit_mode: "tp1" (todo en TP1) o "scaled" (50% TP1 + BE + resto TP2)
    exit_mode: str = "tp1"
    timeout_bars: int = 8           # 8 velas de 15m = 2h
    commission_per_side: float = 0.0005   # 0.05% taker
    slippage_per_side: float = 0.0002     # 0.02%
    apply_funding: bool = False
    funding_rate_8h: float = 0.0001
    recheck_rr_on_entry: bool = True

    # --- Validación ---
    oos_fraction: float = 0.30      # split in-sample / out-of-sample

    def fee_per_side(self) -> float:
        return self.commission_per_side + self.slippage_per_side

    def copy_with(self, **kwargs):
        return replace(self, **kwargs)

    def _base_errors(self) -> List[str]:
        errors = []
        for name in ("signal_tf", "trend_tf"):
            if getattr(self, name) not in VALID_INTERVALS:
                errors.append(f"{name} debe ser uno de {VALID_INTERVALS}")
        if self.exit_mode not in ("tp1", "scaled"):
            errors.append("exit_mode debe ser 'tp1' o 'scaled'")
        if not 0 < self.risk_per_trade <= 0.02:
            errors.append("risk_per_trade debe estar en (0, 0.02]: la regla es <=2% por trade")
        if not 0 < self.oos_fraction < 1:
            errors.append("oos_fraction debe estar entre 0 y 1")
        if not self.min_rr > 0 or self.max_leverage <= 0:
            errors.append("min_rr y max_leverage deben ser > 0")
        if self.timeout_bars < 1 or self.max_concurrent < 1 or self.signal_window < 2:
            errors.append("timeout_bars, max_concurrent >= 1 y signal_window >= 2")
        return errors

    def validate(self):
        _raise_if(self._base_errors(), self.strategy_name or "estrategia")
        return self


@dataclass
class MomentumConfig(BaseStrategyConfig):
    """momentum_4h: continuación por RSI en 4h. Definida en PREREGISTRATION.md:
    LONG si RSI >= rsi_threshold, SHORT si RSI <= 100 - rsi_threshold; SL = TP =
    k_atr * ATR; timeout 12 velas; entrada en el open de t+1. Sin filtros extra."""
    strategy_name: ClassVar[str] = "momentum_4h"

    signal_tf: str = "4h"
    trend_tf: str = "4h"
    signal_window: int = 50         # historial mínimo antes de evaluar (calentamiento)
    trend_window: int = 50
    min_rr: float = 1.0             # SL y TP simétricos: RR = 1
    timeout_bars: int = 12
    recheck_rr_on_entry: bool = False

    # --- Señal (bloqueada por el pre-registro) ---
    rsi_period: int = 14
    rsi_threshold: float = 70.0
    atr_period: int = 14
    k_atr: float = 1.5

    # --- Solo para categorías de Jev/Muse (NO intervienen en la señal del pre-registro) ---
    trend_ema_period: int = 21
    adx_period: int = 14
    volume_avg_period: int = 20
    impulse_short_bars: int = 6     # 6 velas de 4h = 24 h
    impulse_long_bars: int = 42     # 42 velas de 4h = 7 días
    volatility_bins: "Bins" = field(default_factory=lambda: Bins(   # ATR en % del precio
        [2.0, 4.0, 7.0], ["baja", "media", "alta", "extrema"]))
    adx_bins: "Bins" = field(default_factory=lambda: Bins(
        [20.0, 30.0, 45.0], ["debil", "moderada", "fuerte", "muy_fuerte"]))
    volume_bins: "Bins" = field(default_factory=lambda: Bins(       # volumen / su media
        [0.7, 1.3, 2.5], ["bajo", "normal", "alto", "muy_alto"]))
    extension_bins: "Bins" = field(default_factory=lambda: Bins(    # (precio - EMA) / ATR
        [-3.0, -1.5, 1.5, 3.0], ["muy_por_debajo", "por_debajo", "cerca", "por_encima", "muy_por_encima"]))
    impulse_short_bins: "Bins" = field(default_factory=lambda: Bins(  # variación 24 h / ATR
        [-3.0, -1.0, 1.0, 3.0], ["caida_fuerte", "caida", "plano", "subida", "subida_fuerte"]))
    impulse_long_bins: "Bins" = field(default_factory=lambda: Bins(   # variación 7 días en %
        [-20.0, -7.0, 7.0, 20.0], ["caida_fuerte", "caida", "plano", "subida", "subida_fuerte"]))

    def validate(self) -> "MomentumConfig":
        errors = self._base_errors()
        if not 50 < self.rsi_threshold < 100:
            errors.append("rsi_threshold debe estar entre 50 y 100")
        if not self.k_atr > 0:
            errors.append("k_atr debe ser > 0")
        if self.exit_mode != "tp1":
            errors.append("momentum_4h usa SL/TP simétricos: exit_mode debe ser 'tp1'")
        _raise_if(errors, self.strategy_name)
        return self


# Nombre -> clase de config. El registro de implementaciones (strategies/) usa las mismas claves.
STRATEGY_CONFIGS: Dict[str, type] = {c.strategy_name: c for c in (MomentumConfig,)}
DEFAULT_STRATEGY = MomentumConfig.strategy_name


# --------------------------------------------------------------------------- #
# Datos en vivo
# --------------------------------------------------------------------------- #
@dataclass
class DataConfig:
    timeout_s: float = 10.0
    retries: int = 3
    # Velas por petición en vivo. <500 pesa 2 en Binance (500+ pesa 5); cubre la
    # ventana de 200 velas más el calentamiento de EMAs/ADX.
    live_signal_candles: int = 499
    live_trend_candles: int = 99
    depth_limit: int = 20           # niveles del order book para la presión del libro
    exchange_info_ttl_h: float = 24.0
    max_stale_bars: int = 2         # velas de retraso tolerables antes de "datos obsoletos"
    scan_workers: int = 8
    scan_universe_limit: int = 40
    # Scanner continuo: margen tras el cierre, espera por tramos con el reloj de pared (en
    # macOS el sleep no avanza con el Mac en reposo) y reintentos cortos si falla la red
    scan_close_margin_s: float = 5.0
    scan_wait_chunk_s: float = 30.0
    scan_retry_s: float = 60.0
    scan_retry_max: int = 5

    def validate(self) -> "DataConfig":
        errors = []
        if self.depth_limit not in (5, 10, 20, 50, 100, 500, 1000):
            errors.append("depth_limit debe ser 5, 10, 20, 50, 100, 500 o 1000 (Binance)")
        if self.live_signal_candles > 1500 or self.live_trend_candles > 1500:
            errors.append("live_*_candles no puede superar 1500")
        if self.scan_workers < 1 or self.retries < 1:
            errors.append("scan_workers y retries deben ser >= 1")
        if min(self.scan_close_margin_s, self.scan_wait_chunk_s, self.scan_retry_s) <= 0 \
                or self.scan_retry_max < 0:
            errors.append("scan_close_margin_s, scan_wait_chunk_s y scan_retry_s > 0; scan_retry_max >= 0")
        _raise_if(errors, "datos")
        return self


# --------------------------------------------------------------------------- #
# Features -> categorías
# --------------------------------------------------------------------------- #
@dataclass
class Bins:
    """Umbrales crecientes y etiquetas: len(labels) == len(edges) + 1, tramos [a, b)."""
    edges: List[float] = field(default_factory=list)
    labels: List[str] = field(default_factory=list)

    def validate(self) -> "Bins":
        errors = []
        if len(self.labels) != len(self.edges) + 1:
            errors.append("labels debe tener una etiqueta más que edges")
        if any(b <= a for a, b in zip(self.edges, self.edges[1:])):
            errors.append("edges debe ser estrictamente creciente")
        _raise_if(errors, "bins")
        return self


def _bins(edges, labels):
    return field(default_factory=lambda: Bins(list(edges), list(labels)))


@dataclass
class FeaturesConfig:
    version: str = "2"              # súbela al cambiar umbrales o etiquetas
    spread_bps: Bins = _bins([1.0, 5.0], ["estrecho", "normal", "amplio"])
    presion_libro: Bins = _bins([-0.3, -0.1, 0.1, 0.3],
                                ["venta_fuerte", "venta", "equilibrio", "compra", "compra_fuerte"])
    funding_pct: Bins = _bins([-0.01, 0.01, 0.03], ["negativo", "neutral", "positivo", "extremo"])
    # Posicionamiento (solo contexto de Muse en el modo sombra, prompt v4; no lo ve Jev)
    oi_24h_pct: Bins = _bins([-10, -3, 3, 10], ["cae_fuerte", "cae", "estable", "sube", "sube_fuerte"])
    largos_cortos: Bins = _bins([0.9, 1.3, 2.0, 3.0], ["cortos_dominan", "equilibrado", "mas_largos",
                                                       "largos_cargados", "largos_extremos"])
    presion_taker: Bins = _bins([0.9, 0.97, 1.03, 1.1], ["venta_fuerte", "venta", "equilibrio",
                                                         "compra", "compra_fuerte"])
    senales_misma_direccion: Bins = _bins([2, 4, 9], ["aislada", "pocas", "varias", "masiva"])


# --------------------------------------------------------------------------- #
# Riesgo (capa determinista de la tarjeta)
# --------------------------------------------------------------------------- #
@dataclass
class RiskProfile:
    risk_pct: float = 1.0           # % del capital que se pierde si salta el SL (con comisiones)
    max_leverage: float = 5.0       # tope de nocional / capital


def _default_profiles():
    return {
        "conservador": RiskProfile(risk_pct=0.5, max_leverage=3.0),
        "moderado": RiskProfile(risk_pct=1.0, max_leverage=5.0),
        "agresivo": RiskProfile(risk_pct=2.0, max_leverage=10.0),
    }


@dataclass
class RiskConfig:
    capital_usdt: float = 10_000.0
    default_profile: str = "moderado"
    profiles: Dict[str, RiskProfile] = field(default_factory=_default_profiles)
    # Aviso si el precio actual se alejó del cierre analizado más de N ATR
    max_drift_atr: float = 0.5

    def validate(self) -> "RiskConfig":
        errors = []
        if self.capital_usdt <= 0:
            errors.append("capital_usdt debe ser > 0")
        if self.default_profile not in self.profiles:
            errors.append(f"default_profile '{self.default_profile}' no está en profiles")
        for name, p in self.profiles.items():
            if not 0 < p.risk_pct <= 2.0:
                errors.append(f"perfil '{name}': risk_pct debe estar en (0, 2] (regla <=2%)")
            if p.max_leverage <= 0:
                errors.append(f"perfil '{name}': max_leverage debe ser > 0")
        _raise_if(errors, "riesgo")
        return self


# --------------------------------------------------------------------------- #
# Modelos
# --------------------------------------------------------------------------- #
@dataclass
class JevConfig:
    enabled: bool = True            # False: no se llama a Jev (ni coste ni latencia)
    mode: str = "stub"              # stub | real (TypeSafe; clave en TYPESAFE_API_KEY)
    min_prob: float = 0.55          # probabilidad mínima de la dirección para mostrarla
    skip_without_signal: bool = False   # True: no llama a Jev si la estrategia no da señal
    cache_size: int = 512           # respuestas cacheadas por conjunto de categorías
    timeout_s: float = 5.0
    retries: int = 2                # reintentos ante 429 / 529 / errores de red
    # filtro: la entrada solo se muestra si Jev da >= min_prob a esa dirección.
    # informativo: Jev se muestra en la tarjeta pero no filtra (hasta medir su calibración).
    role: str = "filtro"
    model: str = "jev-latest"
    base_url: str = "https://api.typesafe.ai"

    def validate(self) -> "JevConfig":
        errors = []
        if self.mode not in ("stub", "real"):
            errors.append("mode debe ser 'stub' o 'real'")
        if not 0 < self.min_prob < 1:
            errors.append("min_prob debe estar entre 0 y 1")
        if self.retries < 0 or self.timeout_s <= 0:
            errors.append("retries >= 0 y timeout_s > 0")
        if self.role not in ("filtro", "informativo"):
            errors.append("role debe ser 'filtro' o 'informativo'")
        _raise_if(errors, "jev")
        return self


@dataclass
class MuseConfig:
    mode: str = "stub"              # stub | real (Meta Model API; clave en MODEL_API_KEY)
    enabled: bool = True
    timeout_s: float = 20.0
    retries: int = 1
    scan_top_n: int = 3             # en Escanear, Muse solo revisa las N mejores
    downgrade_factor: float = 0.85  # multiplicador de probabilidad si Muse "rebaja"
    # Muse Spark razona siempre y el razonamiento cuenta como salida: el tope debe
    # dejar sitio al razonamiento además del JSON de respuesta.
    max_output_tokens: int = 1024
    reasoning_effort: str = "minimal"   # minimal | low | medium | high ("none" no existe en Spark)
    prompt_version: str = "5"
    cache_size: int = 256
    model: str = "muse-spark-1.3"
    base_url: str = "https://api.meta.ai/v1"
    # Precios (USD por millón de tokens) solo para estimar el coste en la tarjeta
    price_input_per_m: float = 1.25
    price_cached_input_per_m: float = 0.15
    price_output_per_m: float = 4.25

    def validate(self) -> "MuseConfig":
        errors = []
        if self.mode not in ("stub", "real"):
            errors.append("mode debe ser 'stub' o 'real'")
        if not 0 < self.downgrade_factor <= 1:
            errors.append("downgrade_factor debe estar en (0, 1]")
        if self.reasoning_effort not in ("minimal", "low", "medium", "high", "xhigh", "max"):
            errors.append("reasoning_effort: minimal | low | medium | high | xhigh | max")
        if self.max_output_tokens < 64 or self.retries < 0 or self.timeout_s <= 0:
            errors.append("max_output_tokens >= 64, retries >= 0 y timeout_s > 0")
        _raise_if(errors, "muse")
        return self


@dataclass
class UIConfig:
    host: str = "127.0.0.1"         # solo local
    port: int = 8765
    open_browser: bool = True
    # Aviso fijo en cada tarjeta, por estrategia: su estado de validación ("" = sin aviso)
    strategy_notice: Dict[str, str] = field(default_factory=lambda: {
        "momentum_4h": "NO-GO tras corregir el motor del backtest (2026-10-25): la estrategia sola no tiene "
                       "ventaja (−0,007 R). El modelo local sí separa: lo que descarta pierde (−0,12 R), lo "
                       "que pasa queda en +0,03 R (no distinguible de 0). En forward test: no operes con "
                       "dinero real.",
    })
    # Titular de probabilidad cuando no hay un modelo calibrado: acierto histórico medido
    # de la estrategia (fracción de trades con R > 0 en backtest) y de dónde sale.
    historical_win_rate: Dict[str, float] = field(default_factory=lambda: {"momentum_4h": 0.496})
    historical_note: Dict[str, str] = field(default_factory=lambda: {
        "momentum_4h": "29.110 trades de backtest con el motor corregido: 50 % en pares supervivientes, "
                       "49 % en retirados"})

    def validate(self) -> "UIConfig":
        errors = []
        for name in ("strategy_notice", "historical_win_rate", "historical_note"):
            unknown = set(getattr(self, name)) - set(STRATEGY_CONFIGS)
            if unknown:
                errors.append(f"{name}: estrategia desconocida {sorted(unknown)}")
        if any(not 0 < v < 1 for v in self.historical_win_rate.values()):
            errors.append("historical_win_rate: valores entre 0 y 1")
        _raise_if(errors, "ui")
        return self


@dataclass
class PortfolioConfig:
    """Capa de cartera: límites sobre lo que YA tienes abierto (diario de posiciones).
    Fijados por principio, no optimizados sobre el histórico."""
    enabled: bool = False
    max_posiciones: int = 3
    max_por_direccion: int = 2         # evita que 15 ventas a la vez sean una sola apuesta gigante
    riesgo_total_max_pct: float = 3.0  # suma del riesgo abierto (pérdida en SL) en % del capital
    reducir_para_encajar: bool = True  # si no cabe entera, reduce tamaño en vez de descartar
    diario: str = "diario/posiciones.jsonl"

    def validate(self) -> "PortfolioConfig":
        errors = []
        if self.max_posiciones < 1 or self.max_por_direccion < 1:
            errors.append("max_posiciones y max_por_direccion deben ser >= 1")
        if self.max_por_direccion > self.max_posiciones:
            errors.append("max_por_direccion no puede superar max_posiciones")
        if not 0 < self.riesgo_total_max_pct <= 10:
            errors.append("riesgo_total_max_pct debe estar en (0, 10]")
        _raise_if(errors, "cartera")
        return self


@dataclass
class ExecutionConfig:
    """Guardas de ejecución manual (fijadas por principio, no optimizadas)."""
    enabled: bool = False
    max_deriva_atr: float = 0.5          # precio actual vs cierre de la señal, en ATR
    max_minutos_desde_cierre: int = 60   # 1/4 de vela de 4h: después ya no es la entrada validada
    max_spread_bps: float = 10.0
    profundidad_min_x: float = 5.0       # el libro (20 niveles) en tu lado >= 5x tu nocional
    margen_mantenimiento_pct: float = 1.0   # conservador para altcoins (BTC/ETH suelen ser menos)
    colchon_liquidacion_pct: float = 0.5
    # Señal repetida: velas hacia atrás (en múltiplos del timeout) para ver si sigue abierta una
    # operación anterior del mismo par. Se usa aunque las guardas estén desactivadas.
    repetida_lookback_x_timeout: int = 3

    def validate(self) -> "ExecutionConfig":
        errors = []
        if self.max_deriva_atr <= 0 or self.max_minutos_desde_cierre < 1:
            errors.append("max_deriva_atr > 0 y max_minutos_desde_cierre >= 1")
        if self.max_spread_bps <= 0 or self.profundidad_min_x < 1:
            errors.append("max_spread_bps > 0 y profundidad_min_x >= 1")
        if self.margen_mantenimiento_pct < 0 or self.colchon_liquidacion_pct < 0:
            errors.append("margen_mantenimiento_pct y colchon_liquidacion_pct >= 0")
        if self.repetida_lookback_x_timeout < 1:
            errors.append("repetida_lookback_x_timeout >= 1")
        _raise_if(errors, "ejecucion")
        return self


@dataclass
class LossLimitsConfig:
    """Tamaño dinámico y límites de pérdida sobre las operaciones reales del diario."""
    enabled: bool = False
    usar_capital_actual: bool = True       # tamaño sobre capital inicial + PnL realizado
    racha_perdedora_reducir: int = 4       # pérdidas seguidas -> medio tamaño
    drawdown_reducir_pct: float = 10.0     # caída desde el máximo -> medio tamaño
    drawdown_pausa_pct: float = 20.0       # caída desde el máximo -> no abrir nuevas
    perdida_semanal_pausa_pct: float = 3.0 # pérdidas realizadas en 7 días -> no abrir nuevas
    factor_reduccion: float = 0.5

    def validate(self) -> "LossLimitsConfig":
        errors = []
        if self.racha_perdedora_reducir < 1:
            errors.append("racha_perdedora_reducir >= 1")
        if not 0 < self.drawdown_reducir_pct < self.drawdown_pausa_pct <= 100:
            errors.append("0 < drawdown_reducir_pct < drawdown_pausa_pct <= 100")
        if self.perdida_semanal_pausa_pct <= 0 or not 0 < self.factor_reduccion < 1:
            errors.append("perdida_semanal_pausa_pct > 0 y factor_reduccion en (0, 1)")
        _raise_if(errors, "limites")
        return self


@dataclass
class AlertsConfig:
    """Avisos del scanner cuando encuentra entradas operables: macOS y, opcional, Telegram."""
    enabled: bool = False
    sonido: str = "Glass"              # sonido del sistema ("" = sin sonido)
    avisar_errores: bool = True        # avisa también si el scanner falla (forward test parado)
    telegram: bool = False             # copia los avisos a Telegram (claves en .env)
    telegram_timeout_s: float = 10.0
    telegram_comandos: bool = False    # responde a consultas desde el chat (telegram_bot.py)
    telegram_poll_s: float = 30.0
    telegram_reintento_s: float = 15.0
    telegram_max_lineas: int = 10


@dataclass
class ShadowConfig:
    """Modo sombra (PREREG_SOMBRA.md): Jev y Muse REALES opinan sobre cada señal del scanner y
    se registra aparte; no tocan la tarjeta ni filtran nada. Gasta dinero (poco)."""
    enabled: bool = False
    jev: bool = True
    muse: bool = True
    cadena: bool = True                   # Muse -> Jev: Jev juzga con los factores de Muse (H5)
    archivo: str = "logs/sombra.jsonl"
    max_senales_por_escaneo: int = 30     # tope de coste por escaneo
    # Contexto de posicionamiento para Muse (endpoints públicos /futures/data de Binance)
    contexto_periodo: str = "1h"
    oi_horizonte_h: int = 24              # cambio del interés abierto en estas horas
    taker_horizonte_h: int = 4            # compras / ventas agresivas en estas horas

    def validate(self) -> "ShadowConfig":
        if self.max_senales_por_escaneo < 1 or not self.archivo:
            raise ConfigError("sombra: max_senales_por_escaneo >= 1 y archivo no vacío")
        if self.contexto_periodo != "1h" or not 1 <= self.taker_horizonte_h <= self.oi_horizonte_h <= 500:
            raise ConfigError("sombra: contexto_periodo '1h' y 1 <= taker_horizonte_h <= oi_horizonte_h <= 500")
        return self


@dataclass
class PositioningConfig:
    """Archivo de posicionamiento (Binance /futures/data, público) para un futuro modelo local v2.
    Binance solo guarda ~30 días: el scanner lo actualiza cada `cada_horas`. No gasta dinero."""
    enabled: bool = False
    archivo: str = "datos/posicionamiento_1h.parquet"   # relativo a la raíz, o absoluto
    periodo: str = "1h"
    max_dias_atras: float = 29.0          # Binance responde error más allá de 30 días
    cada_horas: float = 24.0              # frecuencia de actualización desde el scanner
    max_pares: int = 0                    # 0 = todo el universo de la estrategia
    pausa_s: float = 0.3                  # entre peticiones (límite de Binance por IP)

    def validate(self) -> "PositioningConfig":
        if not self.archivo or self.periodo not in ("15m", "1h", "4h"):
            raise ConfigError("posicionamiento: archivo no vacío y periodo en 15m / 1h / 4h")
        if not 0 < self.max_dias_atras < 30 or self.cada_horas <= 0:
            raise ConfigError("posicionamiento: 0 < max_dias_atras < 30 y cada_horas > 0")
        if self.max_pares < 0 or self.pausa_s < 0:
            raise ConfigError("posicionamiento: max_pares >= 0 y pausa_s >= 0")
        return self


@dataclass
class BackupConfig:
    """Copia local diaria de los registros que no se pueden regenerar (forward test, diario)."""
    enabled: bool = False
    carpeta: str = "respaldos"             # relativa a la raíz del proyecto, o absoluta
    archivos: List[str] = field(default_factory=lambda: [
        "logs/analyses.jsonl", "logs/sombra.jsonl", "diario/posiciones.jsonl", "prereg_sellos.jsonl"])
    conservar_dias: int = 30

    def validate(self) -> "BackupConfig":
        if self.conservar_dias < 1 or not self.carpeta:
            raise ConfigError("respaldo: conservar_dias >= 1 y carpeta no vacía")
        return self


@dataclass
class LocalModelConfig:
    """Nivel 1 del árbol v1: modelo local validado (PREREG_MODELO_LOCAL.md). El corte y los
    coeficientes viven en el archivo del modelo (fijados por el pre-registro), no aquí."""
    enabled: bool = False                  # lo activa el YAML; apagado, los tests no dependen del archivo
    strategy: str = "momentum_4h"          # estrategia a la que se aplica
    path: str = "modelos/momentum_local_v1.json"

    def validate(self) -> "LocalModelConfig":
        if self.strategy not in STRATEGY_CONFIGS:
            raise ConfigError(f"modelo_local.strategy '{self.strategy}' no existe")
        return self


def _default_strategies():
    return {name: cls() for name, cls in STRATEGY_CONFIGS.items()}


@dataclass
class AppConfig:
    estrategia_activa: str = DEFAULT_STRATEGY
    estrategias: Dict[str, BaseStrategyConfig] = field(default_factory=_default_strategies)
    datos: DataConfig = field(default_factory=DataConfig)
    features: FeaturesConfig = field(default_factory=FeaturesConfig)
    riesgo: RiskConfig = field(default_factory=RiskConfig)
    jev: JevConfig = field(default_factory=JevConfig)
    muse: MuseConfig = field(default_factory=MuseConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    modelo_local: LocalModelConfig = field(default_factory=LocalModelConfig)
    cartera: PortfolioConfig = field(default_factory=PortfolioConfig)
    ejecucion: ExecutionConfig = field(default_factory=ExecutionConfig)
    avisos: AlertsConfig = field(default_factory=AlertsConfig)
    limites: LossLimitsConfig = field(default_factory=LossLimitsConfig)
    respaldo: BackupConfig = field(default_factory=BackupConfig)
    sombra: ShadowConfig = field(default_factory=ShadowConfig)
    posicionamiento: PositioningConfig = field(default_factory=PositioningConfig)

    @property
    def strategy(self) -> BaseStrategyConfig:
        """Config de la estrategia activa."""
        return self.estrategias[self.estrategia_activa]

    def with_strategy(self, name: str) -> "AppConfig":
        return replace(self, estrategia_activa=name).validate()

    def validate(self) -> "AppConfig":
        if self.estrategia_activa not in self.estrategias:
            raise ConfigError(f"estrategia_activa '{self.estrategia_activa}' no existe; "
                              f"opciones: {sorted(self.estrategias)}")
        return self

    def fingerprint(self) -> str:
        """Hash corto de toda la config: identifica con qué parámetros salió cada tarjeta."""
        blob = json.dumps(dataclasses.asdict(self), sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:10]


# --------------------------------------------------------------------------- #
# Carga del YAML
# --------------------------------------------------------------------------- #
def _raise_if(errors: List[str], where: str) -> None:
    if errors:
        raise ConfigError(f"Config inválida en '{where}':\n  - " + "\n  - ".join(errors))


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _coerce(name: str, value, typ):
    def fail(expected):
        raise ConfigError(f"'{name}' debe ser {expected}, no {value!r}")

    if dataclasses.is_dataclass(typ):
        return _build(typ, value, name)
    if typ is bool:
        return value if isinstance(value, bool) else fail("true/false")
    if typ is int:
        return value if isinstance(value, int) and not isinstance(value, bool) else fail("un entero")
    if typ is float:
        return float(value) if _is_number(value) else fail("un número")
    if typ is str:
        return value if isinstance(value, str) else fail("un texto")
    origin, args = typing.get_origin(typ), typing.get_args(typ)
    if origin is list:
        if not isinstance(value, list):
            fail("una lista")
        if args[0] is str and all(isinstance(v, str) for v in value):
            return list(value)
        if args[0] is float and all(_is_number(v) for v in value):
            return [float(v) for v in value]
        fail(f"una lista de {'textos' if args[0] is str else 'números'}")
    if origin is dict:
        if not isinstance(value, dict) or not value:
            fail("un mapa no vacío")
        return {str(k): _coerce(f"{name}.{k}", v, args[1]) for k, v in value.items()}
    raise ConfigError(f"Tipo no soportado para '{name}': {typ}")


def _build(cls, raw, where: str):
    """Construye la dataclass `cls` desde un dict, validando claves y tipos."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"'{where}' debe ser un mapa de clave: valor")
    if getattr(cls, "_flat_sections", False):
        flat = {}
        for section, values in raw.items():
            if not isinstance(values, dict):
                raise ConfigError(f"'{where}.{section}' debe ser un mapa de clave: valor")
            for k, v in values.items():
                if k in flat:
                    raise ConfigError(f"Clave '{k}' repetida en '{where}'")
                flat[k] = v
        raw = flat
    hints = typing.get_type_hints(cls)
    names = {f.name for f in dataclasses.fields(cls)}
    kwargs = {}
    for key, value in raw.items():
        if key not in names:
            raise ConfigError(f"Clave desconocida '{key}' en '{where}'")
        kwargs[key] = _coerce(f"{where}.{key}", value, hints[key])
    obj = cls(**kwargs)
    return obj.validate() if hasattr(obj, "validate") else obj


# Claves que van en `estrategia_comun` (y solo allí): iguales para todas las estrategias.
SHARED_STRATEGY_KEYS = (
    "min_volume_24h_usdt", "priority_pairs", "exclude_substrings",
    "risk_per_trade", "max_concurrent", "max_per_symbol", "initial_equity", "max_leverage",
    "commission_per_side", "slippage_per_side", "apply_funding", "funding_rate_8h",
    "oos_fraction",
)


def _flatten(raw, where: str) -> Dict:
    """Subsecciones -> dict plano, con detección de claves repetidas."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"'{where}' debe ser un mapa de subsecciones")
    flat = {}
    for section, values in raw.items():
        if not isinstance(values, dict):
            raise ConfigError(f"'{where}.{section}' debe ser un mapa de clave: valor")
        for k, v in values.items():
            if k in flat:
                raise ConfigError(f"Clave '{k}' repetida en '{where}'")
            flat[k] = v
    return flat


def _build_strategies(comun_raw, blocks_raw) -> Dict[str, BaseStrategyConfig]:
    comun = _flatten(comun_raw, "estrategia_comun")
    misplaced = set(comun) - set(SHARED_STRATEGY_KEYS)
    if misplaced:
        raise ConfigError(f"Claves que dependen de la estrategia en 'estrategia_comun': "
                          f"{sorted(misplaced)}; muévelas a 'estrategias.<nombre>'")
    blocks_raw = blocks_raw or {}
    if not isinstance(blocks_raw, dict):
        raise ConfigError("'estrategias' debe ser un mapa nombre: bloque")
    unknown = set(blocks_raw) - set(STRATEGY_CONFIGS)
    if unknown:
        raise ConfigError(f"Estrategia desconocida {sorted(unknown)}; "
                          f"opciones: {sorted(STRATEGY_CONFIGS)}")
    out = {}
    for name, cls in STRATEGY_CONFIGS.items():
        where = f"estrategias.{name}"
        own = _flatten(blocks_raw.get(name), where)
        shared_in_own = set(own) & set(SHARED_STRATEGY_KEYS)
        if shared_in_own:
            raise ConfigError(f"{sorted(shared_in_own)} en '{where}': van en 'estrategia_comun'")
        out[name] = _build(cls, {"_": {**comun, **own}}, where)
    return out


def _read_yaml(path) -> Dict:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: el YAML debe ser un mapa de secciones")
    return raw


def _merge(base: Dict, over: Dict) -> Dict:
    """`over` sobre `base`: los mapas se combinan, el resto se sustituye."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Optional[str] = None, local_path: Optional[str] = None) -> AppConfig:
    """Lee el YAML, valida claves, tipos y rangos, y devuelve un AppConfig.

    Una clave desconocida o repetida es un error (evita erratas silenciosas).
    Las claves ausentes toman el valor por defecto.
    Sin `path`, aplica encima `config.local.yaml` si existe (ajustes de esta máquina, fuera
    del repo). No puede tocar la estrategia: cambiaría el hash de las pruebas pre-registradas.
    """
    raw = _read_yaml(path or paths.CONFIG_PATH)
    local = Path(local_path) if local_path else (None if path else paths.LOCAL_CONFIG_PATH)
    if local is not None and local.exists():
        over = _read_yaml(local)
        touched = {"estrategia_activa", "estrategia_comun", "estrategias"} & set(over)
        if touched:
            raise ConfigError(f"{local.name}: {sorted(touched)} solo se cambian en config.yaml")
        raw = _merge(raw, over)
    strategies = _build_strategies(raw.pop("estrategia_comun", None), raw.pop("estrategias", None))
    cfg = _build(AppConfig, raw, "config")
    cfg.estrategias = strategies
    return cfg.validate()

