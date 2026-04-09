"""Script de execução do promoter — Fase 2 do iatrade.md.

Treina WinRateBaselineModel nas decisões WIN+LOSS com snapshots,
executa validação walk-forward, registra experimento e manifesto.

O modelo é promovido a:
  - CHALLENGER: se criteria_met=True (Sharpe + volume + janelas OK)
  - SHADOW: se criteria_met=False (dados insuficientes ou métricas fracas)

Ambos os casos são válidos:
  - CHALLENGER: shadow_scorer passa a usar o modelo
  - SHADOW: shadow_scorer também usa (get_best_available inclui SHADOW)

Uso:
    python scripts/fase2_run_promoter.py [--asset-class FOREX]

Comportamento seguro: nunca promove diretamente a CHAMPION.
A promoção a CHAMPION é manual via registry.promote_to_champion(model_id).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghost.core.models import DecisionLabel, ModelFamily
from ghost.ml.promoter import build_experiment_and_promote
from ghost.persistence.metrics import SqliteMetricsRepository
from ghost.persistence.model_registry import SqliteModelRegistry

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def main(asset_class: str = "FOREX") -> None:
    repo = SqliteMetricsRepository(base_path=DATA_DIR)
    registry = SqliteModelRegistry(base_path=DATA_DIR)

    # Carrega apenas WIN e LOSS — resultados reais de trades
    wins = repo.list_labeled_decisions(label=DecisionLabel.WIN, limit=10_000)
    losses = repo.list_labeled_decisions(label=DecisionLabel.LOSS, limit=10_000)
    all_outcomes = wins + losses
    usable = [d for d in all_outcomes if d.snapshot is not None]

    print(f"\n=== Fase 2 — Walk-Forward Promoter ===")
    print(f"Asset class  : {asset_class}")
    print(f"Model family : signal_filter")
    print(f"WIN          : {len(wins):5d}  (com snapshot: {sum(1 for d in wins if d.snapshot)})")
    print(f"LOSS         : {len(losses):5d}  (com snapshot: {sum(1 for d in losses if d.snapshot)})")
    print(f"Usável total : {len(usable):5d}")

    if len(usable) < 4:
        print("\nERRO: Menos de 4 decisões usáveis. Impossível fazer walk-forward.")
        print("Continue acumulando trades. Reexecute este script quando houver mais dados.")
        return

    experiment, manifest = build_experiment_and_promote(
        labeled_decisions=all_outcomes,
        asset_class=asset_class,
        model_family=ModelFamily.SIGNAL_FILTER,
        model_registry=registry,
        promoted_by="fase2_run_promoter",
        min_n_decisions=300,  # critério oficial — provavelmente não atendido ainda
        min_windows=3,
    )

    print(f"\n--- Resultado do Experimento ---")
    print(f"Experiment ID  : {experiment.experiment_id}")
    print(f"N decisões     : {experiment.n_labeled_decisions}")
    print(f"N janelas WF   : {experiment.n_walk_forward_windows}")
    print(f"Mean accuracy  : {experiment.mean_accuracy:.4f}")
    if experiment.mean_sharpe is not None:
        print(f"Mean Sharpe    : {experiment.mean_sharpe:.4f}")
    else:
        print(f"Mean Sharpe    : n/a (sem retornos suficientes)")
    if experiment.mean_max_drawdown_pct is not None:
        print(f"Mean Drawdown  : {experiment.mean_max_drawdown_pct:.4f}")

    print(f"\n--- Walk-Forward por Janela ---")
    for wf in experiment.walk_forward_metrics:
        sharpe_str = f"{wf.sharpe_ratio:.4f}" if wf.sharpe_ratio is not None else "n/a"
        dd_str = f"{wf.max_drawdown_pct:.4f}" if wf.max_drawdown_pct is not None else "n/a"
        print(
            f"  w{wf.window_index}: train={wf.train_samples:4d}  test={wf.test_samples:4d}"
            f"  acc={wf.accuracy:.3f}  wr_pred={wf.win_rate_predicted:.3f}"
            f"  sharpe={sharpe_str}  dd={dd_str}"
        )

    print(f"\n--- Manifesto de Promoção ---")
    print(f"Model ID       : {manifest.model_id}")
    print(f"Status         : {manifest.status.value.upper()}")
    print(f"criteria_met   : {manifest.criteria_met}")
    print(f"Critérios:")
    for k, v in manifest.criteria_detail.items():
        print(f"  {k:40s}: {v}")

    if manifest.criteria_met:
        print(f"\n✓ Modelo promovido a CHALLENGER — shadow scorer usará probabilidades reais.")
        print(f"  Para promover a CHAMPION (decisões):  registry.promote_to_champion('{manifest.model_id}')")
    else:
        print(f"\n⚠ Modelo em SHADOW — dados insuficientes para CHALLENGER.")
        print(f"  Shadow scorer TAMBÉM usará este modelo (get_best_available inclui SHADOW).")
        print(f"  Reexecute este script quando houver 300+ trades reais.")

    print(f"\nModel ID para promoção manual: {manifest.model_id}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fase 2 — Treina e valida modelo baseline")
    parser.add_argument("--asset-class", default="FOREX", help="Classe de ativo (default: FOREX)")
    args = parser.parse_args()
    main(asset_class=args.asset_class)
