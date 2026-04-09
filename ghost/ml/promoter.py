"""Orquestrador de experimentos ML e promoção de modelos com governança formal.

Este módulo conecta o pipeline de rotulagem → validação walk-forward → registro de experimento
→ emissão de manifesto de promoção. O guardião de runtime está no SqliteModelRegistry:
apenas modelos com status CHAMPION e criteria_met=True podem ser carregados em runtime.

Dependências: ghost.config.settings, ghost.core.models, ghost.ml.baseline_model,
              ghost.ml.walk_forward, ghost.persistence.model_registry.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ghost.config.settings import (
    MODEL_PROMOTION_MIN_LABELED_DECISIONS,
    MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS,
)
from ghost.core.models import (
    ExperimentRecord,
    LabeledDecision,
    ModelArtifactStatus,
    ModelFamily,
    ModelPromotionManifest,
)
from ghost.ml.baseline_model import WinRateBaselineModel
from ghost.ml.walk_forward import WalkForwardValidator


def build_experiment_and_promote(
    labeled_decisions: list[LabeledDecision],
    asset_class: str,
    model_family: ModelFamily,
    model_registry: Any,
    promoted_by: str = "auto",
    min_n_decisions: int = MODEL_PROMOTION_MIN_LABELED_DECISIONS,
    min_windows: int = MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS,
) -> tuple[ExperimentRecord, ModelPromotionManifest]:
    """Executa pipeline completo: validação → experimento → manifesto de promoção.

    O modelo resultante recebe status CHALLENGER quando todos os critérios são atendidos,
    ou SHADOW quando o volume de dados ou as métricas são insuficientes.

    O guardião de runtime está em SqliteModelRegistry.promote_model — apenas manifestos
    com criteria_met=True podem ser elevados a CHAMPION (via promote_to_champion).

    Parâmetros:
        labeled_decisions: Decisões rotuladas do ciclo offline.
        asset_class: Classe do ativo (ex: "FOREX", "INDEX").
        model_family: Família do modelo a ser treinado.
        model_registry: Instância de SqliteModelRegistry.
        promoted_by: Autor da promoção (usuário, pipeline, etc.).
        min_n_decisions: Sobrescreve o padrão para testes com volume menor.
        min_windows: Sobrescreve o número mínimo de janelas walk-forward.

    Retorno:
        Tupla (ExperimentRecord, ModelPromotionManifest).

    Exceção:
        Nenhuma — erros de validação são capturados em criteria_detail.
        Exceções do model_registry (ex: guardião CHAMPION) propagam-se normalmente.
    """
    usable = [d for d in labeled_decisions if d.snapshot is not None]
    n_usable = len(usable)

    validator = WalkForwardValidator(n_windows=3)
    champion = model_registry.get_champion(asset_class, model_family)

    wf_metrics = validator.validate(labeled_decisions)

    criteria_met, criteria_detail = validator.meets_promotion_criteria(
        metrics=wf_metrics,
        n_total_decisions=n_usable,
        champion=champion,
        min_n_decisions=min_n_decisions,
        min_windows=min_windows,
    )

    final_model = WinRateBaselineModel()
    if usable:
        final_model.fit(
            [d.snapshot for d in usable],  # type: ignore[misc]
            [d.label for d in usable],
        )

    sharpe_values = [m.sharpe_ratio for m in wf_metrics if m.sharpe_ratio is not None]
    mean_sharpe: float | None = sum(sharpe_values) / len(sharpe_values) if sharpe_values else None
    dd_values = [m.max_drawdown_pct for m in wf_metrics if m.max_drawdown_pct is not None]
    mean_dd: float | None = sum(dd_values) / len(dd_values) if dd_values else None
    acc_values = [m.accuracy for m in wf_metrics]
    mean_accuracy = sum(acc_values) / len(acc_values) if acc_values else 0.0

    experiment_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    experiment = ExperimentRecord(
        experiment_id=experiment_id,
        created_at=now,
        asset_class=asset_class,
        model_family=model_family,
        n_labeled_decisions=n_usable,
        n_walk_forward_windows=len(wf_metrics),
        walk_forward_metrics=tuple(wf_metrics),
        mean_accuracy=mean_accuracy,
        mean_sharpe=mean_sharpe,
        mean_max_drawdown_pct=mean_dd,
        artifact_payload=final_model.serialize(),
    )

    model_registry.record_experiment(experiment)

    status = ModelArtifactStatus.CHALLENGER if criteria_met else ModelArtifactStatus.SHADOW

    model_id = str(uuid.uuid4())

    manifest = ModelPromotionManifest(
        manifest_id=str(uuid.uuid4()),
        experiment_id=experiment_id,
        model_id=model_id,
        model_family=model_family,
        asset_class=asset_class,
        status=status,
        promoted_at=now,
        promoted_by=promoted_by,
        n_labeled_decisions=n_usable,
        n_walk_forward_windows=len(wf_metrics),
        criteria_met=criteria_met,
        min_sharpe_oos=mean_sharpe,
        max_drawdown_oos_pct=mean_dd,
        champion_sharpe_at_promotion=(
            champion.min_sharpe_oos if champion is not None else None
        ),
        criteria_detail=criteria_detail,
        artifact_payload=final_model.serialize(),
    )

    model_registry.promote_model(manifest)

    return experiment, manifest
