"""Script de labeling + treino offline do pipeline ML do Vuno Trader.

Uso:
    python -m ghost.cli.train_ml [--db data/metrics.sqlite3] [--models-dir data/models]

O script:
  1. Rotula automaticamente todas as decisões pendentes com base nos trades fechados.
  2. Carrega decisões rotuladas com snapshot de features.
  3. Valida com walk-forward temporal (3 janelas).
  4. Treina WinRateBaselineModel (sempre disponível) ou LightGBM (se instalado).
  5. Salva o modelo no registry SQLite para uso pelo ShadowScorer em runtime.

Resultado esperado no log:
  - "labeling: X decisões rotuladas"
  - "walk-forward: janela N — acurácia=X%, Sharpe=Y"
  - "modelo salvo: status=challenger|champion, id=..."
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def main(argv: list[str] | None = None) -> int:
    _setup_logging()
    logger = logging.getLogger("ghost.train_ml")

    parser = argparse.ArgumentParser(description="Treino offline do pipeline ML do Vuno Trader")
    parser.add_argument("--db", default="data/metrics.sqlite3", help="Caminho do banco SQLite")
    parser.add_argument("--models-dir", default="data/models", help="Diretório para salvar modelos")
    parser.add_argument("--min-decisions", type=int, default=50, help="Mínimo de decisões rotuladas para treinar")
    parser.add_argument("--force", action="store_true", help="Treina mesmo sem critérios de promoção satisfeitos")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    models_dir = Path(args.models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    if not db_path.exists():
        logger.error(f"Banco não encontrado: {db_path}")
        return 1

    # ── Imports internos (após setup do path) ────────────────────────────────
    from ghost.core.models import DecisionLabel, ModelArtifactStatus, ModelFamily
    from ghost.ml.baseline_model import WinRateBaselineModel
    from ghost.ml.lightgbm_model import LIGHTGBM_AVAILABLE, LightGBMSignalModel
    from ghost.ml.walk_forward import WalkForwardValidator
    from ghost.persistence.dataset import DatasetExporter
    from ghost.persistence.metrics import SqliteMetricsRepository
    from ghost.persistence.model_registry import SqliteModelRegistry

    repo = SqliteMetricsRepository(base_path=db_path.parent)
    exporter = DatasetExporter(repository=repo)
    registry = SqliteModelRegistry(base_path=models_dir)

    # ── 1. Labeling automático ───────────────────────────────────────────────
    logger.info("═══ Fase 1: Labeling automático ═══")
    n_labeled = exporter.label_all_from_trades(breakeven_threshold=0.0001)
    logger.info(f"  → {n_labeled} decisões rotuladas neste ciclo")

    # ── 2. Carregar decisões rotuladas ───────────────────────────────────────
    logger.info("═══ Fase 2: Carregando decisões ═══")
    # Carrega apenas WIN+LOSS para treino efetivo — bloqueios/rejeitadas não têm outcome real
    wins = repo.list_labeled_decisions(label=DecisionLabel.WIN, limit=50000)
    losses = repo.list_labeled_decisions(label=DecisionLabel.LOSS, limit=50000)
    labeled_decisions = wins + losses
    n_total = len(labeled_decisions)
    n_wins = len(wins)
    n_losses = len(losses)
    logger.info(f"  → Total: {n_total} | WIN: {n_wins} | LOSS: {n_losses}")

    if n_total < args.min_decisions:
        if args.force:
            logger.warning(
                f"  ⚠ --force: ignorando guard de min_decisions ({n_total} < {args.min_decisions}). "
                f"Modelo será treinado com dados limitados e ficará em SHADOW."
            )
        else:
            logger.warning(
                f"  ⚠ Decisões insuficientes ({n_total} < {args.min_decisions}). "
                f"Continue operando para acumular dados. Use --force para treinar mesmo assim."
            )
            return 0

    if n_wins < 5 or n_losses < 5:
        if args.force:
            logger.warning(
                f"  ⚠ --force: ignorando guard de desbalanceamento (WIN={n_wins}, LOSS={n_losses}). "
                f"Modelo será treinado com dados limitados e ficará em SHADOW."
            )
        else:
            logger.warning(f"  ⚠ Desbalanceamento extremo — WIN={n_wins}, LOSS={n_losses}. Use --force para forçar. Nada treinado.")
            return 0

    # ── 3. Walk-forward validation ───────────────────────────────────────────
    logger.info("═══ Fase 3: Walk-forward validation ═══")
    validator = WalkForwardValidator(n_windows=3)

    if LIGHTGBM_AVAILABLE and n_total >= 100:
        logger.info("  ✓ LightGBM disponível — usando LightGBMSignalModel")
        model_factory = LightGBMSignalModel
        model_type = "lightgbm"
    else:
        logger.info("  ℹ LightGBM não disponível ou dados insuficientes — usando WinRateBaselineModel")
        model_factory = WinRateBaselineModel
        model_type = "baseline"

    wf_metrics = validator.validate(labeled_decisions, model_factory=model_factory)
    if not wf_metrics:
        logger.warning("  ⚠ Walk-forward sem janelas válidas — dados insuficientes para split")
    else:
        for wm in wf_metrics:
            sharpe_str = f"{wm.sharpe_ratio:.3f}" if wm.sharpe_ratio is not None else "N/A"
            dd_str = f"{wm.max_drawdown_pct:.3f}" if wm.max_drawdown_pct is not None else "N/A"
            logger.info(
                f"  Janela {wm.window_index}: train={wm.train_samples} test={wm.test_samples} "
                f"acurácia={wm.accuracy:.1%} Sharpe={sharpe_str} MaxDD={dd_str}"
            )

    # ── 4. Treinar modelo final ───────────────────────────────────────────────
    logger.info("═══ Fase 4: Treinando modelo final ═══")
    champion = registry.get_best_available(asset_class="FOREX", model_family=ModelFamily.SIGNAL_FILTER)

    criteria_met, detail = validator.meets_promotion_criteria(
        metrics=wf_metrics,
        n_total_decisions=n_total,
        champion=champion,
    )
    logger.info(f"  Critérios de promoção: {'✓ atendidos' if criteria_met else '✗ não atendidos'}")
    for k, v in detail.items():
        logger.info(f"    {k}: {v}")

    if not criteria_met and not args.force:
        logger.warning("  ⚠ Modelo não salvo. Use --force para forçar ou continue operando.")
        return 0

    # Treina no dataset completo
    final_model: WinRateBaselineModel | LightGBMSignalModel
    if model_type == "lightgbm":
        final_model = LightGBMSignalModel()
    else:
        final_model = WinRateBaselineModel()

    snapshots = [d.snapshot for d in labeled_decisions if d.snapshot is not None]
    labels = [d.label for d in labeled_decisions if d.snapshot is not None]
    final_model.fit(snapshots, labels)
    artifact = final_model.serialize()

    # Determina status: challenger (sem critérios) ou shadow (sempre primeiro)
    status = ModelArtifactStatus.CHALLENGER if criteria_met else ModelArtifactStatus.SHADOW

    from datetime import UTC, datetime
    from uuid import uuid4
    from ghost.core.models import ModelPromotionManifest

    mean_sharpe = None
    mean_dd = None
    if wf_metrics:
        sharpes = [m.sharpe_ratio for m in wf_metrics if m.sharpe_ratio is not None]
        dds = [m.max_drawdown_pct for m in wf_metrics if m.max_drawdown_pct is not None]
        mean_sharpe = sum(sharpes) / len(sharpes) if sharpes else None
        mean_dd = sum(dds) / len(dds) if dds else None

    manifest = ModelPromotionManifest(
        manifest_id=f"manifest-{uuid4().hex[:8]}",
        experiment_id=f"exp-{uuid4().hex[:8]}",
        model_id=f"{model_type}-{uuid4().hex[:8]}",
        model_family=ModelFamily.SIGNAL_FILTER,
        asset_class="FOREX",
        status=status,
        promoted_at=datetime.now(tz=UTC),
        promoted_by="train_ml_script",
        n_labeled_decisions=n_total,
        n_walk_forward_windows=len(wf_metrics),
        criteria_met=criteria_met,
        min_sharpe_oos=mean_sharpe,
        max_drawdown_oos_pct=mean_dd,
        artifact_payload=artifact,
    )
    registry.save_manifest(manifest)

    logger.info(f"  ✅ Modelo salvo: status={status.value}, id={manifest.model_id}")
    logger.info(f"  → WIN rate do dataset: {n_wins/n_total:.1%}")
    logger.info(f"  → Tipo: {model_type}")
    logger.info(f"  → Sharpe médio OOS: {mean_sharpe:.3f}" if mean_sharpe else "  → Sharpe: N/A")
    logger.info("")
    logger.info("Para ativar shadow mode, reinicie o bot — ShadowScorer carrega automaticamente.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
