"""Rollback Guard — Fase 4 do iatrade.md.

Monitora continuamente os triggers de rollback para o modelo CHAMPION.
Quando qualquer trigger dispara, o motor deve agir como se o modelo estivesse inativo
(adjustment_active=False, heurística pura).

Quatro triggers de rollback (conforme iatrade.md Fase 4):
  1. CONSECUTIVE_LOSSES: 5+ losses consecutivos nas decisões model-assisted
  2. WINRATE_DROP: winrate dos últimos 7 dias cai > 15% vs BASE_WIN_RATE
  3. SHARPE_DROP: Sharpe simplificado cai > 10% vs baseline (heurístico)
  4. DRAWDOWN_EXCESS: drawdown acumulado excede 2× a média histórica

Dependências: ghost.config.settings, ghost.persistence.metrics.
Nunca lança exceção pública — rollback seguro por default em caso de falha.
"""

from __future__ import annotations

import logging
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from ghost.config.settings import (
    BASE_WIN_RATE,
    ROLLBACK_DRAWDOWN_MULTIPLIER,
    ROLLBACK_EVALUATION_WINDOW_DAYS,
    ROLLBACK_MAX_CONSECUTIVE_LOSSES,
    ROLLBACK_SHARPE_DROP_THRESHOLD,
    ROLLBACK_WINRATE_DROP_THRESHOLD,
)


class RollbackTrigger(str, Enum):
    """Causa do rollback automático."""

    NONE = "none"
    CONSECUTIVE_LOSSES = "consecutive_losses"
    WINRATE_DROP = "winrate_drop"
    SHARPE_DROP = "sharpe_drop"
    DRAWDOWN_EXCESS = "drawdown_excess"
    GUARD_ERROR = "guard_error"  # falhou ao calcular — rollback preventivo não aplicado


@dataclass(frozen=True)
class RollbackStatus:
    """Resultado da verificação de rollback."""

    should_rollback: bool
    trigger: RollbackTrigger
    detail: str
    checked_at: datetime


