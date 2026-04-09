"""Este módulo faz indicadores técnicos e análise de contexto do ativo e não faz filtros de risco nem execução de ordens.

Dependências externas: numpy, pandas.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from ghost.config.settings import (
    ATR_PERIOD,
    ATR_H4_PERIOD,
    BB_PERIOD,
    BB_STD_DEV,
    EMA200_PERIOD,
    EMA9_PERIOD,
    FIBONACCI_LOOKBACK,
    JSON_LOGGER_NAME,
    MULTI_TEST_LOOKBACK,
    MULTI_TEST_MIN_TOUCHES,
    RSI_DIVERGENCE_LOOKBACK,
    RSI_PERIOD,
    STRUCTURAL_CONTEXT_ATR_PROXIMITY_FACTOR,
    STRUCTURAL_REJECTION_WICK_RATIO,
    SUPPORT_BREAK_DISTANCE_FACTOR,
    SUPPORT_RESISTANCE_WINDOW,
    SWING_PIVOT_COUNT,
    TREND_FAST_SMA_WINDOW,
    TREND_SLOW_SMA_WINDOW,
    VOLUME_LOOKBACK,
    VOLUME_SPIKE_RATIO,
    WHALE_PRICE_RATIO,
    WHALE_VOLUME_RATIO,
)
from ghost.core.models import (
    AssetType,
    CandlePattern,
    MarketStatus,
    PivotLevels,
    StructuralContext,
    TechnicalAnalysis,
    VolumeSnapshot,
)


LOGGER = logging.getLogger(JSON_LOGGER_NAME)


def _ensure_dataframe(candle_data: pd.DataFrame) -> pd.DataFrame:
    normalized_data = candle_data.copy()
    if "tick_volume" not in normalized_data.columns and "volume" in normalized_data.columns:
        normalized_data["tick_volume"] = normalized_data["volume"]
    return normalized_data


def calculate_sma(candle_data: pd.DataFrame, window: int, price_column: str = "close") -> pd.Series:
    """Calcula média móvel simples sobre um DataFrame de candles.

    Parâmetros:
        candle_data: DataFrame com preços históricos.
        window: Janela de cálculo da média.
        price_column: Coluna de preço usada no cálculo.

    Retorno:
        Uma série pandas com a média móvel simples.
    """

    normalized_data = _ensure_dataframe(candle_data)
    return normalized_data[price_column].rolling(window=window).mean()


def calculate_ema(candle_data: pd.DataFrame, window: int, price_column: str = "close") -> pd.Series:
    """Calcula média móvel exponencial sobre um DataFrame de candles.

    Parâmetros:
        candle_data: DataFrame com preços históricos.
        window: Janela de cálculo da média.
        price_column: Coluna de preço usada no cálculo.

    Retorno:
        Uma série pandas com a média móvel exponencial.
    """

    normalized_data = _ensure_dataframe(candle_data)
    return normalized_data[price_column].ewm(span=window, adjust=False).mean()


def calculate_rsi(candle_data: pd.DataFrame, period: int = RSI_PERIOD, price_column: str = "close") -> float:
    """Calcula o RSI mais recente a partir dos candles.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        period: Período do RSI.
        price_column: Coluna de preço de fechamento.

    Retorno:
        O valor mais recente do RSI. Quando insuficiente, retorna 50.0.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < period + 1:
        return 50.0
    delta = normalized_data[price_column].diff()
    gain = delta.where(delta > 0.0, 0.0)
    loss = -delta.where(delta < 0.0, 0.0)
    average_gain = gain.rolling(window=period).mean()
    average_loss = loss.rolling(window=period).mean().replace(0.0, np.nan)
    relative_strength = average_gain / average_loss
    rsi_series = 100.0 - (100.0 / (1.0 + relative_strength))
    latest_rsi = rsi_series.iloc[-1]
    return float(latest_rsi) if not np.isnan(latest_rsi) else 50.0


