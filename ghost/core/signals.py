"""Este módulo faz a consolidação do sinal final e não faz sizing, persistência ou envio de ordens.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ghost.config.settings import (
    CONFLUENCE_THRESHOLD_RANGING,
    CONFLUENCE_THRESHOLD_TRENDING,
    CONFLUENCE_THRESHOLD_VOLATILE,
    FIBONACCI_CONFLUENCE_WEIGHT_RANGING,
    FIBONACCI_CONFLUENCE_WEIGHT_TRENDING,
    FIBONACCI_CONFLUENCE_WEIGHT_VOLATILE,
    FIBONACCI_MIN_SCORE_FOR_ENTRY,
    FIBONACCI_PROXIMITY_ATR_FACTOR,
    JSON_LOGGER_NAME,
    PIVOT_PROXIMITY_ATR_FACTOR,
    RANKING_LIQUIDITY_WEIGHT,
    RANKING_OPPORTUNITY_WEIGHT,
    RANKING_REGIME_WEIGHT,
    RANKING_RISK_WEIGHT,
    RANKING_STRUCTURAL_WEIGHT,
    REGIME_TREND_EMA_ATR_DISTANCE,
    REGIME_TREND_EMA_SLOPE_PCT,
    REGIME_TREND_MOMENTUM_PCT,
    REGIME_VOLATILE_ATR_PCT,
    REGIME_VOLATILE_MOMENTUM_PCT,
    REGIME_VOLATILE_VOLUME_RATIO,
    SESSION_FX_END_UTC_H,
    SESSION_FX_START_UTC_H,
    SNIPER_MIN_ATR_PCT,
    SNIPER_MODE_ENABLED,
    SNIPER_RANGING_RSI_EXTREME,
    STRUCTURAL_CONFLUENCE_WEIGHT_RANGING,
    STRUCTURAL_CONFLUENCE_WEIGHT_TRENDING,
    STRUCTURAL_CONFLUENCE_WEIGHT_VOLATILE,
    SUPPORT_BREAK_CONFIRMATION_THRESHOLD,
)
from ghost.core.models import RankingContext, Signal, SignalDecision, TechnicalAnalysis

import datetime as _dt


LOGGER = logging.getLogger(JSON_LOGGER_NAME)


def _check_entry_hard_blocks(
    technical_analysis: TechnicalAnalysis,
    signal: Signal,
) -> tuple[bool, str]:
    """Verifica bloqueios técnicos duros pré-entrada (nunca override-áveis).

    Bloqueios aplicados:
    1. EMA200 direcional — sinal contrário ao filtro absoluto.
    2. Bollinger squeeze — compressão indica aguardar rompimento.
    3. [SNIPER] ATR mínimo — mercado morto demais (SL bate antes do TP).

    Retorno:
        (blocked: bool, reason: str)
    """
    # 1 — Filtro EMA200 (hardcoded — nunca remover)
    ema200_dir = technical_analysis.ema200_direction
    if ema200_dir == "BUY_ONLY" and signal in (Signal.SHORT, Signal.SHORT_REVERSAL, Signal.SHORT_SUPPORT_BREAK):
        return True, "ema200_direcional_bloqueio_short"
    if ema200_dir == "SELL_ONLY" and signal in (Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK):
        return True, "ema200_direcional_bloqueio_long"

    # 2 — Bollinger squeeze: aguardar rompimento da compressão
    if technical_analysis.bollinger_squeeze:
        return True, "bollinger_squeeze_aguarda_rompimento"

    # 3 — [SNIPER] Gate de ATR mínimo: mercado sem volatilidade suficiente
    # Se o ATR% está abaixo do mínimo, o preco nao consegue percorrer os pontos
    # necessários para atingir o TP antes de bater o SL.
    if SNIPER_MODE_ENABLED:
        atr_pct = technical_analysis.atr_pct
        if atr_pct is not None and atr_pct < SNIPER_MIN_ATR_PCT:
            return True, f"sniper_atr_insuficiente: {atr_pct:.5f} < {SNIPER_MIN_ATR_PCT:.5f}"

    return False, ""


def is_within_forex_session() -> bool:
    """Retorna True se o horário UTC atual está dentro da janela operacional Forex.

    Usado pelo engine/risk — não pelo pipeline de sinais diretamente.
    """
    now_utc_h = _dt.datetime.now(_dt.timezone.utc).hour
    return bool(SESSION_FX_START_UTC_H <= now_utc_h < SESSION_FX_END_UTC_H)


CONFLUENCE_COMPONENT_NAMES = (
    "ema_structure",
    "slope_structure",
    "momentum_context",
    "volume_confirmation",
    "rsi_context",
    "structural_alignment",
    "fibonacci_pivot_proximity",
)


class MarketRegime(str, Enum):
    """Classifica o regime operacional do mercado para o pipeline de decisão."""

    TRENDING = "trending"
    RANGING = "ranging"
    VOLATILE = "volatile"


@dataclass(frozen=True)
class ConfluenceScore:
    """Representa o score agregado de confluência usado pela decisão base."""

    total: float
    components: dict[str, float]
    weights_used: dict[str, float]
    missing_components: tuple[str, ...] = ()


class AdaptiveEngineProtocol(Protocol):
    """Contrato mínimo do módulo adaptativo consumido pelo pipeline de sinais."""

    def should_block_signal(self, symbol: str, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]: ...
    def adapt_signal(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[Signal, str, dict[str, Any]]: ...
    def register_trade_outcome(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis, pnl: float, reason: str) -> None: ...


class PsychologyEngineProtocol(Protocol):
    """Contrato mínimo do módulo de psicologia consumido pelo pipeline de sinais."""

    def allow_entry(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]: ...
    def register_trade_result(self, symbol: str, pnl: float, reason: str) -> None: ...


@dataclass
class NoOpAdaptiveEngine:
    """Implementação neutra para manter o pipeline funcional sem o módulo adaptativo."""

    def should_block_signal(self, symbol: str, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]:
        """Indica que nenhuma memória adaptativa bloqueou a entrada.

        Parâmetros:
            symbol: Símbolo avaliado.
            technical_analysis: Análise técnica consolidada.

        Retorno:
            Uma tupla indicando ausência de bloqueio.
        """

        return False, "memória adaptativa não bloqueou o sinal", {}

    def adapt_signal(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[Signal, str, dict[str, Any]]:
        """Mantém o sinal original quando o módulo adaptativo real não está disponível.

        Parâmetros:
            symbol: Símbolo avaliado.
            signal: Sinal base calculado localmente.
            technical_analysis: Análise técnica consolidada.

        Retorno:
            O sinal sem alterações e o motivo correspondente.
        """

        return signal, "sinal mantido sem adaptação adicional", {}

    def register_trade_outcome(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis, pnl: float, reason: str) -> None:
        """Descarta o resultado do trade quando não existe módulo adaptativo real.

        Parâmetros:
            symbol: Símbolo negociado.
            signal: Sinal que originou o trade.
            technical_analysis: Contexto técnico da entrada.
            pnl: Resultado financeiro do trade.
            reason: Motivo resumido do fechamento.

        Retorno:
            Nenhum.
        """

        return None


@dataclass
class NoOpPsychologyEngine:
    """Implementação neutra para manter o pipeline funcional sem o módulo psicológico."""

    def allow_entry(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]:
        """Indica que não houve bloqueio psicológico.

        Parâmetros:
            symbol: Símbolo avaliado.
            signal: Sinal final em avaliação.
            technical_analysis: Análise técnica consolidada.

        Retorno:
            True com motivo informativo e metadados vazios.
        """

        return True, "psicologia operacional liberou a entrada", {}

    def register_trade_result(self, symbol: str, pnl: float, reason: str) -> None:
        """Descarta o resultado do trade quando não existe módulo psicológico real.

        Parâmetros:
            symbol: Símbolo negociado.
            pnl: Resultado financeiro do trade.
            reason: Motivo resumido do fechamento.

        Retorno:
            Nenhum.
        """

        return None


def classify_regime(technical_analysis: TechnicalAnalysis, cycle_id: str | None = None) -> MarketRegime:
    """Classifica o regime de mercado com base no contexto técnico consolidado.

    Parâmetros:
        technical_analysis: Conjunto completo de indicadores e contexto do ativo.
        cycle_id: Identificador opcional do ciclo para logging estruturado.

    Retorno:
        O regime operacional classificado para o ativo analisado.
    """

    indicator_values, missing_components = _collect_indicator_values(technical_analysis, cycle_id)
    if len(missing_components) > len(CONFLUENCE_COMPONENT_NAMES) // 2:
        return MarketRegime.RANGING
    atr_pct = indicator_values.get("atr_pct", 0.0)
    volume_ratio = indicator_values.get("volume_ratio", 1.0)
    momentum_abs = abs(indicator_values.get("short_momentum_pct", 0.0))
    ema_distance_abs = abs(indicator_values.get("ema_fast_atr_distance", 0.0))
    ema_slope_abs = abs(indicator_values.get("slow_ema_slope", 0.0))
    if atr_pct >= REGIME_VOLATILE_ATR_PCT or (momentum_abs >= REGIME_VOLATILE_MOMENTUM_PCT and volume_ratio >= REGIME_VOLATILE_VOLUME_RATIO):
        return MarketRegime.VOLATILE
    if technical_analysis.trend != "NEUTRAL" and ema_distance_abs >= REGIME_TREND_EMA_ATR_DISTANCE and ema_slope_abs >= REGIME_TREND_EMA_SLOPE_PCT and momentum_abs >= REGIME_TREND_MOMENTUM_PCT:
        return MarketRegime.TRENDING
    return MarketRegime.RANGING


def compute_confluence_score(technical_analysis: TechnicalAnalysis, regime: MarketRegime, cycle_id: str | None = None) -> ConfluenceScore:
    """Calcula o score composto de confluência para o regime informado.

    Parâmetros:
        technical_analysis: Conjunto completo de indicadores e contexto do ativo.
        regime: Regime previamente classificado para o ativo.
        cycle_id: Identificador opcional do ciclo para logging estruturado.

    Retorno:
        Um ConfluenceScore com total normalizado, componentes e pesos utilizados.
    """

    indicator_values, missing_components = _collect_indicator_values(technical_analysis, cycle_id)
    if len(missing_components) > len(CONFLUENCE_COMPONENT_NAMES) // 2:
        return ConfluenceScore(total=0.0, components={}, weights_used={}, missing_components=missing_components)
    component_scores = _build_component_scores(technical_analysis, regime, indicator_values)
    weights_used = {name: weight for name, weight in _resolve_regime_weights(technical_analysis, regime).items() if name in component_scores}
    denominator = sum(weights_used.values())
    if denominator <= 0.0:
        return ConfluenceScore(total=0.0, components={}, weights_used={}, missing_components=missing_components)
    weighted_total = sum(component_scores[name] * weights_used[name] for name in weights_used) / denominator
    return ConfluenceScore(total=_clamp(weighted_total), components={name: _clamp(value) for name, value in component_scores.items()}, weights_used=weights_used, missing_components=missing_components)


def build_rationale(signal: Signal, regime: MarketRegime, score: ConfluenceScore, blocks: dict[str, str]) -> str:
    """Monta um rationale humano curto a partir do sinal, regime e bloqueios.

    Parâmetros:
        signal: Sinal final ou intermediário avaliado.
        regime: Regime operacional classificado.
        score: Score agregado de confluência.
        blocks: Bloqueios ou observações que precisam aparecer no rationale.

    Retorno:
        Uma frase curta, com no máximo duas sentenças, descrevendo a decisão.
    """

    return " ".join(_build_rationale_parts(signal, regime, score, blocks)).strip()


def determine_base_signal(technical_analysis: TechnicalAnalysis, cycle_id: str | None = None) -> SignalDecision:
    """Determina o sinal base a partir da análise técnica consolidada.

    Parâmetros:
        technical_analysis: Conjunto completo de indicadores e contexto do ativo.
        cycle_id: Identificador opcional do ciclo para logging estruturado.

    Retorno:
        A decisão inicial antes de adaptações e bloqueios de aprendizado.
    """

    regime = classify_regime(technical_analysis, cycle_id=cycle_id)
    confluence_score = compute_confluence_score(technical_analysis, regime, cycle_id=cycle_id)
    if technical_analysis.whale_detected:
        return _build_signal_decision(
            symbol=technical_analysis.symbol,
            signal=Signal.NEUTRAL,
            technical_analysis=technical_analysis,
            regime=regime,
            score=confluence_score,
            blocks={"whale": "atividade de baleia detectada"},
            extra_metadata={"whale_detected": True},
        )
    signal = _select_signal_from_score(technical_analysis, regime, confluence_score)
    if signal == Signal.NEUTRAL:
        fib_score = confluence_score.components.get("fibonacci_pivot_proximity", 0.0)
        near_key = technical_analysis.structural_context is not None and technical_analysis.structural_context.near_key_level
        profile = dict(technical_analysis.metadata.get("confluence_profile", {}))
        fib_min = float(profile.get("fib_min_score", FIBONACCI_MIN_SCORE_FOR_ENTRY))
        threshold = _resolve_regime_threshold(technical_analysis, regime)
        gate_reason = ""
        if not near_key and fib_score < fib_min:
            gate_reason = f"fibonacci {fib_score:.2f} < {fib_min:.2f}"
        elif confluence_score.total < threshold:
            gate_reason = f"confluencia {confluence_score.total:.2f} < {threshold:.2f}"
        LOGGER.info(
            "confluencia detalhada — sinal neutro",
            extra={"context": {
                "symbol": technical_analysis.symbol,
                "cycle_id": cycle_id,
                "regime": regime.value,
                "score_total": round(confluence_score.total, 3),
                "threshold": round(threshold, 3),
                "components": {k: round(v, 3) for k, v in confluence_score.components.items()},
                "gate_blocked": gate_reason,
                "near_key_level": near_key,
            }},
        )
    blocks = _resolve_signal_blocks(signal, regime, confluence_score)
    return _build_signal_decision(
        symbol=technical_analysis.symbol,
        signal=signal,
        technical_analysis=technical_analysis,
        regime=regime,
        score=confluence_score,
        blocks=blocks,
        extra_metadata={"trend": technical_analysis.trend, "multi_test": technical_analysis.metadata.get("multi_test", {})},
    )


def consolidate_signal(
    technical_analysis: TechnicalAnalysis,
    adaptive_engine: AdaptiveEngineProtocol | None = None,
    psychology_engine: PsychologyEngineProtocol | None = None,
    cycle_id: str | None = None,
) -> SignalDecision:
    """Consolida o sinal final aplicando adaptação e bloqueios psicológicos.

    Parâmetros:
        technical_analysis: Conjunto completo de indicadores do ativo.
        adaptive_engine: Implementação opcional do módulo adaptativo.
        psychology_engine: Implementação opcional do módulo psicológico.
        cycle_id: Identificador do ciclo corrente para log estruturado.

    Retorno:
        A decisão final de sinal, já adaptada e com bloqueios aplicados quando necessário.
    """

    adaptive_engine = adaptive_engine or NoOpAdaptiveEngine()
    psychology_engine = psychology_engine or NoOpPsychologyEngine()

    base_decision = determine_base_signal(technical_analysis, cycle_id=cycle_id)
    if base_decision.signal == Signal.NEUTRAL:
        LOGGER.info(
            "sinal neutro mantido",
            extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id, "reason": base_decision.reason}},
        )
        return base_decision

    # ── Bloqueios duros pré-entrada (EMA200, Bollinger squeeze, sessão) ──────
    hard_blocked, hard_reason = _check_entry_hard_blocks(technical_analysis, base_decision.signal)
    if hard_blocked:
        LOGGER.info(
            "sinal bloqueado por filtro duro",
            extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id, "reason": hard_reason}},
        )
        score = _score_from_metadata(base_decision.metadata)
        regime = MarketRegime(str(base_decision.metadata.get("regime", MarketRegime.RANGING.value)))
        return SignalDecision(
            symbol=technical_analysis.symbol,
            signal=Signal.NEUTRAL,
            reason=hard_reason,
            confidence=0.0,
            metadata={**base_decision.metadata, "hard_block": hard_reason},
        )
    # ─────────────────────────────────────────────────────────────────────────

    blocked_by_memory, memory_reason, memory_metadata = adaptive_engine.should_block_signal(
        technical_analysis.symbol,
        technical_analysis,
    )
    if blocked_by_memory:
        LOGGER.warning(
            "sinal bloqueado por memória adaptativa",
            extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id, "reason": memory_reason}},
        )
        score = _score_from_metadata(base_decision.metadata)
        regime = MarketRegime(str(base_decision.metadata.get("regime", MarketRegime.RANGING.value)))
        rationale_parts = _build_rationale_parts(Signal.NEUTRAL, regime, score, {"memory": memory_reason})
        return SignalDecision(
            symbol=technical_analysis.symbol,
            signal=Signal.NEUTRAL,
            reason=build_rationale(Signal.NEUTRAL, regime, score, {"memory": memory_reason}),
            confidence=0.0,
            metadata={**base_decision.metadata, "memory_block": True, **memory_metadata, "rationale_parts": rationale_parts},
        )

    adapted_signal, adaptive_reason, adaptive_metadata = adaptive_engine.adapt_signal(
        technical_analysis.symbol,
        base_decision.signal,
        technical_analysis,
    )

    psychology_allowed, psychology_reason, psychology_metadata = psychology_engine.allow_entry(
        technical_analysis.symbol,
        adapted_signal,
        technical_analysis,
    )
    if not psychology_allowed:
        LOGGER.warning(
            "sinal bloqueado por psicologia operacional",
            extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id, "reason": psychology_reason}},
        )
        score = _score_from_metadata(base_decision.metadata)
        regime = MarketRegime(str(base_decision.metadata.get("regime", MarketRegime.RANGING.value)))
        rationale_parts = _build_rationale_parts(Signal.NEUTRAL, regime, score, {"psychology": psychology_reason})
        return SignalDecision(
            symbol=technical_analysis.symbol,
            signal=Signal.NEUTRAL,
            reason=build_rationale(Signal.NEUTRAL, regime, score, {"psychology": psychology_reason}),
            confidence=0.0,
            metadata={**base_decision.metadata, "psychology_block": True, **psychology_metadata, "rationale_parts": rationale_parts},
        )

    score = _score_from_metadata(base_decision.metadata)
    regime = MarketRegime(str(base_decision.metadata.get("regime", MarketRegime.RANGING.value)))
    rationale_parts = _build_rationale_parts(adapted_signal, regime, score, {})
    final_confidence = _estimate_signal_confidence(technical_analysis, base_confidence=max(score.total * 100.0, base_decision.confidence))
    final_decision = SignalDecision(
        symbol=technical_analysis.symbol,
        signal=adapted_signal,
        reason=build_rationale(adapted_signal, regime, score, {}),
        confidence=final_confidence,
        metadata={**base_decision.metadata, **adaptive_metadata, **psychology_metadata, "adaptive_reason": adaptive_reason, "rationale_parts": rationale_parts},
    )
    LOGGER.info(
        "sinal consolidado com sucesso",
        extra={
            "context": {
                "symbol": technical_analysis.symbol,
                "cycle_id": cycle_id,
                "signal": final_decision.signal.value,
                "confidence": round(final_decision.confidence, 2),
            }
        },
    )
    return final_decision


def _collect_indicator_values(technical_analysis: TechnicalAnalysis, cycle_id: str | None) -> tuple[dict[str, float], tuple[str, ...]]:
    values: dict[str, float] = {}
    missing_components: list[str] = []
    for name, raw_value in {
        "ema_fast_atr_distance": technical_analysis.ema_fast_atr_distance,
        "atr_pct": technical_analysis.atr_pct,
        "volume_ratio": technical_analysis.volume_ratio,
        "short_momentum_pct": technical_analysis.short_momentum_pct,
        "slow_ema_slope": technical_analysis.slow_ema_slope,
    }.items():
        if raw_value is None:
            missing_components.append(name)
            LOGGER.warning("indicador ausente para confluência", extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id, "indicator": name}})
            continue
        values[name] = float(raw_value)
    return values, tuple(missing_components)


def _build_component_scores(technical_analysis: TechnicalAnalysis, regime: MarketRegime, indicator_values: dict[str, float]) -> dict[str, float]:
    component_scores: dict[str, float] = {}
    ema_distance = indicator_values.get("ema_fast_atr_distance")
    ema_slope = indicator_values.get("slow_ema_slope")
    momentum = indicator_values.get("short_momentum_pct")
    volume_ratio = indicator_values.get("volume_ratio")
    if ema_distance is not None:
        component_scores["ema_structure"] = _score_ema_structure(ema_distance, regime)
    if ema_slope is not None:
        component_scores["slope_structure"] = _score_slope_structure(ema_slope, regime)
    if momentum is not None:
        component_scores["momentum_context"] = _score_momentum_context(technical_analysis.trend, momentum, regime)
    if volume_ratio is not None:
        component_scores["volume_confirmation"] = _score_volume_confirmation(volume_ratio, regime)
    component_scores["rsi_context"] = _score_rsi_context(technical_analysis, regime)
    if technical_analysis.structural_context is not None:
        component_scores["structural_alignment"] = _score_structural_alignment(technical_analysis.structural_context, technical_analysis.trend, regime)
    # Fibonacci e Pivô: sempre calculado, retorna 0.0 quando dados insuficientes
    component_scores["fibonacci_pivot_proximity"] = _score_fibonacci_pivot_proximity(technical_analysis)
    return component_scores


def _get_regime_weights(regime: MarketRegime) -> dict[str, float]:
    if regime == MarketRegime.TRENDING:
        return {
            "ema_structure": 0.28, "slope_structure": 0.18, "momentum_context": 0.18,
            "volume_confirmation": 0.13, "rsi_context": 0.13,
            "structural_alignment": STRUCTURAL_CONFLUENCE_WEIGHT_TRENDING,
            "fibonacci_pivot_proximity": FIBONACCI_CONFLUENCE_WEIGHT_TRENDING,
        }
    if regime == MarketRegime.VOLATILE:
        return {
            "ema_structure": 0.18, "slope_structure": 0.13, "momentum_context": 0.23,
            "volume_confirmation": 0.23, "rsi_context": 0.13,
            "structural_alignment": STRUCTURAL_CONFLUENCE_WEIGHT_VOLATILE,
            "fibonacci_pivot_proximity": FIBONACCI_CONFLUENCE_WEIGHT_VOLATILE,
        }
    return {
        "ema_structure": 0.18, "slope_structure": 0.12, "momentum_context": 0.12,
        "volume_confirmation": 0.12, "rsi_context": 0.28,
        "structural_alignment": STRUCTURAL_CONFLUENCE_WEIGHT_RANGING,
        "fibonacci_pivot_proximity": FIBONACCI_CONFLUENCE_WEIGHT_RANGING,
    }


def _resolve_regime_weights(technical_analysis: TechnicalAnalysis, regime: MarketRegime) -> dict[str, float]:
    default_weights = _get_regime_weights(regime)
    profile = dict(technical_analysis.metadata.get("confluence_profile", {}))
    profile_weights = dict(profile.get("weights_by_regime", {}).get(regime.value, {}))
    if not profile_weights:
        return default_weights
    merged_weights = {**default_weights, **{str(name): float(value) for name, value in profile_weights.items()}}
    return _normalize_weights(merged_weights)


def _score_ema_structure(ema_distance: float, regime: MarketRegime) -> float:
    if regime == MarketRegime.RANGING:
        return _clamp(1.0 - min(abs(ema_distance) / 1.5, 1.0))
    return _clamp(min(abs(ema_distance) / 1.0, 1.0))


def _score_slope_structure(ema_slope: float, regime: MarketRegime) -> float:
    if regime == MarketRegime.RANGING:
        return _clamp(1.0 - min(abs(ema_slope) / 0.08, 1.0))
    return _clamp(min(abs(ema_slope) / 0.05, 1.0))


def _score_momentum_context(trend: str, momentum: float, regime: MarketRegime) -> float:
    if regime == MarketRegime.RANGING:
        return _clamp(1.0 - min(abs(momentum) / 0.12, 1.0))
    if trend == "BULL" and momentum > 0.0:
        return _clamp(min(abs(momentum) / 0.12, 1.0))
    if trend == "BEAR" and momentum < 0.0:
        return _clamp(min(abs(momentum) / 0.12, 1.0))
    return _clamp(min(abs(momentum) / 0.25, 1.0) * 0.4)


def _score_volume_confirmation(volume_ratio: float, regime: MarketRegime) -> float:
    if regime == MarketRegime.RANGING:
        return _clamp(1.0 - min(abs(volume_ratio - 1.0) / 0.8, 1.0))
    # Base floor de 0.3 para volume normal — evita zerar 13-23% do score automaticamente
    return _clamp(0.3 + 0.7 * min(max(volume_ratio - 1.0, 0.0) / 0.8, 1.0))


def _score_rsi_context(technical_analysis: TechnicalAnalysis, regime: MarketRegime) -> float:
    rsi_value = technical_analysis.rsi_value
    if regime == MarketRegime.TRENDING and technical_analysis.trend == "BULL":
        return _clamp(1.0 - min(abs(rsi_value - 60.0) / 20.0, 1.0))
    if regime == MarketRegime.TRENDING and technical_analysis.trend == "BEAR":
        return _clamp(1.0 - min(abs(rsi_value - 40.0) / 20.0, 1.0))
    if regime == MarketRegime.RANGING:
        return _clamp(min(abs(rsi_value - 50.0) / 20.0, 1.0))
    return _clamp(min(abs(rsi_value - 50.0) / 30.0, 1.0))


def _select_signal_from_score(technical_analysis: TechnicalAnalysis, regime: MarketRegime, score: ConfluenceScore) -> Signal:
    # Gate estrutural: exige confirmação de nível técnico real antes de checar confluência
    fib_score = score.components.get("fibonacci_pivot_proximity", 0.0)
    near_key_level = (
        technical_analysis.structural_context is not None
        and technical_analysis.structural_context.near_key_level
    )
    # Perfil pode relaxar o fib_min_score (ex: scalper M1 usa 0.15 em vez de 0.35)
    profile = dict(technical_analysis.metadata.get("confluence_profile", {}))
    fib_min = float(profile.get("fib_min_score", FIBONACCI_MIN_SCORE_FOR_ENTRY))
    if not near_key_level and fib_score < fib_min:
        return Signal.NEUTRAL
    if regime == MarketRegime.TRENDING and score.total >= _resolve_regime_threshold(technical_analysis, regime):
        return _resolve_breakout_signal(technical_analysis) or _resolve_trend_signal(technical_analysis)
    if regime == MarketRegime.RANGING and score.total >= _resolve_regime_threshold(technical_analysis, regime):
        return _resolve_ranging_signal(technical_analysis)
    if regime == MarketRegime.VOLATILE and score.total >= _resolve_regime_threshold(technical_analysis, regime):
        return _resolve_breakout_signal(technical_analysis) or _resolve_trend_signal(technical_analysis)
    return Signal.NEUTRAL


def _resolve_regime_threshold(technical_analysis: TechnicalAnalysis, regime: MarketRegime) -> float:
    profile = dict(technical_analysis.metadata.get("confluence_profile", {}))
    profile_thresholds = dict(profile.get("thresholds", {}))
    if regime.value in profile_thresholds:
        return float(profile_thresholds[regime.value])
    if regime == MarketRegime.TRENDING:
        return CONFLUENCE_THRESHOLD_TRENDING
    if regime == MarketRegime.RANGING:
        return CONFLUENCE_THRESHOLD_RANGING
    return CONFLUENCE_THRESHOLD_VOLATILE


def _resolve_breakout_signal(technical_analysis: TechnicalAnalysis) -> Signal | None:
    multi_test = technical_analysis.metadata.get("multi_test", {})
    multi_test_strength = int(multi_test.get("strength", 0))
    signal_hint = str(multi_test.get("signal_hint", "neutral"))
    if multi_test_strength >= SUPPORT_BREAK_CONFIRMATION_THRESHOLD and signal_hint == "short_support_break":
        return Signal.SHORT_SUPPORT_BREAK
    if multi_test_strength >= SUPPORT_BREAK_CONFIRMATION_THRESHOLD and signal_hint == "long_support_break":
        return Signal.LONG_SUPPORT_BREAK
    return None


def _resolve_trend_signal(technical_analysis: TechnicalAnalysis) -> Signal:
    if technical_analysis.trend == "BULL":
        return Signal.LONG_REVERSAL
    if technical_analysis.trend == "BEAR":
        return Signal.SHORT_REVERSAL
    ema_distance = technical_analysis.ema_fast_atr_distance or 0.0
    if ema_distance > 0.0:
        return Signal.LONG_REVERSAL
    if ema_distance < 0.0:
        return Signal.SHORT_REVERSAL
    return Signal.NEUTRAL


def _resolve_ranging_signal(technical_analysis: TechnicalAnalysis) -> Signal:
    current_price = (technical_analysis.current_bid + technical_analysis.current_ask) / 2.0
    distance_limit = max((technical_analysis.atr_value or 0.0) * 1.5, 0.0020)
    near_support = abs(current_price - technical_analysis.support_level) <= distance_limit
    near_resistance = abs(current_price - technical_analysis.resistance_level) <= distance_limit

    # [SNIPER] Em modo sniper: exige RSI extremo (< 35 ou > 65) em vez de apenas < 45 ou > 55.
    # Em mercado lateral, entra SÓ quando o preço está no extremo do range + RSI confirmando.
    rsi_buy_threshold = SNIPER_RANGING_RSI_EXTREME if SNIPER_MODE_ENABLED else 45.0
    rsi_sell_threshold = (100.0 - SNIPER_RANGING_RSI_EXTREME) if SNIPER_MODE_ENABLED else 55.0

    if technical_analysis.rsi_value <= rsi_buy_threshold and near_support:
        return Signal.LONG_REVERSAL
    if technical_analysis.rsi_value >= rsi_sell_threshold and near_resistance:
        return Signal.SHORT_REVERSAL
    return Signal.NEUTRAL


def _resolve_signal_blocks(signal: Signal, regime: MarketRegime, score: ConfluenceScore) -> dict[str, str]:
    if score.missing_components and len(score.missing_components) > len(CONFLUENCE_COMPONENT_NAMES) // 2:
        return {"data_incomplete": "dados incompletos reduziram a leitura de confluência"}
    if signal == Signal.NEUTRAL and regime == MarketRegime.VOLATILE:
        return {"volatility_guardrail": "volatilidade alta demais para entrada segura"}
    fib_score = score.components.get("fibonacci_pivot_proximity", 0.0)
    struct_score = score.components.get("structural_alignment", 0.0)
    if signal == Signal.NEUTRAL and fib_score < FIBONACCI_MIN_SCORE_FOR_ENTRY and struct_score < 0.30:
        return {"no_key_level": "preço distante de suporte, resistência, Fibonacci ou Pivô"}
    if signal == Signal.NEUTRAL:
        return {"low_confluence": "confluência insuficiente para liberar entrada"}
    return {}


def _build_signal_decision(
    symbol: str,
    signal: Signal,
    technical_analysis: TechnicalAnalysis,
    regime: MarketRegime,
    score: ConfluenceScore,
    blocks: dict[str, str],
    extra_metadata: dict[str, Any] | None = None,
) -> SignalDecision:
    rationale_parts = _build_rationale_parts(signal, regime, score, blocks)
    confidence = 0.0 if signal == Signal.NEUTRAL else _estimate_signal_confidence(technical_analysis, base_confidence=score.total * 100.0)
    threshold_used = _resolve_regime_threshold(technical_analysis, regime)
    opportunity_score = _build_opportunity_score(signal, regime, score, technical_analysis)
    profile_metadata = dict(technical_analysis.metadata.get("confluence_profile", {}))
    ranking_context = compute_ranking_context(technical_analysis, SignalDecision(symbol=symbol, signal=signal, reason="", confidence=confidence, metadata={"opportunity_score": opportunity_score}), regime) if signal != Signal.NEUTRAL else None
    metadata: dict[str, Any] = {
        "regime": regime.value,
        "raw_score": score.total,
        "score_components": score.components,
        "weights_used": score.weights_used,
        "rationale_parts": rationale_parts,
        "missing_components": list(score.missing_components),
        "threshold_used": threshold_used,
        "opportunity_score": opportunity_score,
        "profile_source": str(profile_metadata.get("source", "default")),
        **(extra_metadata or {}),
    }
    if ranking_context is not None:
        metadata["ranking_context"] = {
            "liquidity_score": ranking_context.liquidity_score,
            "risk_score": ranking_context.risk_score,
            "regime_score": ranking_context.regime_score,
            "structural_score": ranking_context.structural_score,
            "composite_rank_score": ranking_context.composite_rank_score,
            "rationale": ranking_context.rationale,
        }
    return SignalDecision(symbol=symbol, signal=signal, reason=build_rationale(signal, regime, score, blocks), confidence=confidence, metadata=metadata)


def _build_rationale_parts(signal: Signal, regime: MarketRegime, score: ConfluenceScore, blocks: dict[str, str]) -> list[str]:
    base_text = f"Mercado {_regime_label(regime)} — pontuação {score.total:.2f}."
    if "memory" in blocks:
        return [base_text, "Sem entrada: o aprendizado anterior indica risco para esse ativo agora."]
    if "psychology" in blocks:
        return [base_text, "Proteção ativa: muitas perdas seguidas — aguardando recuperação antes de entrar."]
    if "whale" in blocks:
        return [base_text, "Sem entrada: volume anormal detectado — possível movimentação atípica."]
    if "data_incomplete" in blocks:
        return [base_text, "Dados insuficientes para avaliar a entrada com segurança."]
    if signal == Signal.NEUTRAL and "volatility_guardrail" in blocks:
        return [base_text, "Mercado muito agitado agora — risco não compensa a entrada."]
    if signal == Signal.NEUTRAL and "no_key_level" in blocks:
        return [base_text, "Preço longe de zonas importantes de suporte ou resistência — sem entrada."]
    if signal == Signal.NEUTRAL:
        return [base_text, "Pontuação abaixo do mínimo — sem oportunidade clara no momento."]
    parts = [base_text, f"Destaques: {_top_component_phrase(score.components)}."]
    fib_score = score.components.get("fibonacci_pivot_proximity", 0.0)
    if fib_score >= 0.55:
        parts.append("Preço próximo a nível de Fibonacci ou Pivô.")
    elif "structural_alignment" in score.components and score.components["structural_alignment"] >= 0.55:
        parts.append("Preço próximo a suporte ou resistência estrutural.")
    return parts


def _top_component_phrase(components: dict[str, float]) -> str:
    sorted_components = sorted(components.items(), key=lambda item: item[1], reverse=True)
    top_labels = [_component_label(name) for name, _ in sorted_components[:2] if name]
    if not top_labels:
        return "alinhamento geral do contexto"
    if len(top_labels) == 1:
        return top_labels[0]
    return f"{top_labels[0]} e {top_labels[1]}"


def _component_label(component_name: str) -> str:
    labels = {
        "ema_structure": "alinhamento das médias",
        "slope_structure": "inclinação da tendência",
        "momentum_context": "momentum",
        "volume_confirmation": "volume",
        "rsi_context": "RSI",
        "structural_alignment": "alinhamento estrutural",
        "fibonacci_pivot_proximity": "proximidade a nível técnico",
    }
    return labels.get(component_name, component_name)


def _regime_label(regime: MarketRegime) -> str:
    labels = {
        MarketRegime.TRENDING: "em tendência",
        MarketRegime.RANGING: "andando de lado",
        MarketRegime.VOLATILE: "muito volátil",
    }
    return labels[regime]


def _score_from_metadata(metadata: dict[str, Any]) -> ConfluenceScore:
    return ConfluenceScore(
        total=float(metadata.get("raw_score", 0.0) or 0.0),
        components={str(name): float(value) for name, value in dict(metadata.get("score_components", {})).items()},
        weights_used={str(name): float(value) for name, value in dict(metadata.get("weights_used", {})).items()},
        missing_components=tuple(str(name) for name in metadata.get("missing_components", [])),
    )


def _clamp(value: float) -> float:
    return round(max(0.0, min(float(value), 1.0)), 4)


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    positive_weights = {name: max(float(value), 0.0) for name, value in weights.items()}
    denominator = sum(positive_weights.values())
    if denominator <= 0.0:
        return {name: 0.0 for name in positive_weights}
    return {name: round(value / denominator, 4) for name, value in positive_weights.items()}


def _build_opportunity_score(signal: Signal, regime: MarketRegime, score: ConfluenceScore, technical_analysis: TechnicalAnalysis) -> float:
    if signal == Signal.NEUTRAL:
        return 0.0
    regime_multiplier = {
        MarketRegime.TRENDING: 1.0,
        MarketRegime.RANGING: 0.75,
        MarketRegime.VOLATILE: 0.55,
    }[regime]
    volume_ratio = technical_analysis.volume_ratio if technical_analysis.volume_ratio is not None else 1.0
    volume_bonus = min(max(volume_ratio - 1.0, 0.0), 1.0) * 0.1
    return _clamp((score.total * regime_multiplier) + volume_bonus)


def _estimate_signal_confidence(technical_analysis: TechnicalAnalysis, base_confidence: float) -> float:
    confidence = base_confidence
    if technical_analysis.volume_snapshot and technical_analysis.volume_snapshot.spike_detected:
        confidence += 10.0
    if technical_analysis.candle_patterns:
        confidence += min(max(pattern.strength for pattern in technical_analysis.candle_patterns) / 5.0, 15.0)
    if technical_analysis.metadata.get("multi_test"):
        confidence += min(float(technical_analysis.metadata["multi_test"].get("strength", 0)) / 10.0, 10.0)
    if technical_analysis.structural_context is not None and technical_analysis.structural_context.rejection_signal:
        confidence += 8.0
    return min(confidence, 95.0)


def _score_structural_alignment(structural_context: Any, trend: str, regime: MarketRegime) -> float:
    """Converte o contexto estrutural em score de confluência 0-1.

    Para regime lateral, proximidade a um nível é positiva (mercado respeitando limites).
    Para regime tendencial, confirmação e rejeição no sentido da tendência são positivas.
    Para regime volátil, peso baixo mas confirmação a nível vale pontos.
    """
    base = structural_context.proximity_score * 0.5
    if structural_context.rejection_signal:
        base += 0.25
    if structural_context.confirmation_signal:
        base += 0.25
    if structural_context.level_test_count >= 3:
        base += min((structural_context.level_test_count - 2) * 0.05, 0.15)
    return _clamp(base)


def _score_fibonacci_pivot_proximity(technical_analysis: TechnicalAnalysis) -> float:
    """Calcula o score de proximidade a níveis de Fibonacci e Pivot Point.

    Score 0-1: quanto mais próximo de 0.382, 0.5 ou 0.618 (ou de S1/R1/PP),
    maior o score. Usa ATR como tolerância dinâmica.
    Retorna 0.0 quando dados são insuficientes.
    """
    current_price = (technical_analysis.current_bid + technical_analysis.current_ask) / 2.0
    atr = technical_analysis.atr_value or 0.0
    if atr <= 0.0 or current_price <= 0.0:
        return 0.0

    fib_tolerance = atr * FIBONACCI_PROXIMITY_ATR_FACTOR
    pivot_tolerance = atr * PIVOT_PROXIMITY_ATR_FACTOR

    # Pesos por nível Fibonacci — 0.618 e 0.382 são os mais confiáveis
    fib_importance = {"0.236": 0.45, "0.382": 0.90, "0.5": 0.80, "0.618": 1.00, "0.786": 0.65}
    best_score = 0.0

    for key, level_price in technical_analysis.fibonacci_levels.items():
        if level_price <= 0.0:
            continue
        dist = abs(current_price - level_price)
        if dist <= fib_tolerance:
            proximity = max(0.0, 1.0 - dist / fib_tolerance)
            score = proximity * fib_importance.get(key, 0.5)
            best_score = max(best_score, score)

    # Pivot levels diários — R1, S1 e PP são mais relevantes
    if technical_analysis.pivot_levels is not None:
        pivot_map = {
            "pp": (technical_analysis.pivot_levels.pivot, 0.80),
            "s1": (technical_analysis.pivot_levels.support_1, 0.90),
            "r1": (technical_analysis.pivot_levels.resistance_1, 0.90),
            "s2": (technical_analysis.pivot_levels.support_2, 0.75),
            "r2": (technical_analysis.pivot_levels.resistance_2, 0.75),
        }
        for _, (level_price, importance) in pivot_map.items():
            if level_price <= 0.0:
                continue
            dist = abs(current_price - level_price)
            if dist <= pivot_tolerance:
                proximity = max(0.0, 1.0 - dist / pivot_tolerance)
                score = proximity * importance
                best_score = max(best_score, score)

    return _clamp(best_score)


def compute_ranking_context(
    technical_analysis: TechnicalAnalysis,
    signal_decision: SignalDecision,
    regime: MarketRegime,
) -> RankingContext:
    """Calcula o contexto multidimensional de ranking para desempate entre ativos.

    Parâmetros:
        technical_analysis: Análise técnica consolidada do ativo.
        signal_decision: Decisão de sinal já calculada e adaptada.
        regime: Regime operacional classificado para o ativo.

    Retorno:
        Um RankingContext com scores individuais, score composto e rationale.
    """

    liquidity_score = _compute_liquidity_score(technical_analysis)
    risk_score = _compute_risk_score(technical_analysis)
    regime_score = _compute_regime_score(regime)
    structural_score = _compute_structural_score(technical_analysis, regime)
    opportunity_score = float(signal_decision.metadata.get("opportunity_score", 0.0) or 0.0)
    composite = (
        opportunity_score * RANKING_OPPORTUNITY_WEIGHT
        + liquidity_score * RANKING_LIQUIDITY_WEIGHT
        + risk_score * RANKING_RISK_WEIGHT
        + regime_score * RANKING_REGIME_WEIGHT
        + structural_score * RANKING_STRUCTURAL_WEIGHT
    )
    composite_rank_score = _clamp(composite)
    rationale = _build_ranking_rationale(
        technical_analysis.symbol,
        regime=regime,
        liquidity_score=liquidity_score,
        risk_score=risk_score,
        structural_score=structural_score,
        composite_rank_score=composite_rank_score,
    )
    return RankingContext(
        liquidity_score=liquidity_score,
        risk_score=risk_score,
        regime_score=regime_score,
        structural_score=structural_score,
        composite_rank_score=composite_rank_score,
        rationale=rationale,
    )


def _compute_liquidity_score(technical_analysis: TechnicalAnalysis) -> float:
    volume_ratio = technical_analysis.volume_ratio
    if volume_ratio is None:
        return 0.30
    return _clamp((volume_ratio - 0.8) / 1.2)


def _compute_risk_score(technical_analysis: TechnicalAnalysis) -> float:
    atr_pct = technical_analysis.atr_pct
    if atr_pct is None:
        return 0.50
    return _clamp(1.0 - (atr_pct / 0.003))


def _compute_regime_score(regime: MarketRegime) -> float:
    return {
        MarketRegime.TRENDING: 1.0,
        MarketRegime.RANGING: 0.65,
        MarketRegime.VOLATILE: 0.35,
    }[regime]


def _compute_structural_score(technical_analysis: TechnicalAnalysis, regime: MarketRegime) -> float:
    if technical_analysis.structural_context is None:
        return 0.25
    return _score_structural_alignment(technical_analysis.structural_context, technical_analysis.trend, regime)


def _build_ranking_rationale(
    symbol: str,
    regime: MarketRegime,
    liquidity_score: float,
    risk_score: float,
    structural_score: float,
    composite_rank_score: float,
) -> str:
    regime_label = _regime_label(regime)
    parts = [f"{symbol} {regime_label} — ranking {composite_rank_score:.2f}."]
    if liquidity_score >= 0.60:
        parts.append("Liquidez boa para operar.")
    elif liquidity_score <= 0.20:
        parts.append("Liquidez baixa.")
    if risk_score >= 0.70:
        parts.append("Volatilidade sob controle.")
    elif risk_score <= 0.30:
        parts.append("Alta volatilidade — risco elevado.")
    if structural_score >= 0.60:
        parts.append("Próximo a zona técnica importante.")
    return " ".join(parts)