@dataclass
class RollbackGuard:
    """Verifica triggers de rollback e decide se modelo deve ser desativado.

    Uso:
        guard = RollbackGuard(base_path=data_dir)
        status = guard.check()
        if status.should_rollback:
            logger.warning("ROLLBACK ATIVADO: %s — %s", status.trigger, status.detail)
            # desabilitar challenger_adjuster até próximo ciclo de promoção

    Qualquer falha interna → retorna RollbackStatus(should_rollback=False, trigger=GUARD_ERROR).
    Não bloqueia o motor.
    """

    base_path: Path
    baseline_winrate: float = BASE_WIN_RATE
    max_consecutive_losses: int = ROLLBACK_MAX_CONSECUTIVE_LOSSES
    winrate_drop_threshold: float = ROLLBACK_WINRATE_DROP_THRESHOLD
    sharpe_drop_threshold: float = ROLLBACK_SHARPE_DROP_THRESHOLD
    drawdown_multiplier: float = ROLLBACK_DRAWDOWN_MULTIPLIER
    evaluation_window_days: int = ROLLBACK_EVALUATION_WINDOW_DAYS
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ghost"))

    def check(self) -> RollbackStatus:
        """Executa todos os checks. Nunca lança exceção.

        Retorno:
            RollbackStatus com o primeiro trigger encontrado (ou NONE).
        """
        try:
            return self._check()
        except Exception:
            self.logger.warning("rollback_guard falhou ao verificar triggers", exc_info=True)
            return RollbackStatus(
                should_rollback=False,
                trigger=RollbackTrigger.GUARD_ERROR,
                detail="falha interna no guard — sem ação preventiva",
                checked_at=datetime.now(tz=UTC),
            )

    def _check(self) -> RollbackStatus:
        rows = self._load_labeled_challenger_rows()
        now = datetime.now(tz=UTC)

        # Trigger 1 — consecutive losses (model-assisted only)
        status = self._check_consecutive_losses(rows, now)
        if status.should_rollback:
            return status

        # Trigger 2 — winrate drop (últimos N dias, model-assisted)
        status = self._check_winrate_drop(rows, now)
        if status.should_rollback:
            return status

        # Trigger 3 — Sharpe drop (todos os labeled, últimos N dias)
        status = self._check_sharpe_drop(rows, now)
        if status.should_rollback:
            return status

        # Trigger 4 — drawdown excess (model-assisted)
        status = self._check_drawdown_excess(rows, now)
        if status.should_rollback:
            return status

        return RollbackStatus(
            should_rollback=False,
            trigger=RollbackTrigger.NONE,
            detail="nenhum trigger ativado",
            checked_at=now,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Trigger 1 — perdas consecutivas
    # ──────────────────────────────────────────────────────────────────────────

    def _check_consecutive_losses(
        self, rows: list[dict[str, Any]], now: datetime
    ) -> RollbackStatus:
        """Conta o número de losses consecutivos mais recentes no conjunto model-assisted."""
        model_labeled = [
            r for r in rows
            if r.get("adjustment_active") and r.get("actual_label") is not None
        ]
        # ordena do mais recente ao mais antigo
        model_labeled.sort(key=lambda r: r.get("logged_at", ""), reverse=True)

        streak = 0
        for row in model_labeled:
            if row["actual_label"] == 0:  # LOSS
                streak += 1
            else:
                break  # WIN quebra a sequência

        if streak >= self.max_consecutive_losses:
            return RollbackStatus(
                should_rollback=True,
                trigger=RollbackTrigger.CONSECUTIVE_LOSSES,
                detail=f"{streak} losses consecutivos (threshold: {self.max_consecutive_losses})",
                checked_at=now,
            )
        return RollbackStatus(
            should_rollback=False,
            trigger=RollbackTrigger.NONE,
            detail=f"streak atual: {streak}",
            checked_at=now,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Trigger 2 — queda de winrate
    # ──────────────────────────────────────────────────────────────────────────

    def _check_winrate_drop(
        self, rows: list[dict[str, Any]], now: datetime
    ) -> RollbackStatus:
        """Compara winrate dos últimos N dias vs BASE_WIN_RATE."""
        cutoff = now - timedelta(days=self.evaluation_window_days)
        recent = [
            r for r in rows
            if r.get("adjustment_active")
            and r.get("actual_label") is not None
            and r.get("logged_at", "") >= cutoff.isoformat()
        ]
        if len(recent) < 5:  # dados insuficientes — não dispara
            return RollbackStatus(
                should_rollback=False,
                trigger=RollbackTrigger.NONE,
                detail=f"dados insuficientes para winrate ({len(recent)} < 5)",
                checked_at=now,
            )

        wins = sum(1 for r in recent if r["actual_label"] == 1)
        recent_wr = wins / len(recent)
        threshold = self.baseline_winrate * (1.0 - self.winrate_drop_threshold)

        if recent_wr < threshold:
            return RollbackStatus(
                should_rollback=True,
                trigger=RollbackTrigger.WINRATE_DROP,
                detail=(
                    f"winrate recente {recent_wr:.2%} < threshold {threshold:.2%} "
                    f"(base {self.baseline_winrate:.2%} - {self.winrate_drop_threshold:.0%})"
                ),
                checked_at=now,
            )
        return RollbackStatus(
            should_rollback=False,
            trigger=RollbackTrigger.NONE,
            detail=f"winrate recente ok: {recent_wr:.2%} (threshold: {threshold:.2%})",
            checked_at=now,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Trigger 3 — queda de Sharpe
    # ──────────────────────────────────────────────────────────────────────────

    def _check_sharpe_drop(
        self, rows: list[dict[str, Any]], now: datetime
    ) -> RollbackStatus:
        """Compara Sharpe simplificado (label binário como retorno) entre modelo e heurística."""
        cutoff = now - timedelta(days=self.evaluation_window_days)
        recent = [
            r for r in rows
            if r.get("actual_label") is not None
            and r.get("logged_at", "") >= cutoff.isoformat()
        ]
        if len(recent) < 10:
            return RollbackStatus(
                should_rollback=False,
                trigger=RollbackTrigger.NONE,
                detail=f"dados insuficientes para Sharpe ({len(recent)} < 10)",
                checked_at=now,
            )

        model_rows = [r for r in recent if r.get("adjustment_active")]
        heuristic_rows = [r for r in recent if not r.get("adjustment_active")]

        def _sharpe(rows_: list[dict]) -> float | None:
            if len(rows_) < 3:
                return None
            returns = [float(r["actual_label"]) * 2.0 - 1.0 for r in rows_]  # WIN→+1, LOSS→-1
            mean = sum(returns) / len(returns)
            try:
                std = statistics.stdev(returns)
            except statistics.StatisticsError:
                return None
            return mean / std if std > 0 else 0.0

        model_sharpe = _sharpe(model_rows)
        heuristic_sharpe = _sharpe(heuristic_rows)

        if model_sharpe is None or heuristic_sharpe is None:
            return RollbackStatus(
                should_rollback=False,
                trigger=RollbackTrigger.NONE,
                detail="Sharpe incalculável (dados insuficientes em algum grupo)",
                checked_at=now,
            )

        # rollback se o Sharpe do modelo caiu > threshold vs heurística
        if heuristic_sharpe > 0 and model_sharpe < heuristic_sharpe * (1.0 - self.sharpe_drop_threshold):
            return RollbackStatus(
                should_rollback=True,
                trigger=RollbackTrigger.SHARPE_DROP,
                detail=(
                    f"Sharpe modelo {model_sharpe:.3f} < "
                    f"{1.0 - self.sharpe_drop_threshold:.0%} × heurística {heuristic_sharpe:.3f}"
                ),
                checked_at=now,
            )
        return RollbackStatus(
            should_rollback=False,
            trigger=RollbackTrigger.NONE,
            detail=f"Sharpe ok: modelo={model_sharpe:.3f} heurística={heuristic_sharpe:.3f}",
            checked_at=now,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Trigger 4 — drawdown excess
    # ──────────────────────────────────────────────────────────────────────────

    def _check_drawdown_excess(
        self, rows: list[dict[str, Any]], now: datetime
    ) -> RollbackStatus:
        """Compara drawdown intraday atual vs média histórica (model-assisted)."""
        model_labeled = [
            r for r in rows
            if r.get("adjustment_active") and r.get("actual_label") is not None
        ]
        if len(model_labeled) < 10:
            return RollbackStatus(
                should_rollback=False,
                trigger=RollbackTrigger.NONE,
                detail=f"dados insuficientes para drawdown ({len(model_labeled)} < 10)",
                checked_at=now,
            )

        model_labeled.sort(key=lambda r: r.get("logged_at", ""))
        returns = [float(r["actual_label"]) * 2.0 - 1.0 for r in model_labeled]

        # calcula drawdown por janela de 10 trades
        window = 10
        drawdowns = []
        for i in range(len(returns) - window + 1):
            window_returns = returns[i : i + window]
            cumulative = []
            acc = 0.0
            for ret in window_returns:
                acc += ret
                cumulative.append(acc)
            peak = max(cumulative)
            drawdown = peak - min(cumulative[cumulative.index(peak) :])
            drawdowns.append(drawdown)

        if not drawdowns:
            return RollbackStatus(
                should_rollback=False, trigger=RollbackTrigger.NONE,
                detail="sem drawdown calculável", checked_at=now,
            )

        current_dd = drawdowns[-1]
        historical_avg = sum(drawdowns[:-1]) / len(drawdowns[:-1]) if len(drawdowns) > 1 else drawdowns[0]

        if historical_avg > 0 and current_dd > self.drawdown_multiplier * historical_avg:
            return RollbackStatus(
                should_rollback=True,
                trigger=RollbackTrigger.DRAWDOWN_EXCESS,
                detail=(
                    f"drawdown atual {current_dd:.2f} > "
                    f"{self.drawdown_multiplier}× média histórica {historical_avg:.2f}"
                ),
                checked_at=now,
            )
        return RollbackStatus(
            should_rollback=False,
            trigger=RollbackTrigger.NONE,
            detail=f"drawdown ok: atual={current_dd:.2f} histórico={historical_avg:.2f}",
            checked_at=now,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────────────

    def _load_labeled_challenger_rows(self) -> list[dict[str, Any]]:
        """Carrega challenger_log JOIN labeled_decisions diretamente por SQLite."""
        db_path = self.base_path / "metrics.sqlite3"
        if not db_path.exists():
            return []
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT cl.decision_id, cl.symbol, cl.adjustment_active,
                       cl.original_score, cl.adjusted_score, cl.model_probability,
                       cl.k_value, cl.decision_source, cl.logged_at,
                       ld.label AS actual_label
                FROM challenger_log cl
                LEFT JOIN labeled_decisions ld ON ld.decision_id = cl.decision_id
                ORDER BY cl.logged_at DESC
                LIMIT 10000
                """
            ).fetchall()
        return [dict(r) for r in rows]
