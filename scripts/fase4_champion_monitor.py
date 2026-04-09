"""Fase 4 — Champion Monitor: rolling metrics + estado de rollback.

Uso:
    python scripts/fase4_champion_monitor.py [--symbol EURUSD] [--window-days 7]

Exibe:
  1. Status atual do modelo (SHADOW / CHALLENGER / CHAMPION)
  2. Estado do rollback_guard (triggers ativos / todos ok)
  3. Histórico de eventos de rollback
  4. Rolling metrics: winrate, Sharpe, drawdown (últimos N dias)
  5. Comparação model-assisted vs heurística no período
  6. k efectivo (CHALLENGER_K=0.2 ou CHAMPION_K=0.5)
"""

from __future__ import annotations

import argparse
import statistics
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ghost.config.settings import (  # noqa: E402
    BASE_WIN_RATE,
    CHALLENGER_K,
    CHAMPION_K,
    ROLLBACK_DRAWDOWN_MULTIPLIER,
    ROLLBACK_EVALUATION_WINDOW_DAYS,
    ROLLBACK_MAX_CONSECUTIVE_LOSSES,
    ROLLBACK_SHARPE_DROP_THRESHOLD,
    ROLLBACK_WINRATE_DROP_THRESHOLD,
)
from ghost.persistence.metrics import SqliteMetricsRepository  # noqa: E402
from ghost.persistence.model_registry import SqliteModelRegistry  # noqa: E402
from ghost.ml.rollback_guard import RollbackGuard, RollbackTrigger  # noqa: E402


def _print_section(title: str) -> None:
    print(f"\n{'─' * 60}")
    print(f"  {title}")
    print("─" * 60)


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else float("nan")


def _pct(n: int, total: int) -> str:
    return f"{100 * n / total:.1f}%" if total else "–"


def _sharpe(labels: list[int]) -> float | None:
    if len(labels) < 3:
        return None
    returns = [float(x) * 2.0 - 1.0 for x in labels]
    mean = sum(returns) / len(returns)
    try:
        std = statistics.stdev(returns)
    except statistics.StatisticsError:
        return None
    return mean / std if std > 0 else 0.0


