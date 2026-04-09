"""Fase 3 — Challenger Mode: análise de ajuste de score e counterfactual.

Uso:
    python scripts/fase3_challenger_metrics.py [--symbol EURUSD] [--active-only]

O script lê challenger_log + labeled_decisions e exibe:
  1. Métricas gerais: volume, adjustment_active, distribuição de decision_source
  2. Comparação original vs adjusted por outcome (WIN/LOSS)
  3. Counterfactual: decisões onde o ajuste mudariam o ranking (would-have-been better/worse)
  4. Drift do score: quanto o modelo está deslocando scores positiva/negativamente
  5. Top "missed opportunities": adjusted_score alto + outcome WIN + adjustment_active=False

Nota: com o modelo em status SHADOW, todas as linhas têm adjustment_active=False.
Os adjusted_score são contrafactuais (o que teria sido se modelo fosse CHALLENGER).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ghost.persistence.metrics import SqliteMetricsRepository  # noqa: E402


# ──────────────────────────────────────────────────────────────────────────────
# helpers
# ──────────────────────────────────────────────────────────────────────────────


def _print_section(title: str) -> None:
    print(f"\n{'─' * 60}")
    print(f"  {title}")
    print("─" * 60)


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else float("nan")


def _pct(n: int, total: int) -> str:
    if total == 0:
        return "–"
    return f"{100 * n / total:.1f}%"


# ──────────────────────────────────────────────────────────────────────────────
# análise principal
# ──────────────────────────────────────────────────────────────────────────────


def main(symbol: str | None, active_only: bool) -> None:
    data_dir = ROOT / "data"
    repo = SqliteMetricsRepository(db_path=data_dir / "metrics.sqlite3")

    rows = repo.get_challenger_log_for_analysis(
        symbol=symbol,
        adjustment_active_only=active_only,
        limit=10_000,
    )

    if not rows:
        print("Nenhum registro em challenger_log. Engine ainda não executou com Fase 3.")
        print("Rode: python -m ghost.cli.main run  (ou INICIAR_VUNO_TRADER.bat)")
        return

    total = len(rows)
    labeled = [r for r in rows if r.get("actual_label") is not None]
    active_rows = [r for r in rows if r["adjustment_active"]]
    model_versions = {r["model_version"] for r in rows}

    # ──────────────────────────────────────────────
    # Seção 1 — visão geral
    # ──────────────────────────────────────────────
    _print_section("1. Visão Geral")
    print(f"  Total de registros      : {total}")
    print(f"  Com rótulo (labeled)    : {len(labeled)} ({_pct(len(labeled), total)})")
    print(f"  adjustment_active=True  : {len(active_rows)} ({_pct(len(active_rows), total)})")
    print(f"  adjustment_active=False : {total - len(active_rows)} (contrafactual / modelo SHADOW)")
    print(f"  Versões de modelo       : {', '.join(sorted(model_versions))}")

    # ──────────────────────────────────────────────
    # Seção 2 — distribuição de decision_source
    # ──────────────────────────────────────────────
    sources: dict[str, int] = {}
    for r in rows:
        s = r["decision_source"]
        sources[s] = sources.get(s, 0) + 1

    _print_section("2. Decision Source")
    for src, cnt in sorted(sources.items()):
        print(f"  {src:20s}: {cnt:5d} ({_pct(cnt, total)})")

    # ──────────────────────────────────────────────
    # Seção 3 — comparação de scores por outcome
    # ──────────────────────────────────────────────
    win_rows = [r for r in labeled if r["actual_label"] == 1]
    loss_rows = [r for r in labeled if r["actual_label"] == 0]

    _print_section("3. Scores por Outcome (apenas labeled)")
    if not labeled:
        print("  Nenhuma decisão rotulada ainda. Aguardar encerramento de trades.")
    else:
        for label, group in (("WIN", win_rows), ("LOSS", loss_rows)):
            n = len(group)
            if n == 0:
                print(f"  {label}: 0 decisões")
                continue
            orig_avg = _avg([r["original_score"] for r in group])
            adj_avg = _avg([r["adjusted_score"] for r in group])
            prob_avg = _avg([r["model_probability"] for r in group])
            delta_avg = _avg([r["adjusted_score"] - r["original_score"] for r in group])
            print(f"  {label} ({n} decisões):")
            print(f"    original_score médio  : {orig_avg:.4f}")
            print(f"    adjusted_score médio  : {adj_avg:.4f}")
            print(f"    delta médio           : {delta_avg:+.4f}")
            print(f"    model_probability médio: {prob_avg:.4f}")

    # ──────────────────────────────────────────────
    # Seção 4 — drift do modelo
    # ──────────────────────────────────────────────
    positive_adj = [r for r in rows if r["adjusted_score"] > r["original_score"]]
    negative_adj = [r for r in rows if r["adjusted_score"] < r["original_score"]]
    neutral = [r for r in rows if r["adjusted_score"] == r["original_score"]]

    _print_section("4. Drift do Score (todos os registros)")
    print(f"  Score aumentado (prob > base_wr) : {len(positive_adj):5d} ({_pct(len(positive_adj), total)})")
    print(f"  Score reduzido  (prob < base_wr) : {len(negative_adj):5d} ({_pct(len(negative_adj), total)})")
    print(f"  Neutro          (sem ajuste)     : {len(neutral):5d} ({_pct(len(neutral), total)})")

    if rows:
        all_deltas = [r["adjusted_score"] - r["original_score"] for r in rows]
        print(f"  Delta médio global               : {_avg(all_deltas):+.4f}")
        prob_all = [r["model_probability"] for r in rows]
        print(f"  Prob. média do modelo            : {_avg(prob_all):.4f}")

    # ──────────────────────────────────────────────
    # Seção 5 — top missed opportunities (contrafactual)
    # ──────────────────────────────────────────────
    missed = [
        r for r in labeled
        if r["actual_label"] == 1  # saiu WIN
        and not r["adjustment_active"]  # modelo não estava ativo (SHADOW)
        and r["adjusted_score"] > r["original_score"]  # modelo teria aumentado o score
    ]
    missed_sorted = sorted(missed, key=lambda r: r["adjusted_score"] - r["original_score"], reverse=True)

    _print_section("5. Missed Opportunities (WIN onde modelo teria boost, mas estava SHADOW)")
    if not missed_sorted:
        print("  Nenhum disponível ainda.")
    else:
        print(f"  {'Symbol':<10} {'Orig':>8} {'Adj':>8} {'Delta':>8} {'Prob':>8}  {'Decisão':<36}")
        print(f"  {'-'*9:<10} {'-'*8:>8} {'-'*8:>8} {'-'*8:>8} {'-'*8:>8}  {'-'*36}")
        for r in missed_sorted[:20]:
            delta = r["adjusted_score"] - r["original_score"]
            print(
                f"  {r['symbol']:<10} {r['original_score']:>8.4f} {r['adjusted_score']:>8.4f} "
                f"{delta:>+8.4f} {r['model_probability']:>8.4f}  {r['decision_id'][:36]}"
            )

    # ──────────────────────────────────────────────
    # Seção 6 — false signals (LOSS onde modelo teria penalizado)
    # ──────────────────────────────────────────────
    false_signals = [
        r for r in labeled
        if r["actual_label"] == 0  # saiu LOSS
        and not r["adjustment_active"]
        and r["adjusted_score"] < r["original_score"]  # modelo teria reduzido
    ]
    false_signals_sorted = sorted(
        false_signals, key=lambda r: r["original_score"] - r["adjusted_score"], reverse=True
    )

    _print_section("6. Prevented Losses (LOSS onde modelo teria reduzido score, mas estava SHADOW)")
    if not false_signals_sorted:
        print("  Nenhum disponível ainda.")
    else:
        print(f"  {'Symbol':<10} {'Orig':>8} {'Adj':>8} {'Delta':>8} {'Prob':>8}  {'Decisão':<36}")
        print(f"  {'-'*9:<10} {'-'*8:>8} {'-'*8:>8} {'-'*8:>8} {'-'*8:>8}  {'-'*36}")
        for r in false_signals_sorted[:20]:
            delta = r["adjusted_score"] - r["original_score"]
            print(
                f"  {r['symbol']:<10} {r['original_score']:>8.4f} {r['adjusted_score']:>8.4f} "
                f"{delta:>+8.4f} {r['model_probability']:>8.4f}  {r['decision_id'][:36]}"
            )

    # ──────────────────────────────────────────────
    # Seção 7 — critério de promoção
    # ──────────────────────────────────────────────
    _print_section("7. Critério de Promoção SHADOW → CHALLENGER")
    if len(labeled) < 300:
        gap = 300 - len(labeled)
        print(f"  SHADOW: {len(labeled)}/300 decisões rotuladas para Fase 1 (faltam {gap}).")
    else:
        print("  Volume OK (≥ 300 decisões rotuladas).")

    if len(active_rows) > 0:
        win_active = sum(1 for r in active_rows if r.get("actual_label") == 1)
        total_active_labeled = sum(1 for r in active_rows if r.get("actual_label") is not None)
        if total_active_labeled > 0:
            wr_active = win_active / total_active_labeled
            print(f"  Win-rate model-assisted: {wr_active:.1%} ({win_active}/{total_active_labeled})")
    else:
        print("  Modelo em modo SHADOW — ajuste não impacta execução. Dados são contrafactuais.")
        print("  Próximo passo: atingir critérios de Fase 1 (lift crescente + Spearman positivo).")
        print("  Use scripts/fase2_run_promoter.py para re-avaliar status do modelo.")

    print()


# ──────────────────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fase 3 Challenger: análise de ajuste de score")
    parser.add_argument("--symbol", default=None, help="Filtrar por símbolo (ex: EURUSD)")
    parser.add_argument(
        "--active-only",
        action="store_true",
        help="Mostrar apenas linhas com adjustment_active=True",
    )
    args = parser.parse_args()
    main(symbol=args.symbol, active_only=args.active_only)
