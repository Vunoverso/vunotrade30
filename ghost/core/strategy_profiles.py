"""Este módulo define perfis de estratégia por classe de ativo e não faz leitura de mercado nem decisão de sinal.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

from ghost.config.settings import (
    CRYPTO_MOMENTUM_LOT_MULTIPLIER,
    CRYPTO_MOMENTUM_MAX_REENTRY_COUNT,
    CRYPTO_MOMENTUM_MIN_CONFIDENCE,
    CRYPTO_MOMENTUM_REENTRY_LOT_MULT,
    CRYPTO_MOMENTUM_SL_MULTIPLIER,
    CRYPTO_MOMENTUM_TP_MULTIPLIER,
    CRYPTO_MOMENTUM_TRAILING_ATR_FACTOR,
    FOREX_DIRECIONAL_LOT_MULTIPLIER,
    FOREX_DIRECIONAL_MAX_REENTRY_COUNT,
    FOREX_DIRECIONAL_MIN_CONFIDENCE,
    FOREX_DIRECIONAL_NEUTRAL_RSI_HIGH,
    FOREX_DIRECIONAL_NEUTRAL_RSI_LOW,
    FOREX_DIRECIONAL_REENTRY_LOT_MULT,
    FOREX_DIRECIONAL_SL_MULTIPLIER,
    FOREX_DIRECIONAL_TP_MULTIPLIER,
    FOREX_DIRECIONAL_TRAILING_ATR_FACTOR,
    FOREX_LATERAL_LOT_MULTIPLIER,
    FOREX_LATERAL_MAX_REENTRY_COUNT,
    FOREX_LATERAL_MIN_CONFIDENCE,
    FOREX_LATERAL_REENTRY_LOT_MULT,
    FOREX_LATERAL_SL_MULTIPLIER,
    FOREX_LATERAL_TP_MULTIPLIER,
    FOREX_LATERAL_TRAILING_ATR_FACTOR,
    FOREX_SCALPER_M1_LOT_MULTIPLIER,
    FOREX_SCALPER_M1_MAX_REENTRY_COUNT,
    FOREX_SCALPER_M1_MIN_CONFIDENCE,
    FOREX_SCALPER_M1_NEUTRAL_RSI_HIGH,
    FOREX_SCALPER_M1_NEUTRAL_RSI_LOW,
    FOREX_SCALPER_M1_REENTRY_LOT_MULT,
    FOREX_SCALPER_M1_SL_MULTIPLIER,
    FOREX_SCALPER_M1_TP_MULTIPLIER,
    FOREX_SCALPER_M1_TRAILING_ATR_FACTOR,
    METAIS_LOT_MULTIPLIER,
    METAIS_MAX_REENTRY_COUNT,
    METAIS_MIN_CONFIDENCE,
    METAIS_NEUTRAL_RSI_HIGH,
    METAIS_NEUTRAL_RSI_LOW,
    METAIS_REENTRY_LOT_MULT,
    METAIS_SL_MULTIPLIER,
    METAIS_TP_MULTIPLIER,
    METAIS_TRAILING_ATR_FACTOR,
)
from ghost.core.models import AssetClass, AssetClassStrategyProfile, AssetType


# Símbolos de metais preciosos e industriais reconhecidos pela plataforma.
METAIS_SYMBOLS: frozenset[str] = frozenset({"XAUUSD", "XAGUSD", "XPTUSD", "XALUSD"})

# Símbolos designados para a estratégia Scalper M1 — entradas rápidas, SL/TP curtos.
SCALPER_M1_SYMBOLS: frozenset[str] = frozenset({
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
})

FOREX_DIRECIONAL_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.FOREX_DIRECIONAL,
    strategy_family="FOREX_DIRECIONAL",
    lot_multiplier=FOREX_DIRECIONAL_LOT_MULTIPLIER,
    stop_loss_multiplier=FOREX_DIRECIONAL_SL_MULTIPLIER,
    take_profit_multiplier=FOREX_DIRECIONAL_TP_MULTIPLIER,
    min_confidence_threshold=FOREX_DIRECIONAL_MIN_CONFIDENCE,
    require_volume_spike=False,
    require_structural_rejection=False,
    block_on_neutral_rsi=True,
    neutral_rsi_low=FOREX_DIRECIONAL_NEUTRAL_RSI_LOW,
    neutral_rsi_high=FOREX_DIRECIONAL_NEUTRAL_RSI_HIGH,
    max_reentry_count=FOREX_DIRECIONAL_MAX_REENTRY_COUNT,
    reentry_lot_multiplier=FOREX_DIRECIONAL_REENTRY_LOT_MULT,
    trailing_atr_factor=FOREX_DIRECIONAL_TRAILING_ATR_FACTOR,
)

FOREX_LATERAL_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.FOREX_LATERAL,
    strategy_family="FOREX_LATERAL",
    lot_multiplier=FOREX_LATERAL_LOT_MULTIPLIER,
    stop_loss_multiplier=FOREX_LATERAL_SL_MULTIPLIER,
    take_profit_multiplier=FOREX_LATERAL_TP_MULTIPLIER,
    min_confidence_threshold=FOREX_LATERAL_MIN_CONFIDENCE,
    require_volume_spike=False,
    require_structural_rejection=True,
    block_on_neutral_rsi=False,
    neutral_rsi_low=45.0,
    neutral_rsi_high=55.0,
    max_reentry_count=FOREX_LATERAL_MAX_REENTRY_COUNT,
    reentry_lot_multiplier=FOREX_LATERAL_REENTRY_LOT_MULT,
    trailing_atr_factor=FOREX_LATERAL_TRAILING_ATR_FACTOR,
)

CRYPTO_MOMENTUM_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.CRYPTO_MOMENTUM,
    strategy_family="CRYPTO_MOMENTUM",
    lot_multiplier=CRYPTO_MOMENTUM_LOT_MULTIPLIER,
    stop_loss_multiplier=CRYPTO_MOMENTUM_SL_MULTIPLIER,
    take_profit_multiplier=CRYPTO_MOMENTUM_TP_MULTIPLIER,
    min_confidence_threshold=CRYPTO_MOMENTUM_MIN_CONFIDENCE,
    require_volume_spike=True,
    require_structural_rejection=False,
    block_on_neutral_rsi=False,
    neutral_rsi_low=45.0,
    neutral_rsi_high=55.0,
    max_reentry_count=CRYPTO_MOMENTUM_MAX_REENTRY_COUNT,
    reentry_lot_multiplier=CRYPTO_MOMENTUM_REENTRY_LOT_MULT,
    trailing_atr_factor=CRYPTO_MOMENTUM_TRAILING_ATR_FACTOR,
)

METAIS_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.METAIS,
    strategy_family="METAIS",
    lot_multiplier=METAIS_LOT_MULTIPLIER,
    stop_loss_multiplier=METAIS_SL_MULTIPLIER,
    take_profit_multiplier=METAIS_TP_MULTIPLIER,
    min_confidence_threshold=METAIS_MIN_CONFIDENCE,
    require_volume_spike=False,
    require_structural_rejection=True,
    block_on_neutral_rsi=True,
    neutral_rsi_low=METAIS_NEUTRAL_RSI_LOW,
    neutral_rsi_high=METAIS_NEUTRAL_RSI_HIGH,
    max_reentry_count=METAIS_MAX_REENTRY_COUNT,
    reentry_lot_multiplier=METAIS_REENTRY_LOT_MULT,
    trailing_atr_factor=METAIS_TRAILING_ATR_FACTOR,
)

PADRAO_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.PADRAO,
    strategy_family="PADRAO_DIRECIONAL",
    lot_multiplier=1.0,
    stop_loss_multiplier=1.0,
    take_profit_multiplier=1.0,
    min_confidence_threshold=60.0,
    require_volume_spike=False,
    require_structural_rejection=False,
    block_on_neutral_rsi=False,
    neutral_rsi_low=45.0,
    neutral_rsi_high=55.0,
    max_reentry_count=1,
    reentry_lot_multiplier=0.75,
    trailing_atr_factor=1.0,
)

FOREX_SCALPER_M1_PROFILE = AssetClassStrategyProfile(
    asset_class=AssetClass.FOREX_SCALPER_M1,
    strategy_family="FOREX_SCALPER_M1",
    lot_multiplier=FOREX_SCALPER_M1_LOT_MULTIPLIER,
    stop_loss_multiplier=FOREX_SCALPER_M1_SL_MULTIPLIER,
    take_profit_multiplier=FOREX_SCALPER_M1_TP_MULTIPLIER,
    min_confidence_threshold=FOREX_SCALPER_M1_MIN_CONFIDENCE,
    require_volume_spike=False,
    require_structural_rejection=False,
    block_on_neutral_rsi=True,
    neutral_rsi_low=FOREX_SCALPER_M1_NEUTRAL_RSI_LOW,
    neutral_rsi_high=FOREX_SCALPER_M1_NEUTRAL_RSI_HIGH,
    max_reentry_count=FOREX_SCALPER_M1_MAX_REENTRY_COUNT,
    reentry_lot_multiplier=FOREX_SCALPER_M1_REENTRY_LOT_MULT,
    trailing_atr_factor=FOREX_SCALPER_M1_TRAILING_ATR_FACTOR,
)

_PROFILE_BY_CLASS: dict[AssetClass, AssetClassStrategyProfile] = {
    AssetClass.FOREX_DIRECIONAL: FOREX_DIRECIONAL_PROFILE,
    AssetClass.FOREX_LATERAL: FOREX_LATERAL_PROFILE,
    AssetClass.CRYPTO_MOMENTUM: CRYPTO_MOMENTUM_PROFILE,
    AssetClass.METAIS: METAIS_PROFILE,
    AssetClass.FOREX_SCALPER_M1: FOREX_SCALPER_M1_PROFILE,
    AssetClass.PADRAO: PADRAO_PROFILE,
}


def classify_symbol(symbol: str, asset_type: AssetType, trend: str) -> AssetClass:
    """Classifica o símbolo na classe de ativo mais adequada para seleção de perfil.

    Parâmetros:
        symbol: Símbolo a classificar.
        asset_type: Tipo de ativo já inferido na análise técnica.
        trend: Tendência atual do ativo (trending, ranging, volatile).

    Retorno:
        A classe de ativo adequada para seleção de perfil de estratégia.
    """

    if symbol.upper() in METAIS_SYMBOLS:
        return AssetClass.METAIS
    if asset_type == AssetType.CRYPTO:
        return AssetClass.CRYPTO_MOMENTUM
    if symbol.upper() in SCALPER_M1_SYMBOLS:
        return AssetClass.FOREX_SCALPER_M1
    if trend == "ranging":
        return AssetClass.FOREX_LATERAL
    if asset_type == AssetType.FOREX:
        return AssetClass.FOREX_DIRECIONAL
    return AssetClass.PADRAO


def get_class_profile(asset_class: AssetClass) -> AssetClassStrategyProfile:
    """Retorna o perfil de estratégia para uma classe de ativo.

    Parâmetros:
        asset_class: Classe de ativo cujo perfil se deseja obter.

    Retorno:
        O perfil de estratégia correspondente; PADRAO quando classe não reconhecida.
    """

    return _PROFILE_BY_CLASS.get(asset_class, PADRAO_PROFILE)
