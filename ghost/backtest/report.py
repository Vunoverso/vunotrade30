"""Este módulo faz consolidação e serialização de relatórios de backtest e não executa replay nem toca o MT5 real.

Dependências externas: nenhuma.
Dependências internas: nenhuma.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class BacktestReportBuilder:
    """Consolida métricas finais e serializa relatórios de backtest."""

    def build_summary(self, results: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Consolida um resumo agregado a partir dos resultados por símbolo.

        Parâmetros:
            results: Resultados produzidos pelo backtest engine.

        Retorno:
            Um dicionário com resumo agregado e detalhes por símbolo.
        """

        total_pnl = sum(float(result.get("total_pnl", 0.0)) for result in results.values())
        gross_pnl = sum(float(result.get("gross_pnl", 0.0)) for result in results.values())
        total_trades = sum(int(result.get("trade_count", 0)) for result in results.values())
        wins = sum(int(result.get("wins", 0)) for result in results.values())
        losses = sum(int(result.get("losses", 0)) for result in results.values())
        reentries = sum(int(result.get("reentries", 0)) for result in results.values())
        total_commission = sum(float(result.get("total_commission", 0.0)) for result in results.values())
        total_slippage_cost = sum(float(result.get("total_slippage_cost", 0.0)) for result in results.values())
        total_spread_cost = sum(float(result.get("total_spread_cost", 0.0)) for result in results.values())
        total_costs = sum(float(result.get("total_costs", 0.0)) for result in results.values())
        average_spread_bps = self._average_trade_metric(results, "effective_spread_bps")
        average_slippage_bps = self._average_trade_metric(results, "effective_slippage_bps")
        win_rate = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
        average_pnl = (total_pnl / total_trades) if total_trades > 0 else 0.0
        gross_wins = sum(
            sum(float(trade.get("gross_pnl", 0.0)) for trade in result.get("trades", []) if float(trade.get("gross_pnl", 0.0)) > 0)
            for result in results.values()
        )
        gross_losses = abs(
            sum(
                sum(float(trade.get("gross_pnl", 0.0)) for trade in result.get("trades", []) if float(trade.get("gross_pnl", 0.0)) < 0)
                for result in results.values()
            )
        )
        profit_factor = (gross_wins / gross_losses) if gross_losses > 0 else (gross_wins if gross_wins > 0 else 0.0)
        best_symbol = max(results.items(), key=lambda item: float(item[1].get("total_pnl", 0.0)), default=("", {}))[0]
        worst_symbol = min(results.items(), key=lambda item: float(item[1].get("total_pnl", 0.0)), default=("", {}))[0]
        return {
            "gross_pnl": gross_pnl,
            "total_pnl": total_pnl,
            "total_trades": total_trades,
            "wins": wins,
            "losses": losses,
            "reentries": reentries,
            "win_rate_pct": round(win_rate, 2),
            "average_pnl": round(average_pnl, 4),
            "profit_factor": round(profit_factor, 4),
            "total_commission": round(total_commission, 4),
            "total_slippage_cost": round(total_slippage_cost, 4),
            "total_spread_cost": round(total_spread_cost, 4),
            "total_costs": round(total_costs, 4),
            "average_spread_bps": round(average_spread_bps, 4),
            "average_slippage_bps": round(average_slippage_bps, 4),
            "best_symbol": best_symbol,
            "worst_symbol": worst_symbol,
            "symbols": results,
        }

    @staticmethod
    def _average_trade_metric(results: dict[str, dict[str, Any]], key: str) -> float:
        values = [
            float(trade.get(key, 0.0))
            for result in results.values()
            for trade in result.get("trades", [])
            if key in trade
        ]
        if not values:
            return 0.0
        return sum(values) / len(values)

    def save_json_report(self, report: dict[str, Any], output_path: Path) -> None:
        """Salva o relatório consolidado em formato JSON.

        Parâmetros:
            report: Estrutura serializável do relatório.
            output_path: Caminho final do arquivo JSON.

        Retorno:
            Nenhum.
        """

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as report_file:
            json.dump(report, report_file, indent=2, ensure_ascii=False)
