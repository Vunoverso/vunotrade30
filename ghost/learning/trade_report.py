"""Gera relatório de análise de trades em linguagem humana simples.

Lê os trades fechados do banco, agrupa por símbolo e motivo de saída,
e produz um texto direto — sem jargão técnico — explicando o que funcionou,
o que não funcionou e o que pode melhorar.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models, ghost.persistence.metrics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ghost.core.models import CanonicalTrade, DataSource, TradeMetric


def _trade_metric_to_canonical(tm: TradeMetric) -> CanonicalTrade:
    """Converte TradeMetric (tabela legada) para CanonicalTrade para análise unificada."""
    return CanonicalTrade(
        trade_id=tm.cycle_id,
        order_id=None,
        decision_id=None,
        ticket=None,
        symbol=tm.symbol,
        side=tm.direction,
        lot_size=tm.lot_size,
        entry_price=tm.entry_price,
        exit_price=tm.exit_price,
        pnl=tm.pnl,
        pnl_pct=tm.pnl_pct,
        duration_minutes=tm.duration_minutes,
        exit_reason=tm.exit_reason,
        data_source=DataSource.LIVE,
        cycle_id=tm.cycle_id,
        opened_at=tm.timestamp,
        closed_at=tm.timestamp,
        notes="",
    )


# ── Mapeamento de exit_reason para linguagem humana ──────────────────────────
_EXIT_REASON_LABEL: dict[str, str] = {
    "take_profit": "atingiu o alvo de lucro",
    "stop_loss": "atingiu o stop (proteção de perda)",
    "trailing_stop": "stop móvel fechou no lucro",
    "ema200_inversion": "IA detectou inversão da tendência principal",
    "rsi_divergence": "IA detectou sinal de exaustão (RSI divergência)",
    "swing_level": "IA detectou barreira estrutural no caminho",
    "manual": "fechado manualmente",
    "timeout": "fechado por tempo máximo",
    "breakeven": "saiu no ponto de entrada (sem perda)",
}

_DIRECTION_LABEL = {"buy": "compra", "sell": "venda"}


def _exit_label(reason: str) -> str:
    return _EXIT_REASON_LABEL.get(reason.lower(), reason)


def _win_rate_comment(win_rate: float) -> str:
    if win_rate >= 65:
        return "ótimo aproveitamento"
    if win_rate >= 50:
        return "acima do empate — rentável"
    if win_rate >= 40:
        return "abaixo de 50% — precisa atenção"
    return "crítico — maioria das entradas perdendo"


def _pnl_comment(total_pnl: float) -> str:
    if total_pnl > 0:
        return f"+{total_pnl:.2f} (positivo)"
    if total_pnl == 0:
        return "zerado"
    return f"{total_pnl:.2f} (negativo)"


def _best_direction(trades: list[CanonicalTrade]) -> str | None:
    """Retorna o lado (compra/venda) com melhor taxa de acerto."""
    by_side: dict[str, list[float]] = {}
    for t in trades:
        by_side.setdefault(t.side, []).append(t.pnl)
    if len(by_side) < 2:
        return None
    rates = {
        side: sum(1 for p in pnls if p > 0) / len(pnls) * 100
        for side, pnls in by_side.items()
    }
    best = max(rates, key=lambda k: rates[k])
    worst = min(rates, key=lambda k: rates[k])
    diff = rates[best] - rates[worst]
    if diff < 10:
        return None  # diferença irrelevante
    return f"{_DIRECTION_LABEL.get(best, best)} ({rates[best]:.0f}% de acerto) vs {_DIRECTION_LABEL.get(worst, worst)} ({rates[worst]:.0f}%)"


def _avg_duration_comment(avg_minutes: float) -> str:
    if avg_minutes < 30:
        return f"{avg_minutes:.0f} min (trades muito rápidos)"
    if avg_minutes < 240:
        return f"{avg_minutes:.0f} min"
    hours = avg_minutes / 60
    return f"{hours:.1f} horas"


@dataclass
class SymbolAnalysis:
    """Análise resumida de um único símbolo."""

    symbol: str
    total: int
    wins: int
    losses: int
    win_rate: float
    total_pnl: float
    avg_pnl: float
    avg_duration_minutes: float
    best_exit: str | None
    worst_exit: str | None
    best_direction_note: str | None
    exit_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class TradeReportService:
    """Analisa trades fechados e gera relatório em linguagem humana."""

    def analyse(self, trades: list[CanonicalTrade]) -> str:
        """Recebe lista de trades e retorna relatório em texto simples.

        Parâmetros:
            trades: Trades fechados a analisar.

        Retorno:
            Texto do relatório.
        """
        if not trades:
            return "Nenhum trade fechado encontrado no período."

        by_symbol: dict[str, list[CanonicalTrade]] = {}
        for t in trades:
            by_symbol.setdefault(t.symbol, []).append(t)

        analyses = [self._analyse_symbol(sym, sym_trades) for sym, sym_trades in sorted(by_symbol.items())]
        return self._render(trades, analyses)

    # ── análise por símbolo ──────────────────────────────────────────────────

    def _analyse_symbol(self, symbol: str, trades: list[CanonicalTrade]) -> SymbolAnalysis:
        wins = [t for t in trades if t.pnl > 0]
        losses = [t for t in trades if t.pnl <= 0]
        total = len(trades)
        win_rate = len(wins) / total * 100 if total else 0.0
        total_pnl = sum(t.pnl for t in trades)
        avg_pnl = total_pnl / total if total else 0.0
        avg_duration = sum(t.duration_minutes for t in trades) / total if total else 0.0

        # exit reason breakdown
        exit_breakdown: dict[str, dict[str, Any]] = {}
        for t in trades:
            r = t.exit_reason.lower()
            entry = exit_breakdown.setdefault(r, {"count": 0, "wins": 0, "pnl": 0.0})
            entry["count"] += 1
            entry["pnl"] += t.pnl
            if t.pnl > 0:
                entry["wins"] += 1

        best_exit = None
        worst_exit = None
        if exit_breakdown:
            profitable = {r: d for r, d in exit_breakdown.items() if d["pnl"] > 0}
            losing = {r: d for r, d in exit_breakdown.items() if d["pnl"] < 0}
            if profitable:
                best_exit = max(profitable, key=lambda r: profitable[r]["pnl"])
            if losing:
                worst_exit = min(losing, key=lambda r: losing[r]["pnl"])

        return SymbolAnalysis(
            symbol=symbol,
            total=total,
            wins=len(wins),
            losses=len(losses),
            win_rate=win_rate,
            total_pnl=total_pnl,
            avg_pnl=avg_pnl,
            avg_duration_minutes=avg_duration,
            best_exit=best_exit,
            worst_exit=worst_exit,
            best_direction_note=_best_direction(trades),
            exit_breakdown=exit_breakdown,
        )

    # ── renderização do texto ────────────────────────────────────────────────

    def _render(self, all_trades: list[CanonicalTrade], analyses: list[SymbolAnalysis]) -> str:
        total = len(all_trades)
        all_wins = sum(a.wins for a in analyses)
        all_pnl = sum(a.total_pnl for a in analyses)
        global_wr = all_wins / total * 100 if total else 0.0

        lines: list[str] = []

        lines.append("=" * 56)
        lines.append("  RELATÓRIO DE TRADES — ANÁLISE DO ROBÔ")
        lines.append("=" * 56)
        lines.append("")
        lines.append(f"Total de trades analisados : {total}")
        lines.append(f"Ganhos / Perdas            : {all_wins} ganhos / {total - all_wins} perdas")
        lines.append(f"Taxa de acerto geral        : {global_wr:.1f}%  ({_win_rate_comment(global_wr)})")
        lines.append(f"Resultado financeiro total  : {_pnl_comment(all_pnl)}")
        lines.append("")

        # Ranking de símbolos
        by_pnl = sorted(analyses, key=lambda a: a.total_pnl, reverse=True)
        lines.append("DESEMPENHO POR ATIVO:")
        for a in by_pnl:
            star = "★" if a.total_pnl > 0 else "✗"
            lines.append(f"  {star} {a.symbol:<10} {a.win_rate:.0f}% acerto   resultado {_pnl_comment(a.total_pnl)}")
        lines.append("")

        # Detalhe por símbolo
        for a in analyses:
            lines.append("-" * 56)
            lines.append(f"  {a.symbol}")
            lines.append("-" * 56)
            lines.append(f"  Operações  : {a.total} ({a.wins} ganhou, {a.losses} perdeu)")
            lines.append(f"  Acerto     : {a.win_rate:.1f}%  — {_win_rate_comment(a.win_rate)}")
            lines.append(f"  Resultado  : {_pnl_comment(a.total_pnl)}  |  média por trade: {a.avg_pnl:+.2f}")
            lines.append(f"  Tempo médio: {_avg_duration_comment(a.avg_duration_minutes)}")

            if a.best_direction_note:
                lines.append(f"  Melhor lado: {a.best_direction_note}")

            if a.best_exit:
                pnl_val = a.exit_breakdown[a.best_exit]["pnl"]
                count = a.exit_breakdown[a.best_exit]["count"]
                lines.append(f"  O que deu certo  : quando {_exit_label(a.best_exit)} ({count}x, +{pnl_val:.2f})")

            if a.worst_exit:
                pnl_val = a.exit_breakdown[a.worst_exit]["pnl"]
                count = a.exit_breakdown[a.worst_exit]["count"]
                lines.append(f"  O que deu errado : quando {_exit_label(a.worst_exit)} ({count}x, {pnl_val:.2f})")

            # Recomendação automática
            rec = self._recommendation(a)
            if rec:
                lines.append(f"  Recomendação : {rec}")

            lines.append("")

        lines.append("=" * 56)
        lines.append("  O QUE O ROBÔ PODE MELHORAR")
        lines.append("=" * 56)
        for a in analyses:
            recs = self._detailed_recommendations(a)
            for r in recs:
                lines.append(f"  • {a.symbol}: {r}")
        lines.append("")

        return "\n".join(lines)

    def _recommendation(self, a: SymbolAnalysis) -> str | None:
        if a.win_rate < 40 and a.total > 5:
            return "taxa muito baixa — considere pausar este ativo ou revisar a direção"
        if a.win_rate >= 65 and a.total_pnl > 0:
            return "ativo funcionando bem — manter configuração atual"
        if a.total_pnl < 0 and a.win_rate >= 50:
            return "mais ganhos do que perdas, mas resultado negativo — stops muito largos ou alvos muito curtos"
        return None

    def _detailed_recommendations(self, a: SymbolAnalysis) -> list[str]:
        recs = []

        stop_loss_exits = a.exit_breakdown.get("stop_loss", {})
        tp_exits = a.exit_breakdown.get("take_profit", {})

        if stop_loss_exits.get("count", 0) > tp_exits.get("count", 0) and a.total > 4:
            recs.append("está parando no stop mais vezes do que chegando no alvo — talvez o stop esteja curto demais")

        if a.avg_duration_minutes < 15 and a.win_rate < 50:
            recs.append("trades fechando muito rápido e com baixo acerto — possível entrada em momento ruim")

        swing_exits = a.exit_breakdown.get("swing_level", {})
        if swing_exits.get("count", 0) >= 2:
            recs.append("IA fechou pelo menos 2 trades ao detectar barreira estrutural — a estratégia pode estar errando a direção nesses casos")

        ema_exits = a.exit_breakdown.get("ema200_inversion", {})
        if ema_exits.get("count", 0) >= 2:
            recs.append("IA fechou por inversão de tendência principal — as entradas podem estar acontecendo contra a tendência maior")

        if not recs:
            if a.total_pnl > 0:
                recs.append("nenhum problema identificado — o ativo está performando dentro do esperado")
            else:
                recs.append("resultado ainda negativo mas sem padrão claro de erro — aguardar mais trades para conclusão")

        return recs
