"""Este módulo faz trailing stop e decisão de fechamento técnico e não abre novas ordens nem calcula sinal de entrada.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from ghost.config.settings import (
    AI_TRADE_MONITOR_BREAKEVEN_ATR_MULT,
    AI_TRADE_MONITOR_LOCK_PROFIT_ATR_MULT,
    AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR,
    DAILY_TARGET_PCT,
    MARKET_INSTABILITY_SPREAD_THRESHOLD,
    TECHNICAL_LEVEL_EXIT_ATR_FACTOR,
    TRAILING_MIN_HOLD_SECONDS,
    TRAILING_MIN_PROFIT_DISTANCE,
)
from ghost.core.models import AccountSnapshot, ExitReason, PositionSnapshot, TechnicalAnalysis


@dataclass(frozen=True)
class TrailingDecision:
    """Representa a decisão de trailing e fechamento para uma posição aberta."""

    should_close: bool
    exit_reason: ExitReason | None
    reason: str
    new_stop_loss_price: float | None = None
    new_take_profit_price: float | None = None


@dataclass
class TrailingManager:
    """Mantém o melhor preço por ticket e decide o manejo das posições abertas.

    Implementa trailing em 3 patamares baseados em ATR:

    Patamar 1 — Breakeven (1× ATR de lucro):
        SL move para o preço de entrada. O trade não pode mais fechar no vermelho.

    Patamar 2 — Travar parcial (2× ATR de lucro):
        SL move para 50% do caminho percorrido. Trava metade do lucro.

    Patamar 3 — Trailing ativo (3× ATR de lucro):
        SL segue o preço mantendo distância de 1× ATR. Deixa o lucro correr.

    Sem patamares: NÃO fecha posições por pequenas flutuações de spread.
    Fecha apenas quando o preço volta ao SL ATR-baseado.
    """

    best_price_by_ticket: dict[int, float] = field(default_factory=dict)
    # Rastreia o patamar atingido por ticket: 0=nenhum, 1=BE, 2=lock, 3=trailing
    patamar_by_ticket: dict[int, int] = field(default_factory=dict)

    def evaluate_position(
        self,
        position_snapshot: PositionSnapshot,
        technical_analysis: TechnicalAnalysis,
        now: datetime | None = None,
    ) -> TrailingDecision:
        """Avalia se uma posição deve ser mantida, ajustada ou encerrada.

        Parâmetros:
            position_snapshot: Posição aberta em avaliação.
            technical_analysis: Contexto técnico do símbolo no ciclo atual.
            now: Horário corrente opcional.

        Retorno:
            A decisão de trailing e saída para a posição.
        """
        reference_time = now or datetime.now(tz=UTC)
        hold_seconds = (reference_time - position_snapshot.open_time).total_seconds()
        if hold_seconds < TRAILING_MIN_HOLD_SECONDS:
            return TrailingDecision(False, None, "posição ainda no tempo mínimo de hold")

        best_price = self._update_best_price(position_snapshot)
        atr = technical_analysis.atr_value or 0.0

        # ── Gate de spread: só fecha por instabilidade se houver lucro real ───
        spread = abs(technical_analysis.current_ask - technical_analysis.current_bid)
        if spread > MARKET_INSTABILITY_SPREAD_THRESHOLD and position_snapshot.profit > 0:
            return TrailingDecision(True, ExitReason.MARKET_INSTABILITY, "spread acima do limiar com posição lucrativa")

        # ── Distância de lucro atual vs melhor preço ─────────────────────────
        max_profit_distance, current_profit_distance = self._profit_distances(position_snapshot, best_price)

        # ── Patamar ATR: só avalia trailing quando lucro mínimo for real ──────
        # Usa ATR como unidade de medida — se ATR=0, usa TRAILING_MIN_PROFIT_DISTANCE
        atr_unit = atr if atr > 0 else TRAILING_MIN_PROFIT_DISTANCE

        be_threshold   = atr_unit * AI_TRADE_MONITOR_BREAKEVEN_ATR_MULT   # 1× ATR
        lock_threshold = atr_unit * AI_TRADE_MONITOR_LOCK_PROFIT_ATR_MULT  # 2× ATR
        trail_threshold = atr_unit * 3.0                                   # 3× ATR

        ticket = position_snapshot.ticket
        current_patamar = self.patamar_by_ticket.get(ticket, 0)

        # ── Patamar 3: trailing ativo (≥ 3× ATR de lucro máximo) ─────────────
        if max_profit_distance >= trail_threshold:
            if current_patamar < 3:
                self.patamar_by_ticket[ticket] = 3
            # SL segue o preço a 1× ATR de distância
            new_sl = self._compute_trailing_sl(position_snapshot, atr_unit)
            current_sl = position_snapshot.stop_loss_price or 0.0
            sl_improved = (
                (position_snapshot.side.value == "buy"  and new_sl > current_sl) or
                (position_snapshot.side.value == "sell" and new_sl < current_sl and new_sl > 0)
            )
            if sl_improved:
                return TrailingDecision(
                    should_close=False,
                    exit_reason=None,
                    reason=f"trailing ativo: SL movido para {new_sl:.5f} (preço - 1×ATR)",
                    new_stop_loss_price=new_sl,
                    new_take_profit_price=position_snapshot.take_profit_price,
                )
            # SL já foi colocado — verifica se o preço voltou ao SL
            if current_profit_distance < 0 and abs(current_profit_distance) >= atr_unit * 0.5:
                return TrailingDecision(True, ExitReason.TRAILING_STOP, "trailing: reversão após máxima — fechando com lucro travado")
            return TrailingDecision(False, None, "trailing ativo — aguardando movimento favorável")

        # ── Patamar 2: travar 50% do lucro (≥ 2× ATR) ────────────────────────
        if max_profit_distance >= lock_threshold:
            if current_patamar < 2:
                self.patamar_by_ticket[ticket] = 2
                lock_sl = self._compute_lock_sl(position_snapshot, max_profit_distance)
                if lock_sl is not None:
                    return TrailingDecision(
                        should_close=False,
                        exit_reason=None,
                        reason=f"patamar 2: SL travado em 50% do lucro ({lock_sl:.5f})",
                        new_stop_loss_price=lock_sl,
                        new_take_profit_price=position_snapshot.take_profit_price,
                    )

        # ── Patamar 1: breakeven (≥ 1× ATR) ──────────────────────────────────
        if max_profit_distance >= be_threshold:
            if current_patamar < 1:
                self.patamar_by_ticket[ticket] = 1
                be_price = position_snapshot.entry_price
                current_sl = position_snapshot.stop_loss_price or 0.0
                sl_needs_move = (
                    (position_snapshot.side.value == "buy"  and be_price > current_sl) or
                    (position_snapshot.side.value == "sell" and (current_sl == 0.0 or be_price < current_sl))
                )
                if sl_needs_move:
                    return TrailingDecision(
                        should_close=False,
                        exit_reason=None,
                        reason=f"patamar 1: SL movido para breakeven ({be_price:.5f})",
                        new_stop_loss_price=be_price,
                        new_take_profit_price=position_snapshot.take_profit_price,
                    )

        # ── Saída por nível técnico (resistência/suporte) ─────────────────────
        # Só fecha no nível técnico quando o lucro já justifica (≥ 1× ATR de distância percorrida).
        # Evita fechar com micro-lucro em testes de suporte/resistência que depois continuam.
        atr_buffer = max(atr * TECHNICAL_LEVEL_EXIT_ATR_FACTOR, TRAILING_MIN_PROFIT_DISTANCE)
        min_profit_for_level_exit = atr_unit  # exige pelo menos 1× ATR de lucro em distância
        if position_snapshot.side.value == "buy":
            if (
                technical_analysis.current_bid >= technical_analysis.resistance_level - atr_buffer
                and position_snapshot.profit > 0
                and current_profit_distance >= min_profit_for_level_exit
            ):
                return TrailingDecision(True, ExitReason.RESISTANCE_LEVEL, f"preço alcançou resistência com lucro sólido ({current_profit_distance:.5f} >= {min_profit_for_level_exit:.5f})")
        else:
            if (
                technical_analysis.current_ask <= technical_analysis.support_level + atr_buffer
                and position_snapshot.profit > 0
                and current_profit_distance >= min_profit_for_level_exit
            ):
                return TrailingDecision(True, ExitReason.SUPPORT_LEVEL, f"preço alcançou suporte com lucro sólido ({current_profit_distance:.5f} >= {min_profit_for_level_exit:.5f})")

        return TrailingDecision(False, None, "nenhuma ação de trailing necessária")

    def should_close_all_for_daily_target(self, account_snapshot: AccountSnapshot, open_positions: list[PositionSnapshot]) -> bool:
        """Verifica se a meta diária foi atingida e todas as posições devem ser fechadas.

        Parâmetros:
            account_snapshot: Snapshot da conta corrente.
            open_positions: Lista de posições abertas.

        Retorno:
            True quando a soma do lucro aberto atinge a meta diária; False caso contrário.
        """
        if not open_positions or account_snapshot.balance <= 0:
            return False
        total_open_profit = sum(position.profit for position in open_positions)
        daily_target_value = account_snapshot.balance * (DAILY_TARGET_PCT / 100.0)
        return total_open_profit >= daily_target_value

    def _update_best_price(self, position_snapshot: PositionSnapshot) -> float:
        ticket = position_snapshot.ticket
        current_price = position_snapshot.current_price
        best_price = self.best_price_by_ticket.get(ticket, position_snapshot.entry_price)
        if position_snapshot.side.value == "buy":
            best_price = max(best_price, current_price)
        else:
            best_price = min(best_price, current_price)
        self.best_price_by_ticket[ticket] = best_price
        return best_price

    def _compute_trailing_sl(self, position_snapshot: PositionSnapshot, atr_unit: float) -> float:
        """Calcula o SL de trailing a 1× ATR do preço atual."""
        if position_snapshot.side.value == "buy":
            return position_snapshot.current_price - atr_unit
        return position_snapshot.current_price + atr_unit

    def _compute_lock_sl(self, position_snapshot: PositionSnapshot, max_profit_distance: float) -> float | None:
        """Calcula o SL que trava 50% do lucro máximo atingido."""
        lock_distance = max_profit_distance * AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR
        if position_snapshot.side.value == "buy":
            lock_price = position_snapshot.entry_price + lock_distance
            current_sl = position_snapshot.stop_loss_price or 0.0
            if lock_price > current_sl:
                return lock_price
        else:
            lock_price = position_snapshot.entry_price - lock_distance
            current_sl = position_snapshot.stop_loss_price or (position_snapshot.entry_price * 10)
            if lock_price < current_sl:
                return lock_price
        return None

    @staticmethod
    def _profit_distances(position_snapshot: PositionSnapshot, best_price: float) -> tuple[float, float]:
        if position_snapshot.side.value == "buy":
            max_profit_distance = best_price - position_snapshot.entry_price
            current_profit_distance = position_snapshot.current_price - position_snapshot.entry_price
        else:
            max_profit_distance = position_snapshot.entry_price - best_price
            current_profit_distance = position_snapshot.entry_price - position_snapshot.current_price
        return max_profit_distance, current_profit_distance
