"""Fase 0.5 — Métricas completas de edge da estratégia base.

Calcula: base_winrate, Sharpe, max drawdown, payoff ratio, profit factor.
Breakdown: por regime, ativo, sessão de mercado.
Identifica subsets com edge.

Uso: python scripts/fase05_edge_metrics.py
"""

import sqlite3
import math
from datetime import datetime
from pathlib import Path

DB_PATH = Path("data/metrics.sqlite3")


def _session_from_ts(ts_str: str) -> str:
    """Classifica timestamp em sessão de mercado."""
    try:
        dt = datetime.fromisoformat(ts_str)
        h = dt.hour
        if 0 <= h < 8:
            return "Asia"
        elif 8 <= h < 13:
            return "London"
        elif 13 <= h < 17:
            return "NY_overlap"
        elif 17 <= h < 21:
            return "NY_late"
        else:
            return "Off_hours"
    except (ValueError, TypeError):
        return "Unknown"


def _day_of_week(ts_str: str) -> str:
    """Retorna dia da semana."""
    try:
        dt = datetime.fromisoformat(ts_str)
        return ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][dt.weekday()]
    except (ValueError, TypeError):
        return "Unknown"


def _calc_metrics(trades: list[dict]) -> dict:
    """Calcula métricas para uma lista de trades."""
    if not trades:
        return {"n": 0}
    
    pnls = [t["pnl"] for t in trades]
    n = len(pnls)
    wins = [p for p in pnls if p > 0.0001]
    losses = [p for p in pnls if p < -0.0001]
    
    total_pnl = sum(pnls)
    avg_pnl = total_pnl / n
    winrate = len(wins) / n if n else 0
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = sum(losses) / len(losses) if losses else 0
    payoff = abs(avg_win / avg_loss) if avg_loss else float("inf")
    
    # Profit factor
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    
    # Sharpe (daily approx — usando PnL por trade)
    if n > 1:
        mean = avg_pnl
        std = math.sqrt(sum((p - mean) ** 2 for p in pnls) / (n - 1))
        sharpe = (mean / std) * math.sqrt(252) if std > 0 else 0
    else:
        sharpe = 0
    
    # Max drawdown
    cumulative = 0
    peak = 0
    max_dd = 0
    for p in pnls:
        cumulative += p
        if cumulative > peak:
            peak = cumulative
        dd = peak - cumulative
        if dd > max_dd:
            max_dd = dd
    
    # Expectancy
    expectancy = winrate * avg_win + (1 - winrate) * avg_loss
    
    return {
        "n": n,
        "winrate": winrate,
        "avg_pnl": avg_pnl,
        "total_pnl": total_pnl,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "payoff": payoff,
        "profit_factor": profit_factor,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
        "expectancy": expectancy,
    }


def _fmt(m: dict) -> str:
    """Formata métricas para exibição."""
    if m["n"] == 0:
        return "  (sem trades)"
    return (
        f"  n={m['n']:<4} WR={m['winrate']:.1%}  "
        f"AvgPnL={m['avg_pnl']:>+8.2f}  TotalPnL={m['total_pnl']:>+9.2f}  "
        f"Payoff={m['payoff']:.2f}  PF={m['profit_factor']:.2f}  "
        f"Sharpe={m['sharpe']:.2f}  MaxDD={m['max_drawdown']:.2f}  "
        f"E[PnL]={m['expectancy']:>+.2f}"
    )


