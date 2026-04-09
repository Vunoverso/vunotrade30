"""Fase 5 — Retreino automático com LightGBM e calibração isotônica.

Uso:
    python scripts/fase5_auto_retrain.py [--data-dir data] [--min-samples 100]

Fluxo:
    1. Carrega labeled_decisions WBI WIN/LOSS do SQLite.
    2. Carrega decision_feature_snapshots associados.
    3. Tenta ajustar LightGBMSignalModel; cai para WinRateBaselineModel se API indisponível.
    4. Calibra com IsotonicCalibrator (mínimo 30 amostras).
    5. Walk-forward: treina em 80%, avalia em 20%.
    6. Se accuracy > base_winrate + threshold, promove no registry como CHALLENGER.

Critérios de promoção:
    - Accuracy no fold de avaliação > BASE_WIN_RATE + ACCURACY_IMPROVEMENT_THRESHOLD
    - Pelo menos MIN_SAMPLES_PER_CLASS amostras de cada classe
    - Sem erro durante treinamento

Saída:
    Imprime métricas e status de promoção.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# Permitir execução a partir da raiz do projeto
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghost.config.settings import BASE_WIN_RATE
from ghost.core.models import ModelArtifactStatus, ModelFamily
from ghost.ml.lightgbm_model import LightGBMSignalModel, LIGHTGBM_AVAILABLE
from ghost.ml.baseline_model import WinRateBaselineModel
from ghost.ml.calibrator import IsotonicCalibrator, SKLEARN_AVAILABLE
from ghost.persistence.model_registry import SqliteModelRegistry

ACCURACY_IMPROVEMENT_THRESHOLD = 0.02  # 2pp acima do base_winrate para promover
MIN_SAMPLES = 100
MIN_SAMPLES_PER_CLASS = 5


def main() -> None:
    parser = argparse.ArgumentParser(description="Fase 5 — retreino automático de modelo ML")
    parser.add_argument("--data-dir", default="data", help="Diretório de dados (padrão: data)")
    parser.add_argument("--min-samples", type=int, default=MIN_SAMPLES)
    parser.add_argument("--dry-run", action="store_true", help="Não promove no registry, apenas imprime métricas")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    db_path = data_dir / "metrics.sqlite3"

    if not db_path.exists():
        print(f"ERRO: banco não encontrado: {db_path}")
        sys.exit(1)

    print(f"\n=== Fase 5 Auto-Retrain ===\n{datetime.now(tz=UTC).isoformat()}")
    print(f"LightGBM disponível: {LIGHTGBM_AVAILABLE}")
    print(f"Sklearn disponível:  {SKLEARN_AVAILABLE}")

    # 1. Carrega dados rotulados com features
    rows = _load_labeled_features(db_path)
    print(f"\nAmostras carregadas: {len(rows)}")

    if len(rows) < args.min_samples:
        print(f"ABORTADO: mínimo de {args.min_samples} amostras necessário.")
        sys.exit(0)

    # 2. Filtra apenas WIN/LOSS
    labeled = [(r, label) for r, label in rows if label in ("WIN", "LOSS")]
    wins = sum(1 for _, l in labeled if l == "WIN")
    losses = len(labeled) - wins
    print(f"WIN: {wins}  |  LOSS: {losses}")

    if wins < MIN_SAMPLES_PER_CLASS or losses < MIN_SAMPLES_PER_CLASS:
        print(f"ABORTADO: mínimo {MIN_SAMPLES_PER_CLASS} por classe necessário.")
        sys.exit(0)

    # 3. Walk-forward 80/20
    split = int(len(labeled) * 0.8)
    train_rows = labeled[:split]
    eval_rows = labeled[split:]

    if len(eval_rows) < 10:
        print("ABORTADO: fold de avaliação muito pequeno (< 10 amostras).")
        sys.exit(0)

    print(f"\nTreino: {len(train_rows)}  |  Avaliação: {len(eval_rows)}")

    # 4. Constrói snapshots e labels
    from ghost.core.models import DecisionFeatureSnapshot
    train_snaps = [r for r, _ in train_rows]
    train_labels = [1 if l == "WIN" else 0 for _, l in train_rows]
    eval_snaps = [r for r, _ in eval_rows]
    eval_labels = [1 if l == "WIN" else 0 for _, l in eval_rows]

    # 5. Treina modelo
    t0 = time.time()
    if LIGHTGBM_AVAILABLE:
        model = LightGBMSignalModel()
        print("\nTreinando LightGBMSignalModel...")
        try:
            model.fit(train_snaps, train_labels)
        except Exception as exc:
            print(f"LightGBM falhou: {exc}\nCaindo para WinRateBaselineModel...")
            model = WinRateBaselineModel()
            model.fit(train_snaps, train_labels)
    else:
        print("\nLightGBM indisponível. Usando WinRateBaselineModel...")
        model = WinRateBaselineModel()
        model.fit(train_snaps, train_labels)

    elapsed_train = time.time() - t0
    print(f"Treino concluído em {elapsed_train:.2f}s")

    # 6. Avaliação no fold de avaliação
    preds = [model.predict_proba_win(s) for s in eval_snaps]
    pred_labels = [1 if p >= 0.5 else 0 for p in preds]
    accuracy = sum(p == t for p, t in zip(pred_labels, eval_labels)) / len(eval_labels)
    baseline_win_rate = wins / len(labeled)
    improvement = accuracy - baseline_win_rate

    print(f"\n--- Métricas do Fold de Avaliação ---")
    print(f"Acurácia:          {accuracy:.4f}")
    print(f"Base win_rate:     {baseline_win_rate:.4f}")
    print(f"BASE_WIN_RATE cfg: {BASE_WIN_RATE:.4f}")
    print(f"Melhoria:          {improvement:+.4f}")

    # 7. Calibração isotônica (opcional)
    if SKLEARN_AVAILABLE and len(train_rows) >= 30:
        calibrator = IsotonicCalibrator()
        train_probs = [model.predict_proba_win(s) for s in train_snaps]
        calibrator.fit(train_probs, train_labels)
        cal_preds = [calibrator.calibrate(p) for p in preds]
        cal_accuracy = sum((1 if p >= 0.5 else 0) == t for p, t in zip(cal_preds, eval_labels)) / len(eval_labels)
        print(f"Acurácia calibrada: {cal_accuracy:.4f}")
    else:
        print("Calibração isotônica pulada (sklearn indisponível ou poucos dados).")

    # 8. Decisão de promoção
    should_promote = improvement >= ACCURACY_IMPROVEMENT_THRESHOLD
    print(f"\nPromover como CHALLENGER: {'SIM' if should_promote else 'NÃO'}")
    print(f"  (threshold de melhoria: {ACCURACY_IMPROVEMENT_THRESHOLD:+.2f}pp)")

    if not should_promote:
        print("\nModelo não atingiu critério de promoção. Nenhuma alteração no registry.")
        return

    if args.dry_run:
        print("\n[dry-run] Promoção suprimida. Registry não alterado.")
        return

    # 9. Promove no registry como CHALLENGER
    registry = SqliteModelRegistry(base_path=data_dir)
    payload = model.serialize()
    asset_class = "FOREX"
    model_family = ModelFamily.SIGNAL_FILTER

    artifact_id = registry.register(
        asset_class=asset_class,
        model_family=model_family,
        artifact_payload=payload,
        metrics={
            "accuracy": accuracy,
            "baseline_win_rate": baseline_win_rate,
            "improvement": improvement,
            "train_samples": len(train_rows),
            "eval_samples": len(eval_rows),
            "model_type": payload.get("type", "unknown"),
        },
        status=ModelArtifactStatus.CHALLENGER,
    )
    print(f"\nModelo promovido como CHALLENGER. artifact_id={artifact_id}")
    print(f"Arquivo: {data_dir}/model_registry.db")


def _load_labeled_features(db_path: Path) -> list[tuple[object, str]]:
    """Carrega pares (feature_snapshot, label) do banco para retreino."""
    from ghost.core.models import DecisionFeatureSnapshot
    result = []
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT ld.decision_id, ld.label, fs.*
            FROM labeled_decisions ld
            INNER JOIN decision_feature_snapshots fs ON fs.decision_id = ld.decision_id
            WHERE ld.label IN ('WIN', 'LOSS')
            ORDER BY fs.captured_at ASC
            """
        ).fetchall()
    import json as _json
    for row in rows:
        try:
            snap = DecisionFeatureSnapshot(
                snapshot_id=str(row["snapshot_id"]),
                decision_id=str(row["decision_id"]),
                symbol=str(row["symbol"]),
                cycle_id=str(row["cycle_id"]),
                schema_version=int(row["schema_version"]),
                captured_at=__import__("datetime").datetime.fromisoformat(str(row["captured_at"])),
                rsi_value=None if row["rsi_value"] is None else float(row["rsi_value"]),
                atr_pct=None if row["atr_pct"] is None else float(row["atr_pct"]),
                volume_ratio=None if row["volume_ratio"] is None else float(row["volume_ratio"]),
                ema_fast_atr_distance=None if row["ema_fast_atr_distance"] is None else float(row["ema_fast_atr_distance"]),
                slow_ema_slope=None if row["slow_ema_slope"] is None else float(row["slow_ema_slope"]),
                short_momentum_pct=None if row["short_momentum_pct"] is None else float(row["short_momentum_pct"]),
                trend=str(row["trend"]),
                market_regime=None if row["market_regime"] is None else str(row["market_regime"]),
                confluence_score=None if row["confluence_score"] is None else float(row["confluence_score"]),
                signal=str(row["signal"]),
                confidence=float(row["confidence"]),
                asset_class=None if row["asset_class"] is None else str(row["asset_class"]),
                strategy_family=None if row["strategy_family"] is None else str(row["strategy_family"]),
                near_key_level=bool(row["near_key_level"]),
                rejection_signal=bool(row["rejection_signal"]),
                composite_rank_score=None if row["composite_rank_score"] is None else float(row["composite_rank_score"]),
                extra_features=_json.loads(str(row["extra_features"] or "{}")),
            )
            result.append((snap, str(row["label"])))
        except Exception:
            pass
    return result


if __name__ == "__main__":
    main()
