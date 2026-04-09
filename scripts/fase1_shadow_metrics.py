"""Script de análise de métricas do Shadow Mode (Fase 1).

Calcula lift, correlação de Spearman e calibração das predições shadow
em relação aos rótulos reais (WIN/LOSS) das decisões.

Uso:
    python scripts/fase1_shadow_metrics.py

Pré-requisito: shadow_predictions + labeled_decisions populados.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Garante que o pacote ghost é encontrado ao rodar como script
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghost.persistence.metrics import SqliteMetricsRepository

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
BASE_WIN_RATE = 0.4722


def _spearman(x: list[float], y: list[float]) -> float:
    """Correlação de Spearman entre duas listas de valores numéricos."""
    n = len(x)
    if n < 2:
        return float("nan")

    def rank(values: list[float]) -> list[float]:
        sorted_vals = sorted(enumerate(values), key=lambda t: t[1])
        ranks = [0.0] * n
        for i, (orig_idx, _) in enumerate(sorted_vals):
            ranks[orig_idx] = float(i + 1)
        return ranks

    rx = rank(x)
    ry = rank(y)
    d2 = sum((rx[i] - ry[i]) ** 2 for i in range(n))
    return 1.0 - (6.0 * d2) / (n * (n * n - 1))


def main() -> None:
    repo = SqliteMetricsRepository(base_path=DATA_DIR)
    rows = repo.get_shadow_predictions_for_analysis(limit=10_000)

    total = len(rows)
    print(f"\n=== Fase 1 — Shadow Mode Metrics ===")
    print(f"Total de predições registradas: {total}")

    if total == 0:
        print("Nenhuma predição shadow encontrada. Rode o engine com shadow_scorer ativo.")
        return

    # Filtra apenas as que têm rótulo real confirmado (WIN ou LOSS)
    labeled = [r for r in rows if r.get("actual_label") in ("win", "loss")]
    print(f"Predições com rótulo real (WIN/LOSS): {len(labeled)}")

    if len(labeled) < 10:
        print("Pouco dado rotulado. Continue acumulando trades para análise significativa.")
        print(f"\nDistribuição de probabilidades shadow (todos os {total} registros):")
        probs = [float(r["model_probability"]) for r in rows]
        mean_p = sum(probs) / len(probs)
        print(f"  média: {mean_p:.4f}  (base_winrate = {BASE_WIN_RATE})")
        _print_symbol_breakdown(rows)
        return

    # Métricas sobre labelled
    probs = [float(r["model_probability"]) for r in labeled]
    actuals = [1.0 if r["actual_label"] == "win" else 0.0 for r in labeled]
    wins = sum(actuals)
    empirical_wr = wins / len(labeled)

    mean_prob = sum(probs) / len(probs)
    spearman_r = _spearman(probs, actuals)

    # Lift: WR observado no quartil superior vs WR base
    sorted_by_prob = sorted(zip(probs, actuals), key=lambda t: t[0], reverse=True)
    top_q = sorted_by_prob[: max(1, len(sorted_by_prob) // 4)]
    top_wr = sum(a for _, a in top_q) / len(top_q)
    lift = top_wr / empirical_wr if empirical_wr > 0 else float("nan")

    # Calibração: diferença entre prob média e WR real por decil
    n = len(probs)
    decile_size = max(1, n // 10)
    sorted_by_prob2 = sorted(zip(probs, actuals), key=lambda t: t[0])
    cal_errors = []
    for i in range(0, n, decile_size):
        chunk = sorted_by_prob2[i : i + decile_size]
        mean_p_chunk = sum(p for p, _ in chunk) / len(chunk)
        mean_a_chunk = sum(a for _, a in chunk) / len(chunk)
        cal_errors.append(abs(mean_p_chunk - mean_a_chunk))
    mean_cal_error = sum(cal_errors) / len(cal_errors)

    print(f"\n--- Métricas sobre {len(labeled)} decisões rotuladas ---")
    print(f"  WR empírico real:         {empirical_wr:.4f}")
    print(f"  WR base (Fase 0.5):       {BASE_WIN_RATE:.4f}")
    print(f"  Prob média shadow:        {mean_prob:.4f}")
    print(f"  Spearman(prob, label):    {spearman_r:.4f}  (>0.05 = algum edge)")
    print(f"  Lift Q1 superior:         {lift:.2f}x  (>1.1 = sinal útil)")
    print(f"  Erro médio calibração:    {mean_cal_error:.4f}  (<0.10 = bem calibrado)")

    _print_symbol_breakdown(rows)

    print("\n--- Recomendação ---")
    if len(labeled) < 100:
        print("  Aguardar 100+ labelled antes de tirar conclusões.")
    elif spearman_r > 0.05 and lift > 1.1:
        print("  Edge inicial detectado. Considere rodar promoter.py para treinar baseline.")
    else:
        print("  Sem edge detectado ainda. Continue acumulando dados.")


def _print_symbol_breakdown(rows: list[dict]) -> None:
    from collections import defaultdict
    sym_probs: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        sym_probs[str(r["symbol"])].append(float(r["model_probability"]))
    print("\n--- Probabilidade média por símbolo ---")
    for sym, probs in sorted(sym_probs.items()):
        print(f"  {sym:8s}: mean={sum(probs)/len(probs):.4f}  n={len(probs)}")


if __name__ == "__main__":
    main()