def main():
    db = sqlite3.connect(str(DB_PATH))
    db.row_factory = sqlite3.Row

    # Carregar todos os trades com regime (via snapshot ou canonical)
    all_trades = []
    rows = db.execute("""
        SELECT t.symbol, t.pnl, t.pnl_pct, t.duration_minutes, t.exit_reason,
               t.cycle_id, t.timestamp, t.direction,
               COALESCE(s.market_regime, d.market_regime) as regime
        FROM trade_metrics t
        LEFT JOIN decision_feature_snapshots s ON s.cycle_id = t.cycle_id AND s.symbol = t.symbol
        LEFT JOIN canonical_decisions d ON d.cycle_id = t.cycle_id AND d.symbol = t.symbol
    """).fetchall()
    
    for r in rows:
        all_trades.append({
            "symbol": r["symbol"],
            "pnl": r["pnl"],
            "pnl_pct": r["pnl_pct"],
            "duration": r["duration_minutes"],
            "exit_reason": r["exit_reason"],
            "cycle_id": r["cycle_id"],
            "timestamp": r["timestamp"],
            "direction": r["direction"],
            "regime": r["regime"] or "unknown",
            "session": _session_from_ts(r["timestamp"]),
            "day": _day_of_week(r["timestamp"]),
        })

    db.close()

    # =====================================================
    # GERAL
    # =====================================================
    print("=" * 80)
    print("FASE 0.5 — EDGE DA ESTRATÉGIA BASE")
    print("=" * 80)
    
    m = _calc_metrics(all_trades)
    print(f"\n### GERAL ({m['n']} trades)")
    print(_fmt(m))
    print(f"\n  >>> base_winrate = {m['winrate']:.4f}")
    
    # =====================================================
    # POR REGIME
    # =====================================================
    print(f"\n{'='*80}")
    print("POR REGIME")
    print("=" * 80)
    regimes = sorted(set(t["regime"] for t in all_trades))
    for regime in regimes:
        sub = [t for t in all_trades if t["regime"] == regime]
        m = _calc_metrics(sub)
        print(f"\n  [{regime}]")
        print(_fmt(m))

    # =====================================================
    # POR ATIVO
    # =====================================================
    print(f"\n{'='*80}")
    print("POR ATIVO")
    print("=" * 80)
    symbols = sorted(set(t["symbol"] for t in all_trades))
    for sym in symbols:
        sub = [t for t in all_trades if t["symbol"] == sym]
        m = _calc_metrics(sub)
        tag = " *** EDGE" if m["n"] >= 5 and m["winrate"] > 0.50 and m["payoff"] >= 1.0 else ""
        print(f"\n  [{sym}]{tag}")
        print(_fmt(m))

    # =====================================================
    # POR SESSÃO
    # =====================================================
    print(f"\n{'='*80}")
    print("POR SESSÃO")
    print("=" * 80)
    sessions = sorted(set(t["session"] for t in all_trades))
    for sess in sessions:
        sub = [t for t in all_trades if t["session"] == sess]
        m = _calc_metrics(sub)
        tag = " *** EDGE" if m["n"] >= 5 and m["winrate"] > 0.50 and m["payoff"] >= 1.0 else ""
        print(f"\n  [{sess}]{tag}")
        print(_fmt(m))

    # =====================================================
    # POR DIA DA SEMANA
    # =====================================================
    print(f"\n{'='*80}")
    print("POR DIA DA SEMANA")
    print("=" * 80)
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    for d in days:
        sub = [t for t in all_trades if t["day"] == d]
        if sub:
            m = _calc_metrics(sub)
            print(f"\n  [{d}]")
            print(_fmt(m))

    # =====================================================
    # POR REGIME × ATIVO (top combos)
    # =====================================================
    print(f"\n{'='*80}")
    print("REGIME × ATIVO (mín 3 trades)")
    print("=" * 80)
    combos = {}
    for t in all_trades:
        key = f"{t['regime']}|{t['symbol']}"
        combos.setdefault(key, []).append(t)
    
    for key in sorted(combos.keys()):
        sub = combos[key]
        if len(sub) >= 3:
            m = _calc_metrics(sub)
            tag = " *** EDGE" if m["winrate"] > 0.55 and m["payoff"] >= 1.0 else ""
            print(f"\n  [{key}]{tag}")
            print(_fmt(m))

    # =====================================================
    # POR SESSÃO × ATIVO (top combos)
    # =====================================================
    print(f"\n{'='*80}")
    print("SESSÃO × ATIVO (mín 3 trades)")
    print("=" * 80)
    combos = {}
    for t in all_trades:
        key = f"{t['session']}|{t['symbol']}"
        combos.setdefault(key, []).append(t)
    
    for key in sorted(combos.keys()):
        sub = combos[key]
        if len(sub) >= 3:
            m = _calc_metrics(sub)
            tag = " *** EDGE" if m["winrate"] > 0.55 and m["payoff"] >= 1.0 else ""
            print(f"\n  [{key}]{tag}")
            print(_fmt(m))

    # =====================================================
    # POR EXIT REASON
    # =====================================================
    print(f"\n{'='*80}")
    print("POR EXIT REASON")
    print("=" * 80)
    reasons = sorted(set(t["exit_reason"] for t in all_trades))
    for reason in reasons:
        sub = [t for t in all_trades if t["exit_reason"] == reason]
        m = _calc_metrics(sub)
        print(f"\n  [{reason}]")
        print(_fmt(m))

    # =====================================================
    # RESUMO: subsets com edge identificável
    # =====================================================
    print(f"\n{'='*80}")
    print("SUBSETS COM EDGE IDENTIFICÁVEL (WR>50%, Payoff>=1.0, n>=5)")
    print("=" * 80)
    
    found = False
    # Ativos
    for sym in symbols:
        sub = [t for t in all_trades if t["symbol"] == sym]
        m = _calc_metrics(sub)
        if m["n"] >= 5 and m["winrate"] > 0.50 and m["payoff"] >= 1.0:
            print(f"  ATIVO {sym}: WR={m['winrate']:.1%} Payoff={m['payoff']:.2f} n={m['n']} PF={m['profit_factor']:.2f}")
            found = True
    # Sessões
    for sess in sessions:
        sub = [t for t in all_trades if t["session"] == sess]
        m = _calc_metrics(sub)
        if m["n"] >= 5 and m["winrate"] > 0.50 and m["payoff"] >= 1.0:
            print(f"  SESSÃO {sess}: WR={m['winrate']:.1%} Payoff={m['payoff']:.2f} n={m['n']} PF={m['profit_factor']:.2f}")
            found = True
    
    if not found:
        print("  NENHUM subset com edge claro encontrado.")
    
    print(f"\n{'='*80}")
    print("FIM DA ANÁLISE FASE 0.5")
    print("=" * 80)


if __name__ == "__main__":
    main()
