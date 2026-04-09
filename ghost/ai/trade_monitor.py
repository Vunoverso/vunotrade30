"""Monitor inteligente de trades abertos com autoridade de fechar ou ajustar stops.

Não usa LLM externo — decide com base nos indicadores técnicos atualizados a cada ciclo.
Roda após o TrailingManager; só atua se o trailing não tomou decisão.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ghost.config.settings import (
    AI_TRADE_MONITOR_BREAKEVEN_ATR_MULT,
    AI_TRADE_MONITOR_ENABLED,
    AI_TRADE_MONITOR_LOCK_PROFIT_ATR_MULT,
    AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR,
    JSON_LOGGER_NAME,
)
from ghost.core.models import ExitReason, OrderSide, PositionSnapshot, TechnicalAnalysis

import logging

LOGGER = logging.getLogger(JSON_LOGGER_NAME)


@dataclass(frozen=True)
class TradeMonitorDecision:
    """Decisão do monitor de trade para uma posição aberta."""

    should_close: bool = False
    exit_reason: ExitReason | None = None
    new_stop_loss_price: float | None = None
    new_take_profit_price: float | None = None
    reason: str = ""
    metadata: dict = field(default_factory=dict)


class TradeMonitorAI:
    """Analisa trades abertos a cada ciclo e decide fechar ou mover stops.

    Regras aplicadas em ordem de prioridade:

    1. FECHAR — EMA200 inverteu contra o trade (ex: compra e preço cruzou para baixo da EMA200).
    2. FECHAR — Divergência RSI bearish em compra ou bullish em venda.
    3. FECHAR — Preço atingiu swing high/low estrutural contrário (barreira confirmada).
    4. MOVER SL — Breakeven: lucro ≥ 1× ATR_H4 → SL para ponto de entrada.
    5. MOVER SL — Travar parcial: lucro ≥ 2× ATR_H4 → SL para entry + 50% do caminho.
    """

    def evaluate(
        self,
        position: PositionSnapshot,
        ta: TechnicalAnalysis,
    ) -> TradeMonitorDecision:
        """Avalia a posição e retorna a decisão do monitor.

        Parâmetros:
            position: Snapshot atual da posição aberta.
            ta: Análise técnica atualizada do símbolo.

        Retorno:
            TradeMonitorDecision com ação a tomar (ou nenhuma).
        """
        if not AI_TRADE_MONITOR_ENABLED:
            return TradeMonitorDecision(reason="monitor_desabilitado")

        is_long = position.side == OrderSide.BUY
        current_price = ta.current_bid if is_long else ta.current_ask
        atr_ref = ta.atr_h4 or ta.atr_value  # prefere H4; cai para H1 se indisponível

        # ── 1. EMA200 inverteu contra o trade ───────────────────────────────
        if ta.ema200_value is not None:
            if is_long and current_price < ta.ema200_value:
                LOGGER.info(
                    "monitor IA: fechar compra — preço cruzou abaixo da EMA200",
                    extra={"context": {"symbol": ta.symbol, "ticket": position.ticket}},
                )
                return TradeMonitorDecision(
                    should_close=True,
                    exit_reason=ExitReason.RESISTANCE_LEVEL,
                    reason="ema200_cruzou_abaixo_em_compra",
                    metadata={"ema200": ta.ema200_value, "price": current_price},
                )
            if not is_long and current_price > ta.ema200_value:
                LOGGER.info(
                    "monitor IA: fechar venda — preço cruzou acima da EMA200",
                    extra={"context": {"symbol": ta.symbol, "ticket": position.ticket}},
                )
                return TradeMonitorDecision(
                    should_close=True,
                    exit_reason=ExitReason.SUPPORT_LEVEL,
                    reason="ema200_cruzou_acima_em_venda",
                    metadata={"ema200": ta.ema200_value, "price": current_price},
                )

        # ── 2. Divergência RSI contra o trade ────────────────────────────────
        if ta.rsi_divergence == "bearish" and is_long:
            LOGGER.info(
                "monitor IA: fechar compra — divergência RSI bearish",
                extra={"context": {"symbol": ta.symbol, "ticket": position.ticket}},
            )
            return TradeMonitorDecision(
                should_close=True,
                exit_reason=ExitReason.RESISTANCE_LEVEL,
                reason="rsi_divergencia_bearish_em_compra",
                metadata={"rsi_divergence": "bearish"},
            )
        if ta.rsi_divergence == "bullish" and not is_long:
            LOGGER.info(
                "monitor IA: fechar venda — divergência RSI bullish",
                extra={"context": {"symbol": ta.symbol, "ticket": position.ticket}},
            )
            return TradeMonitorDecision(
                should_close=True,
                exit_reason=ExitReason.SUPPORT_LEVEL,
                reason="rsi_divergencia_bullish_em_venda",
                metadata={"rsi_divergence": "bullish"},
            )

        # ── 3. Preço bateu em swing estrutural contrário ──────────────────────
        tolerance = atr_ref * 0.3 if atr_ref else 0.0
        if is_long and ta.swing_highs:
            nearest_high = min(ta.swing_highs, key=lambda h: abs(h - current_price))
            if current_price >= nearest_high - tolerance and position.profit > 0:
                LOGGER.info(
                    "monitor IA: fechar compra — próximo de swing high com lucro",
                    extra={"context": {"symbol": ta.symbol, "ticket": position.ticket, "swing_high": nearest_high}},
                )
                return TradeMonitorDecision(
                    should_close=True,
                    exit_reason=ExitReason.RESISTANCE_LEVEL,
                    reason="preco_no_swing_high_com_lucro",
                    metadata={"swing_high": nearest_high},
                )
        if not is_long and ta.swing_lows:
            nearest_low = min(ta.swing_lows, key=lambda l: abs(l - current_price))
            if current_price <= nearest_low + tolerance and position.profit > 0:
                LOGGER.info(
                    "monitor IA: fechar venda — próximo de swing low com lucro",
                    extra={"context": {"symbol": ta.symbol, "ticket": position.ticket, "swing_low": nearest_low}},
                )
                return TradeMonitorDecision(
                    should_close=True,
                    exit_reason=ExitReason.SUPPORT_LEVEL,
                    reason="preco_no_swing_low_com_lucro",
                    metadata={"swing_low": nearest_low},
                )

        # ── 4 & 5. Gestão de SL (breakeven / travar lucro parcial) ───────────
        if atr_ref and atr_ref > 0 and position.entry_price > 0:
            profit_distance = abs(current_price - position.entry_price)
            breakeven_threshold = atr_ref * AI_TRADE_MONITOR_BREAKEVEN_ATR_MULT
            lock_threshold = atr_ref * AI_TRADE_MONITOR_LOCK_PROFIT_ATR_MULT
            current_sl = position.stop_loss_price

            if profit_distance >= lock_threshold:
                # Travar parcial: SL vai para entry + 50% do caminho percorrido
                lock_sl = (
                    position.entry_price + profit_distance * AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR
                    if is_long
                    else position.entry_price - profit_distance * AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR
                )
                # Só mover se o novo SL for melhor que o atual
                should_move = (
                    (is_long and (current_sl is None or lock_sl > current_sl))
                    or (not is_long and (current_sl is None or lock_sl < current_sl))
                )
                if should_move:
                    LOGGER.info(
                        "monitor IA: mover SL para travar lucro parcial",
                        extra={"context": {"symbol": ta.symbol, "ticket": position.ticket, "novo_sl": lock_sl}},
                    )
                    return TradeMonitorDecision(
                        new_stop_loss_price=round(lock_sl, 5),
                        reason="sl_travando_lucro_parcial",
                        metadata={"profit_distance": profit_distance, "atr_h4": atr_ref},
                    )

            elif profit_distance >= breakeven_threshold:
                # Breakeven: SL para o preço de entrada
                be_sl = position.entry_price
                should_move = (
                    (is_long and (current_sl is None or be_sl > current_sl))
                    or (not is_long and (current_sl is None or be_sl < current_sl))
                )
                if should_move:
                    LOGGER.info(
                        "monitor IA: mover SL para breakeven",
                        extra={"context": {"symbol": ta.symbol, "ticket": position.ticket, "breakeven": be_sl}},
                    )
                    return TradeMonitorDecision(
                        new_stop_loss_price=round(be_sl, 5),
                        reason="sl_movido_para_breakeven",
                        metadata={"profit_distance": profit_distance, "atr_h4": atr_ref},
                    )

        return TradeMonitorDecision(reason="sem_acao")