def main(symbol: str | None, window_days: int) -> None:
    data_dir = ROOT / "data"
    repo = SqliteMetricsRepository(db_path=data_dir / "metrics.sqlite3")
    registry = SqliteModelRegistry(base_path=data_dir)
    guard = RollbackGuard(base_path=data_dir)

    # ──────────────────────────────────────────────
    # Seção 1 — status do modelo
    # ──────────────────────────────────────────────
    _print_section("1. Status do Modelo")
    from ghost.core.models import ModelFamily
    manifest = registry.get_best_available("FOREX", ModelFamily.SIGNAL_FILTER)
    if manifest is None:
        print("  Nenhum modelo no registry.")
    else:
        k_effective = CHAMPION_K if manifest.status.value == "champion" else CHALLENGER_K
        print(f"  model_id        : {manifest.model_id}")
        print(f"  status          : {manifest.status.value.upper()}")
        print(f"  criteria_met    : {manifest.criteria_met}")
        print(f"  global_win_rate : {manifest.global_win_rate:.4f}")
        print(f"  n_labeled       : {manifest.n_labeled_decisions}")
        print(f"  k efetivo       : {k_effective} "
              f"({'CHAMPION_K' if manifest.status.value == 'champion' else 'CHALLENGER_K'})")

    # ──────────────────────────────────────────────
    # Seção 2 — verificação de rollback
    # ──────────────────────────────────────────────
    _print_section("2. Rollback Guard — Verificação Agora")
    print(f"  Thresholds configurados:")
    print(f"    consecutive_losses threshold : {ROLLBACK_MAX_CONSECUTIVE_LOSSES}")
    print(f"    winrate_drop threshold       : {ROLLBACK_WINRATE_DROP_THRESHOLD:.0%}")
    print(f"    sharpe_drop threshold        : {ROLLBACK_SHARPE_DROP_THRESHOLD:.0%}")
    print(f"    drawdown_multiplier          : {ROLLBACK_DRAWDOWN_MULTIPLIER}×")
    print(f"    evaluation_window            : {ROLLBACK_EVALUATION_WINDOW_DAYS} dias")
    print()
    status = guard.check()
    icon = "🔴 ROLLBACK ATIVO" if status.should_rollback else "🟢 OK"
    print(f"  Estado : {icon}")
    print(f"  Trigger: {status.trigger.value}")
    print(f"  Detalhe: {status.detail}")
    print(f"  Em     : {status.checked_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")

    # ──────────────────────────────────────────────
    # Seção 3 — histórico de rollback
    # ──────────────────────────────────────────────
    _print_section("3. Histórico de Eventos de Rollback")
    events = repo.get_rollback_events(limit=20)
    rollback_events = [e for e in events if e.get("should_rollback")]
    if not events:
        print("  Nenhum evento registrado ainda.")
    else:
        active_count = len(rollback_events)
        print(f"  Total (últimos 20): {len(events)} verificações, {active_count} com should_rollback=True")
        if rollback_events:
            print()
            print(f"  {'Data':>22} {'Trigger':<22} Detalhe")
            print(f"  {'-'*22} {'-'*22} {'-'*30}")
            for e in rollback_events[:10]:
                print(f"  {e['checked_at'][:19]:>22} {e['trigger']:<22} {e['detail'][:50]}")

    # ──────────────────────────────────────────────
    # seção 4 — rolling metrics (últimos N dias)
    # ──────────────────────────────────────────────
    rows = repo.get_challenger_log_for_analysis(symbol=symbol, limit=10_000)
    now = datetime.now(tz=UTC)
    cutoff = now - timedelta(days=window_days)
    recent = [r for r in rows if r.get("logged_at", "") >= cutoff.isoformat()]
    labeled = [r for r in recent if r.get("actual_label") is not None]
    model_rows = [r for r in labeled if r.get("adjustment_active")]
    heuristic_rows = [r for r in labeled if not r.get("adjustment_active")]

    _print_section(f"4. Rolling Metrics — últimos {window_days} dias")
    if not labeled:
        print("  Sem dados rotulados neste período.")
    else:
        for grp_label, grp in [("Heurística (adjustment_active=False)", heuristic_rows),
                                ("Modelo (adjustment_active=True)", model_rows)]:
            n = len(grp)
            if n == 0:
                print(f"\n  {grp_label}: 0 decisões")
                continue
            wins = sum(1 for r in grp if r["actual_label"] == 1)
            wr = wins / n
            sh = _sharpe([r["actual_label"] for r in grp])
            print(f"\n  {grp_label}:")
            print(f"    decisões            : {n}")
            print(f"    wins                : {wins} ({wr:.1%})")
            print(f"    Sharpe simplificado : {sh:.3f}" if sh is not None else "    Sharpe: incalculável")

    # ──────────────────────────────────────────────
    # Seção 5 — critério de promoção
    # ──────────────────────────────────────────────
    _print_section("5. Critério Champion → Fase 5")
    if manifest and manifest.status.value == "champion":
        wr_model = sum(1 for r in model_rows if r.get("actual_label") == 1) / max(len(model_rows), 1)
        wr_heur = sum(1 for r in heuristic_rows if r.get("actual_label") == 1) / max(len(heuristic_rows), 1)
        edge = wr_model - wr_heur
        print(f"  Winrate modelo     : {wr_model:.1%}")
        print(f"  Winrate heurística : {wr_heur:.1%}")
        print(f"  Edge (modelo-heur) : {edge:+.1%}")
        if edge >= 0.05 and not status.should_rollback and len(model_rows) >= 50:
            print("  → PRONTO para Fase 5 (edge ≥ 5%, rollback ok, volume ok)")
        else:
            reasons = []
            if edge < 0.05:
                reasons.append(f"edge {edge:+.1%} < 5%")
            if status.should_rollback:
                reasons.append(f"rollback ativo ({status.trigger.value})")
            if len(model_rows) < 50:
                reasons.append(f"volume insuficiente ({len(model_rows)}/50)")
            print(f"  → Ainda não: {', '.join(reasons)}")
    else:
        print("  Modelo ainda não é CHAMPION.")
        if manifest:
            print(f"  Status atual: {manifest.status.value}")
            print("  Use scripts/fase4_promote_to_champion.py quando critérios forem atingidos.")

    print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fase 4 Champion Monitor")
    parser.add_argument("--symbol", default=None, help="Filtrar por símbolo (ex: EURUSD)")
    parser.add_argument("--window-days", type=int, default=ROLLBACK_EVALUATION_WINDOW_DAYS,
                        help=f"Janela de análise em dias (padrão: {ROLLBACK_EVALUATION_WINDOW_DAYS})")
    args = parser.parse_args()
    main(symbol=args.symbol, window_days=args.window_days)