def calculate_atr(candle_data: pd.DataFrame, period: int = ATR_PERIOD) -> float:
    """Calcula o ATR mais recente a partir dos candles.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        period: Período do ATR.

    Retorno:
        O valor mais recente do ATR. Quando insuficiente, retorna 0.0005.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < period + 1:
        return 0.0005
    working_data = normalized_data.copy()
    working_data["tr1"] = working_data["high"] - working_data["low"]
    working_data["tr2"] = (working_data["high"] - working_data["close"].shift(1)).abs()
    working_data["tr3"] = (working_data["low"] - working_data["close"].shift(1)).abs()
    working_data["tr"] = working_data[["tr1", "tr2", "tr3"]].max(axis=1)
    atr_series = working_data["tr"].rolling(window=period).mean()
    latest_atr = atr_series.iloc[-1]
    return float(latest_atr) if not np.isnan(latest_atr) else 0.0005


def calculate_atr_pct(current_price: float, atr_value: float) -> float | None:
    """Calcula o ATR percentual em relação ao preço atual.

    Parâmetros:
        current_price: Preço médio atual do ativo.
        atr_value: Valor absoluto do ATR já calculado.

    Retorno:
        O ATR normalizado pelo preço atual ou None quando indisponível.
    """

    if current_price <= 0.0 or atr_value <= 0.0:
        return None
    return float(atr_value / current_price)


def calculate_ema_fast_atr_distance(candle_data: pd.DataFrame, atr_value: float) -> float | None:
    """Calcula a distância entre EMA curta e longa em múltiplos de ATR.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        atr_value: Valor do ATR usado como normalizador.

    Retorno:
        A distância normalizada entre EMA curta e longa ou None quando indisponível.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if normalized_data.empty or atr_value <= 0.0 or len(normalized_data) < TREND_SLOW_SMA_WINDOW:
        return None
    fast_ema = calculate_ema(normalized_data, TREND_FAST_SMA_WINDOW)
    slow_ema = calculate_ema(normalized_data, TREND_SLOW_SMA_WINDOW)
    latest_fast = float(fast_ema.iloc[-1])
    latest_slow = float(slow_ema.iloc[-1])
    return float((latest_fast - latest_slow) / atr_value)


