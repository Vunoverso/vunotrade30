"""Este módulo implementa validação walk-forward temporal e critérios de promoção de modelos ML.

Responsabilidades: split temporal, métricas por janela, verificação de critérios de governança.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models, ghost.ml.baseline_model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from ghost.config.settings import (
    MODEL_PROMOTION_MAX_DRAWDOWN_WORSENING_PCT,
    MODEL_PROMOTION_MAX_SHARPE_DROP_PCT,
    MODEL_PROMOTION_MIN_LABELED_DECISIONS,
    MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS,
)
from ghost.core.models import (
    DecisionLabel,
    LabeledDecision,
    ModelPromotionManifest,
    WalkForwardMetrics,
)
from ghost.ml.baseline_model import WinRateBaselineModel


def compute_sharpe(returns: list[float]) -> float | None:
    """Calcula o índice de Sharpe simplificado de uma série de retornos.

    Parâmetros:
        returns: Lista de retornos por posição (+1 win, -1 loss, 0 neutro).

    Retorno:
        Sharpe estimado ou None quando desvio padrão é zero ou série vazia.
    """
    n = len(returns)
    if n < 2:
        return None
    mean = sum(returns) / n
    variance = sum((r - mean) ** 2 for r in returns) / (n - 1)
    if variance <= 0.0:
        return None
    return (mean / math.sqrt(variance)) * math.sqrt(n)


def compute_max_drawdown(returns: list[float]) -> float | None:
    """Calcula o drawdown máximo a partir de uma série de retornos.

    Parâmetros:
        returns: Lista de retornos por posição.

    Retorno:
        Drawdown máximo como valor positivo (ex: 2.0 = 2 unidades de perda) ou None se vazia.
    """
    if not returns:
        return None
    cumsum = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in returns:
        cumsum += r
        if cumsum > peak:
            peak = cumsum
        dd = peak - cumsum
        if dd > max_dd:
            max_dd = dd
    return max_dd


@dataclass
class WalkForwardValidator:
    """Valida modelos ML com splits temporais walk-forward expansivos."""

    n_windows: int = 3

    def validate(
        self,
        labeled_decisions: list[LabeledDecision],
        model_factory: Callable[[], WinRateBaselineModel] | None = None,
    ) -> list[WalkForwardMetrics]:
        """Executa validação walk-forward e retorna métricas por janela.

        Parâmetros:
            labeled_decisions: Decisões rotuladas — apenas as com snapshot são usadas.
            model_factory: Fábrica opcional de modelos; usa WinRateBaselineModel por padrão.

        Retorno:
            Lista de WalkForwardMetrics, uma por janela processada com sucesso.
            Retorna lista vazia quando não há dados suficientes.
        """
        if model_factory is None:
            model_factory = WinRateBaselineModel

        usable = sorted(
            [d for d in labeled_decisions if d.snapshot is not None],
            key=lambda d: d.labeled_at,
        )

        n = len(usable)
        step = n // (self.n_windows + 1)
        if step < 2:
            return []

        results: list[WalkForwardMetrics] = []

        for w in range(self.n_windows):
            test_start_idx = (w + 1) * step
            test_end_idx = min(test_start_idx + step, n)
            train_end_idx = test_start_idx

            if train_end_idx < 1 or test_end_idx <= test_start_idx:
                continue

            train_set = usable[0:train_end_idx]
            test_set = usable[test_start_idx:test_end_idx]

            model = model_factory()
            model.fit(
                [d.snapshot for d in train_set],  # type: ignore[misc]
                [d.label for d in train_set],
            )

            y_true = [d.label for d in test_set]
            y_pred = [
                DecisionLabel.WIN if model.predict_proba_win(d.snapshot) >= 0.5 else DecisionLabel.LOSS  # type: ignore[arg-type]
                for d in test_set
            ]

            n_correct = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp)
            accuracy = n_correct / len(y_true) if y_true else 0.0
            win_rate_predicted = sum(1 for yp in y_pred if yp == DecisionLabel.WIN) / len(y_pred) if y_pred else 0.0

            model_returns: list[float] = []
            for yt, yp in zip(y_true, y_pred):
                if yp == DecisionLabel.WIN:
                    model_returns.append(1.0 if yt == DecisionLabel.WIN else -1.0)

            results.append(
                WalkForwardMetrics(
                    window_index=w,
                    train_start=usable[0].labeled_at,
                    train_end=usable[train_end_idx - 1].labeled_at,
                    test_start=usable[test_start_idx].labeled_at,
                    test_end=usable[test_end_idx - 1].labeled_at,
                    train_samples=len(train_set),
                    test_samples=len(test_set),
                    accuracy=accuracy,
                    win_rate_predicted=win_rate_predicted,
                    sharpe_ratio=compute_sharpe(model_returns),
                    max_drawdown_pct=compute_max_drawdown(model_returns),
                )
            )

        return results

    def meets_promotion_criteria(
        self,
        metrics: list[WalkForwardMetrics],
        n_total_decisions: int,
        champion: ModelPromotionManifest | None = None,
        min_n_decisions: int = MODEL_PROMOTION_MIN_LABELED_DECISIONS,
        min_windows: int = MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS,
        max_sharpe_drop_pct: float = MODEL_PROMOTION_MAX_SHARPE_DROP_PCT,
        max_drawdown_worsening_pct: float = MODEL_PROMOTION_MAX_DRAWDOWN_WORSENING_PCT,
    ) -> tuple[bool, dict[str, Any]]:
        """Verifica se os critérios de promoção são atendidos.

        Critérios avaliados:
        1. n_labeled_decisions >= min_n_decisions
        2. n_walk_forward_windows >= min_windows
        3. Sharpe médio >= champion_sharpe * (1 - max_sharpe_drop_pct) — quando campeão existe
        4. Drawdown médio <= champion_dd * (1 + max_drawdown_worsening_pct) — quando campeão existe

        Parâmetros:
            metrics: Métricas das janelas walk-forward.
            n_total_decisions: Total de decisões rotuladas com snapshot disponíveis.
            champion: Manifesto do campeão atual, se existir.
            min_n_decisions: Mínimo de decisões necessárias.
            min_windows: Mínimo de janelas walk-forward necessárias.
            max_sharpe_drop_pct: Queda máxima permitida de Sharpe vs campeão.
            max_drawdown_worsening_pct: Piora máxima permitida de drawdown vs campeão.

        Retorno:
            Tupla (all_criteria_met, criteria_detail).
        """
        detail: dict[str, Any] = {}

        decisions_ok = n_total_decisions >= min_n_decisions
        detail["n_decisions_check"] = decisions_ok
        detail["n_decisions"] = n_total_decisions
        detail["n_decisions_required"] = min_n_decisions

        windows_ok = len(metrics) >= min_windows
        detail["n_windows_check"] = windows_ok
        detail["n_windows"] = len(metrics)
        detail["n_windows_required"] = min_windows

        sharpe_values = [m.sharpe_ratio for m in metrics if m.sharpe_ratio is not None]
        mean_sharpe: float | None = sum(sharpe_values) / len(sharpe_values) if sharpe_values else None
        detail["mean_sharpe_oos"] = mean_sharpe

        sharpe_ok = True
        if champion is not None and champion.min_sharpe_oos is not None and mean_sharpe is not None:
            min_allowed = champion.min_sharpe_oos * (1.0 - max_sharpe_drop_pct)
            sharpe_ok = mean_sharpe >= min_allowed
            detail["sharpe_check"] = sharpe_ok
            detail["champion_sharpe"] = champion.min_sharpe_oos
            detail["min_allowed_sharpe"] = min_allowed
        else:
            detail["sharpe_check"] = True

        dd_values = [m.max_drawdown_pct for m in metrics if m.max_drawdown_pct is not None]
        mean_dd: float | None = sum(dd_values) / len(dd_values) if dd_values else None
        detail["mean_max_drawdown_pct_oos"] = mean_dd

        drawdown_ok = True
        if champion is not None and champion.max_drawdown_oos_pct is not None and mean_dd is not None:
            max_allowed = champion.max_drawdown_oos_pct * (1.0 + max_drawdown_worsening_pct)
            drawdown_ok = mean_dd <= max_allowed
            detail["drawdown_check"] = drawdown_ok
            detail["champion_drawdown"] = champion.max_drawdown_oos_pct
            detail["max_allowed_drawdown"] = max_allowed
        else:
            detail["drawdown_check"] = True

        all_met = decisions_ok and windows_ok and sharpe_ok and drawdown_ok
        return all_met, detail