def calculate_short_momentum_pct(candle_data: pd.DataFrame) -> float | None:
    """Calcula o momentum percentual curto dos candles mais recentes.

    Parâmetros:
        candle_data: DataFrame com candles históricos.

    Retorno:
        O retorno percentual curto ou None quando não há histórico suficiente.
    """

    normalized_data = _ensure_dataframe(candle_data)
    momentum_lookback = max(TREND_FAST_SMA_WINDOW // 2, 3)
    if len(normalized_data) <= momentum_lookback:
        return None
    base_price = float(normalized_data["close"].iloc[-(momentum_lookback + 1)])
    latest_price = float(normalized_data["close"].iloc[-1])
    if base_price == 0.0:
        return None
    return float(((latest_price - base_price) / base_price) * 100.0)


def calculate_slow_ema_slope(candle_data: pd.DataFrame) -> float | None:
    """Calcula a inclinação percentual recente da EMA longa.

    Parâmetros:
        candle_data: DataFrame com candles históricos.

    Retorno:
        A inclinação percentual recente da EMA longa ou None quando indisponível.
    """

    normalized_data = _ensure_dataframe(candle_data)
    slope_lookback = max(TREND_SLOW_SMA_WINDOW // 5, 2)
    if len(normalized_data) <= TREND_SLOW_SMA_WINDOW + slope_lookback:
        return None
    slow_ema = calculate_ema(normalized_data, TREND_SLOW_SMA_WINDOW)
    current_ema = float(slow_ema.iloc[-1])
    reference_ema = float(slow_ema.iloc[-(slope_lookback + 1)])
    if reference_ema == 0.0:
        return None
    return float(((current_ema - reference_ema) / abs(reference_ema)) * 100.0)


def calculate_support_resistance(candle_data: pd.DataFrame, window: int = SUPPORT_RESISTANCE_WINDOW) -> tuple[float, float]:
    """Calcula suporte e resistência usando rolling min e max.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        window: Janela de candles usada para os níveis.

    Retorno:
        Uma tupla contendo suporte e resistência mais recentes.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < window:
        latest_close = float(normalized_data["close"].iloc[-1])
        return latest_close, latest_close
    support_level = float(normalized_data["low"].rolling(window=window).min().iloc[-2])
    resistance_level = float(normalized_data["high"].rolling(window=window).max().iloc[-2])
    if np.isnan(support_level) or np.isnan(resistance_level):
        latest_close = float(normalized_data["close"].iloc[-1])
        return latest_close, latest_close
    return support_level, resistance_level


def calculate_pivot_levels(daily_candle_data: pd.DataFrame) -> PivotLevels | None:
    """Calcula níveis de pivot com base no último candle diário completo.

    Parâmetros:
        daily_candle_data: DataFrame com pelo menos um candle diário completo.

    Retorno:
        Os níveis de pivot calculados ou None quando não há dados suficientes.
    """

    normalized_data = _ensure_dataframe(daily_candle_data)
    if normalized_data.empty:
        return None
    last_daily_candle = normalized_data.iloc[-1]
    high_price = float(last_daily_candle["high"])
    low_price = float(last_daily_candle["low"])
    close_price = float(last_daily_candle["close"])
    pivot_price = (high_price + low_price + close_price) / 3.0
    resistance_1 = (2.0 * pivot_price) - low_price
    support_1 = (2.0 * pivot_price) - high_price
    resistance_2 = pivot_price + (high_price - low_price)
    support_2 = pivot_price - (high_price - low_price)
    return PivotLevels(
        pivot=pivot_price,
        resistance_1=resistance_1,
        support_1=support_1,
        resistance_2=resistance_2,
        support_2=support_2,
        high_price=high_price,
        low_price=low_price,
    )


def calculate_fibonacci_levels(candle_data: pd.DataFrame, lookback: int = FIBONACCI_LOOKBACK) -> dict[str, float]:
    """Calcula níveis de Fibonacci sobre a última onda observada.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        lookback: Quantidade de candles usada para buscar máxima e mínima.

    Retorno:
        Um dicionário com os níveis de Fibonacci calculados.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < 10:
        latest_price = float(normalized_data["close"].iloc[-1])
        return {"0.5": latest_price}
    recent_window = normalized_data.tail(lookback)
    recent_high = float(recent_window["high"].max())
    recent_low = float(recent_window["low"].min())
    return {
        "0.236": recent_low + 0.236 * (recent_high - recent_low),
        "0.382": recent_low + 0.382 * (recent_high - recent_low),
        "0.5": recent_low + 0.5 * (recent_high - recent_low),
        "0.618": recent_low + 0.618 * (recent_high - recent_low),
        "0.786": recent_low + 0.786 * (recent_high - recent_low),
    }


def analyze_volume(candle_data: pd.DataFrame, lookback: int = VOLUME_LOOKBACK, spike_ratio: float = VOLUME_SPIKE_RATIO) -> VolumeSnapshot | None:
    """Calcula a leitura de volume atual versus média recente.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        lookback: Quantidade de candles usada para a leitura.
        spike_ratio: Fator mínimo para caracterizar spike.

    Retorno:
        Um snapshot de volume ou None quando não há dados suficientes.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < max(10, lookback):
        return None
    recent_data = normalized_data.tail(lookback)
    average_volume = float(recent_data["tick_volume"].iloc[:-1].mean())
    current_volume = float(recent_data["tick_volume"].iloc[-1])
    ratio = current_volume / average_volume if average_volume > 0 else 0.0
    return VolumeSnapshot(
        average_volume=average_volume,
        current_volume=current_volume,
        ratio=ratio,
        spike_detected=ratio > spike_ratio,
    )


def detect_whale_activity(candle_data: pd.DataFrame, lookback: int = 10, volume_ratio: float = WHALE_VOLUME_RATIO, price_ratio: float = WHALE_PRICE_RATIO) -> bool:
    """Detecta comportamento anormal de volume com deslocamento abrupto de preço.

    Parâmetros:
        candle_data: DataFrame com candles históricos.
        lookback: Quantidade de candles usados na análise.
        volume_ratio: Fator mínimo de volume para sinalizar anomalia.
        price_ratio: Fator mínimo de deslocamento de preço para sinalizar anomalia.

    Retorno:
        True quando há combinação de spike de volume e deslocamento anormal; False caso contrário.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < lookback:
        return False
    recent_data = normalized_data.tail(lookback)
    recent_volumes = recent_data["tick_volume"].tail(3)
    baseline_volumes = recent_data["tick_volume"].iloc[:-3]
    average_volume = float(baseline_volumes.mean()) if not baseline_volumes.empty else float(recent_volumes.mean())
    volume_spike = any(volume > average_volume * volume_ratio for volume in recent_volumes)
    price_changes = recent_data["close"].diff().abs().dropna()
    recent_price_changes = price_changes.tail(3)
    baseline_price_changes = price_changes.iloc[:-3]
    average_change = float(baseline_price_changes.mean()) if not baseline_price_changes.empty else float(recent_price_changes.mean())
    price_spike = any(change > average_change * price_ratio for change in recent_price_changes)
    return bool(volume_spike and price_spike)


def detect_candle_patterns(candle_data: pd.DataFrame) -> tuple[CandlePattern, ...]:
    """Detecta padrões básicos de candle nos candles mais recentes.

    Parâmetros:
        candle_data: DataFrame com candles históricos.

    Retorno:
        Uma tupla com os padrões detectados e sua força estimada.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < 3:
        return ()
    detected_patterns: dict[str, CandlePattern] = {}
    recent_data = normalized_data.tail(3).reset_index(drop=True)
    for index in range(len(recent_data)):
        candle = recent_data.iloc[index]
        body = abs(float(candle["close"]) - float(candle["open"]))
        range_size = float(candle["high"] - candle["low"])
        upper_wick = float(candle["high"] - max(candle["close"], candle["open"]))
        lower_wick = float(min(candle["close"], candle["open"]) - candle["low"])
        if range_size > 0 and body < range_size * 0.1:
            detected_patterns["doji"] = CandlePattern(name="doji", strength=55)
        if lower_wick > body * 2 and upper_wick < max(body * 0.5, 1e-8):
            detected_patterns["hammer"] = CandlePattern(name="hammer", strength=80)
        if upper_wick > body * 2 and lower_wick < max(body * 0.5, 1e-8):
            detected_patterns["shooting_star"] = CandlePattern(name="shooting_star", strength=80)
        if index > 0:
            previous_candle = recent_data.iloc[index - 1]
            if candle["close"] > candle["open"] and candle["open"] < previous_candle["close"] and candle["close"] > previous_candle["open"]:
                detected_patterns["bullish_engulfing"] = CandlePattern(name="bullish_engulfing", strength=90)
            if candle["close"] < candle["open"] and candle["open"] > previous_candle["close"] and candle["close"] < previous_candle["open"]:
                detected_patterns["bearish_engulfing"] = CandlePattern(name="bearish_engulfing", strength=90)
    return tuple(detected_patterns.values())


def derive_trend(fast_candle_data: pd.DataFrame, slow_candle_data: pd.DataFrame) -> str:
    """Deriva a tendência atual a partir das médias rápidas e lentas.

    Parâmetros:
        fast_candle_data: Candles do timeframe rápido.
        slow_candle_data: Candles do timeframe lento.

    Retorno:
        Uma string entre BULL, BEAR ou NEUTRAL.
    """

    normalized_fast_data = _ensure_dataframe(fast_candle_data)
    normalized_slow_data = _ensure_dataframe(slow_candle_data)
    if normalized_fast_data.empty or normalized_slow_data.empty:
        return "NEUTRAL"
    fast_sma = calculate_sma(normalized_fast_data, TREND_FAST_SMA_WINDOW).iloc[-1]
    slow_sma = calculate_sma(normalized_slow_data, TREND_SLOW_SMA_WINDOW).iloc[-1]
    latest_close = float(normalized_slow_data["close"].iloc[-1])
    if latest_close > float(slow_sma) and latest_close > float(fast_sma):
        return "BULL"
    if latest_close < float(slow_sma) and latest_close < float(fast_sma):
        return "BEAR"
    return "NEUTRAL"


def detect_multi_test_break(candle_data: pd.DataFrame, support_level: float, resistance_level: float, min_touches: int = MULTI_TEST_MIN_TOUCHES) -> dict[str, Any] | None:
    """Detecta padrões de múltiplos testes em suporte e resistência.

    Parâmetros:
        candle_data: DataFrame com candles históricos do timeframe lento.
        support_level: Nível atual de suporte.
        resistance_level: Nível atual de resistência.
        min_touches: Quantidade mínima de toques para validar o padrão.

    Retorno:
        Um dicionário descritivo do padrão ou None quando não detectado.
    """

    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < MULTI_TEST_LOOKBACK:
        return None
    recent_data = normalized_data.tail(MULTI_TEST_LOOKBACK)
    support_touches = int(((recent_data["low"] - support_level).abs() / max(support_level, 1e-8) < 0.001).sum())
    resistance_touches = int(((recent_data["high"] - resistance_level).abs() / max(resistance_level, 1e-8) < 0.001).sum())
    current_price = float(recent_data["close"].iloc[-1])
    if support_touches >= min_touches:
        return {
            "type": "support_tested",
            "touches": support_touches,
            "strength": min(support_touches * 20, 100),
            "signal_hint": "short_support_break" if current_price < support_level * (1 + SUPPORT_BREAK_DISTANCE_FACTOR) else "neutral",
        }
    if resistance_touches >= min_touches:
        return {
            "type": "resistance_tested",
            "touches": resistance_touches,
            "strength": min(resistance_touches * 20, 100),
            "signal_hint": "long_support_break" if current_price > resistance_level * (1 - SUPPORT_BREAK_DISTANCE_FACTOR) else "neutral",
        }
    return None


def calculate_structural_context(
    current_price: float,
    support_level: float,
    resistance_level: float,
    atr_value: float,
    candle_patterns: tuple[CandlePattern, ...],
    multi_test: dict[str, Any] | None,
) -> StructuralContext:
    """Calcula o contexto estrutural de price action em relação aos níveis chave.

    Parâmetros:
        current_price: Preço médio atual do ativo.
        support_level: Nível de suporte calculado.
        resistance_level: Nível de resistência calculado.
        atr_value: Valor do ATR para normalização de proximidade.
        candle_patterns: Padrões de candle detectados no timeframe atual.
        multi_test: Resultado do detector de múltiplos testes ou None.

    Retorno:
        Um StructuralContext com pontuação de proximidade e sinais estructurais.
    """

    proximity_threshold = atr_value * STRUCTURAL_CONTEXT_ATR_PROXIMITY_FACTOR if atr_value > 0.0 else 0.0005
    dist_support = abs(current_price - support_level)
    dist_resistance = abs(current_price - resistance_level)
    near_support = dist_support <= proximity_threshold
    near_resistance = dist_resistance <= proximity_threshold
    near_key_level = near_support or near_resistance

    best_distance = min(dist_support, dist_resistance)
    proximity_score = float(max(0.0, 1.0 - (best_distance / proximity_threshold))) if proximity_threshold > 0.0 else 0.0
    proximity_score = round(min(proximity_score, 1.0), 4)

    rejection_names = {"hammer", "shooting_star", "bullish_engulfing", "bearish_engulfing"}
    rejection_signal = near_key_level and any(p.name in rejection_names for p in candle_patterns)

    multi_test_strength = int((multi_test or {}).get("strength", 0))
    level_test_count = int((multi_test or {}).get("touches", 0))
    confirmation_signal = near_key_level and multi_test_strength >= 40

    return StructuralContext(
        near_key_level=near_key_level,
        rejection_signal=rejection_signal,
        confirmation_signal=confirmation_signal,
        level_test_count=level_test_count,
        proximity_score=proximity_score,
    )


def calculate_ema200(candle_data: pd.DataFrame) -> float | None:
    """Calcula a EMA200 no timeframe diário e retorna o valor mais recente.

    Requer pelo menos 200 candles para resultado confiável.
    Retorna None quando dados insuficientes.
    """
    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < EMA200_PERIOD:
        return None
    ema_series = calculate_ema(normalized_data, EMA200_PERIOD)
    value = float(ema_series.iloc[-1])
    return value if not np.isnan(value) else None


def get_ema200_direction(price: float, ema200_value: float | None) -> str | None:
    """Determina a direção permitida pelo filtro EMA200.

    Retorna 'BUY_ONLY' quando preço acima da EMA200,
    'SELL_ONLY' quando abaixo, ou None quando EMA200 indisponível.
    """
    if ema200_value is None:
        return None
    if price > ema200_value:
        return "BUY_ONLY"
    if price < ema200_value:
        return "SELL_ONLY"
    return None


def detect_swing_levels(candle_data: pd.DataFrame, n_pivots: int = SWING_PIVOT_COUNT) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Detecta os últimos N topos e fundos estruturais (swing H/L) no DataFrame.

    Utiliza janela deslizante de 3 candles para identificar máximas locais (topo)
    e mínimas locais (fundo). Retorna n_pivots mais recentes de cada tipo.

    Retorno:
        Tupla (swing_highs, swing_lows) com os N pivôs mais recentes.
    """
    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < 5:
        return (), ()
    highs: list[float] = []
    lows: list[float] = []
    high_vals = normalized_data["high"].values
    low_vals = normalized_data["low"].values
    # percorre do fim para o início (pivôs mais recentes primeiro)
    for i in range(len(normalized_data) - 2, 1, -1):
        # topo: high[i] > high[i-1] e high[i] > high[i+1]
        if high_vals[i] > high_vals[i - 1] and high_vals[i] > high_vals[i + 1]:
            highs.append(float(high_vals[i]))
            if len(highs) >= n_pivots:
                break
    for i in range(len(normalized_data) - 2, 1, -1):
        # fundo: low[i] < low[i-1] e low[i] < low[i+1]
        if low_vals[i] < low_vals[i - 1] and low_vals[i] < low_vals[i + 1]:
            lows.append(float(low_vals[i]))
            if len(lows) >= n_pivots:
                break
    return tuple(highs), tuple(lows)


def calculate_bollinger_bands(
    candle_data: pd.DataFrame,
    period: int = BB_PERIOD,
    std_dev: float = BB_STD_DEV,
) -> tuple[float | None, float | None, float | None, bool]:
    """Calcula Bollinger Bands e detecta squeeze (compressão pré-movimento).

    Retorno:
        Tupla (upper, mid, lower, squeeze) onde squeeze=True indica banda comprimida.
    """
    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < period:
        return None, None, None, False
    close = normalized_data["close"]
    rolling = close.rolling(window=period)
    mid = float(rolling.mean().iloc[-1])
    std = float(rolling.std().iloc[-1])
    if np.isnan(mid) or np.isnan(std):
        return None, None, None, False
    upper = mid + std_dev * std
    lower = mid - std_dev * std
    # squeeze: banda atual < 50% da banda média histórica (últimos 50 candles ou o disponível)
    lookback = min(50, len(normalized_data))
    historical_widths = (rolling.std() * std_dev * 2).tail(lookback).dropna()
    current_width = upper - lower
    squeeze = bool(len(historical_widths) > 0 and current_width < float(historical_widths.mean()) * 0.5)
    return float(upper), float(mid), float(lower), squeeze


def detect_rsi_divergence(candle_data: pd.DataFrame, lookback: int = RSI_DIVERGENCE_LOOKBACK) -> str | None:
    """Detecta divergência entre RSI e preço nos últimos N candles.

    Divergência bearish: preço fez nova máxima mas RSI fez máxima menor → exaustão de alta.
    Divergência bullish: preço fez nova mínima mas RSI fez mínima maior → exaustão de baixa.

    Retorno:
        'bearish', 'bullish' ou None.
    """
    normalized_data = _ensure_dataframe(candle_data)
    if len(normalized_data) < lookback + RSI_PERIOD + 2:
        return None
    close = normalized_data["close"]
    rsi_series = close.copy()
    # RSI manual para toda a série
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(span=RSI_PERIOD, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(span=RSI_PERIOD, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi_full = 100.0 - (100.0 / (1.0 + rs))

    if len(rsi_full) < lookback + 1:
        return None
    current_price = float(close.iloc[-1])
    prev_price = float(close.iloc[-1 - lookback])
    current_rsi = float(rsi_full.iloc[-1])
    prev_rsi = float(rsi_full.iloc[-1 - lookback])
    if np.isnan(current_rsi) or np.isnan(prev_rsi):
        return None
    # bearish divergence: preço subiu, RSI caiu
    if current_price > prev_price and current_rsi < prev_rsi:
        return "bearish"
    # bullish divergence: preço caiu, RSI subiu
    if current_price < prev_price and current_rsi > prev_rsi:
        return "bullish"
    return None


def build_technical_analysis(
    symbol: str,
    asset_type: AssetType,
    market_status: MarketStatus,
    bid_price: float,
    ask_price: float,
    fast_candle_data: pd.DataFrame,
    slow_candle_data: pd.DataFrame,
    daily_candle_data: pd.DataFrame,
    mid_candle_data: pd.DataFrame | None = None,
    macro_candle_data: pd.DataFrame | None = None,
) -> TechnicalAnalysis:
    """Consolida a análise técnica completa usada pelo pipeline de sinais.

    Parâmetros:
        symbol: Símbolo analisado.
        asset_type: Tipo do ativo.
        market_status: Status operacional do mercado.
        bid_price: Preço de venda atual.
        ask_price: Preço de compra atual.
        fast_candle_data: Candles do timeframe rápido (M1).
        slow_candle_data: Candles do timeframe lento (H1).
        daily_candle_data: Candles do timeframe diário para pivôs.
        mid_candle_data: Candles H4 para ATR de stop e swing H/L (opcional).
        macro_candle_data: 220+ candles D1 para EMA200 (opcional).

    Retorno:
        Um objeto TechnicalAnalysis com todos os indicadores consolidados.
    """

    normalized_fast_data = _ensure_dataframe(fast_candle_data)
    normalized_slow_data = _ensure_dataframe(slow_candle_data)
    current_price = (bid_price + ask_price) / 2.0
    support_level, resistance_level = calculate_support_resistance(normalized_slow_data, window=SUPPORT_RESISTANCE_WINDOW)
    volume_snapshot = analyze_volume(normalized_fast_data, lookback=VOLUME_LOOKBACK, spike_ratio=VOLUME_SPIKE_RATIO)
    candle_patterns = detect_candle_patterns(normalized_fast_data)
    multi_test = detect_multi_test_break(normalized_slow_data, support_level=support_level, resistance_level=resistance_level)
    atr_value = calculate_atr(normalized_slow_data, period=ATR_PERIOD)
    structural_context = calculate_structural_context(
        current_price=current_price,
        support_level=support_level,
        resistance_level=resistance_level,
        atr_value=atr_value,
        candle_patterns=candle_patterns,
        multi_test=multi_test,
    )

    # ── Indicadores multi-timeframe ──────────────────────────────────────────
    # H4 — ATR de stop sizing e swing pivots
    normalized_mid = _ensure_dataframe(mid_candle_data) if mid_candle_data is not None and not mid_candle_data.empty else pd.DataFrame()
    atr_h4_value: float | None = calculate_atr(normalized_mid, period=ATR_H4_PERIOD) if not normalized_mid.empty else None
    swing_highs, swing_lows = detect_swing_levels(normalized_mid) if not normalized_mid.empty else ((), ())

    # D1 — EMA200 filtro direcional absoluto
    normalized_macro = _ensure_dataframe(macro_candle_data) if macro_candle_data is not None and not macro_candle_data.empty else pd.DataFrame()
    ema200_val = calculate_ema200(normalized_macro) if not normalized_macro.empty else None
    ema200_dir = get_ema200_direction(current_price, ema200_val)

    # H1 — Bollinger Bands squeeze e RSI divergência
    bb_upper, bb_mid, bb_lower, bb_squeeze = calculate_bollinger_bands(normalized_slow_data)
    rsi_div = detect_rsi_divergence(normalized_slow_data)

    technical_analysis = TechnicalAnalysis(
        symbol=symbol,
        asset_type=asset_type,
        trend=derive_trend(normalized_fast_data, normalized_slow_data),
        market_status=market_status,
        current_bid=bid_price,
        current_ask=ask_price,
        support_level=support_level,
        resistance_level=resistance_level,
        pivot_levels=calculate_pivot_levels(daily_candle_data),
        fibonacci_levels=calculate_fibonacci_levels(normalized_mid if not normalized_mid.empty else normalized_slow_data, lookback=FIBONACCI_LOOKBACK),
        rsi_value=calculate_rsi(normalized_slow_data, period=RSI_PERIOD),
        atr_value=atr_value,
        volume_snapshot=volume_snapshot,
        whale_detected=detect_whale_activity(normalized_fast_data, lookback=10, volume_ratio=WHALE_VOLUME_RATIO, price_ratio=WHALE_PRICE_RATIO),
        candle_patterns=candle_patterns,
        ema_fast_atr_distance=calculate_ema_fast_atr_distance(normalized_slow_data, atr_value=atr_value),
        atr_pct=calculate_atr_pct(current_price=current_price, atr_value=atr_value),
        volume_ratio=float(volume_snapshot.ratio) if volume_snapshot is not None else None,
        short_momentum_pct=calculate_short_momentum_pct(normalized_fast_data),
        slow_ema_slope=calculate_slow_ema_slope(normalized_slow_data),
        structural_context=structural_context,
        ema200_value=ema200_val,
        ema200_direction=ema200_dir,
        swing_highs=swing_highs,
        swing_lows=swing_lows,
        bollinger_upper=bb_upper,
        bollinger_lower=bb_lower,
        bollinger_mid=bb_mid,
        bollinger_squeeze=bb_squeeze,
        rsi_divergence=rsi_div,
        atr_h4=atr_h4_value,
        metadata={"multi_test": multi_test or {}},
    )
    LOGGER.debug(
        "análise técnica consolidada",
        extra={
            "context": {
                "symbol": symbol,
                "trend": technical_analysis.trend,
                "rsi": round(technical_analysis.rsi_value, 2),
                "atr": round(technical_analysis.atr_value, 6),
                "atr_pct": round(technical_analysis.atr_pct, 6) if technical_analysis.atr_pct is not None else None,
                "volume_ratio": round(technical_analysis.volume_ratio, 4) if technical_analysis.volume_ratio is not None else None,
            }
        },
    )
    return technical_analysis
