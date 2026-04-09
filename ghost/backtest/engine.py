"""Este módulo faz replay de candles com custos operacionais simplificados e não executa ordens reais no MT5.

Dependências externas: pandas.
Dependências internas: ghost.config.settings, ghost.core.analysis, ghost.core.models.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable

import pandas as pd

from ghost.config.settings import (
    BACKTEST_DEFAULT_COMMISSION_PER_LOT,
    BACKTEST_DEFAULT_INITIAL_BALANCE,
    BACKTEST_DEFAULT_SLIPPAGE_BPS,
    BACKTEST_DEFAULT_SPREAD_BPS,
    BACKTEST_DEFAULT_STOP_ATR_MULTIPLIER,
    BACKTEST_DEFAULT_SYMBOLS,
    BACKTEST_DEFAULT_TP_ATR_MULTIPLIER,
    BACKTEST_SYMBOL_COMMISSION_PER_LOT,
    BACKTEST_SYMBOL_SPREAD_BPS,
    BACKTEST_VOLATILITY_SLIPPAGE_MULTIPLIER_CAP,
    BACKTEST_VOLATILITY_SLIPPAGE_REFERENCE_BPS,
    FAST_TIMEFRAME,
    INITIAL_LOT,
    REENTRY_MAX_COUNT,
    REENTRY_MULTIPLIER,
)
from ghost.core.analysis import calculate_atr, calculate_sma
from ghost.core.models import ExitReason


HistoricalDataProvider = Callable[[str, str, int], pd.DataFrame]


@dataclass(frozen=True)
class BacktestExecutionConfig:
    """Agrupa os parâmetros operacionais usados no replay de backtest."""

    spread_bps: float = BACKTEST_DEFAULT_SPREAD_BPS
    slippage_bps: float = BACKTEST_DEFAULT_SLIPPAGE_BPS
    commission_per_lot: float = BACKTEST_DEFAULT_COMMISSION_PER_LOT
    base_lot: float = INITIAL_LOT
    max_reentries: int = REENTRY_MAX_COUNT
    reentry_multiplier: float = REENTRY_MULTIPLIER
    stop_atr_multiplier: float = BACKTEST_DEFAULT_STOP_ATR_MULTIPLIER
    take_profit_atr_multiplier: float = BACKTEST_DEFAULT_TP_ATR_MULTIPLIER


@dataclass
class BacktestEngine:
    """Executa um replay baseado em cruzamento de médias, ATR e custos simplificados."""

    data_provider: HistoricalDataProvider
    config: BacktestExecutionConfig = field(default_factory=BacktestExecutionConfig)

    def run(self, days: int = 90, symbols: tuple[str, ...] = BACKTEST_DEFAULT_SYMBOLS, initial_balance: float = BACKTEST_DEFAULT_INITIAL_BALANCE) -> dict[str, dict[str, float | int | list[dict[str, float | str]]]]:
        """Executa o backtest para um conjunto de símbolos.

        Parâmetros:
            days: Quantidade aproximada de dias históricos usados no replay.
            symbols: Símbolos incluídos no backtest.
            initial_balance: Banca inicial da simulação.

        Retorno:
            Um dicionário por símbolo contendo métricas e trades simulados.
        """

        results: dict[str, dict[str, float | int | list[dict[str, float | str]]]] = {}
        estimated_bars = max(days * 24 * self._bars_per_hour(FAST_TIMEFRAME), 300)
        for symbol in symbols:
            candle_data = self.data_provider(symbol, FAST_TIMEFRAME, estimated_bars)
            if candle_data.empty:
                results[symbol] = {
                    "initial_balance": initial_balance,
                    "final_balance": initial_balance,
                    "gross_pnl": 0.0,
                    "total_pnl": 0.0,
                    "total_commission": 0.0,
                    "total_slippage_cost": 0.0,
                    "total_spread_cost": 0.0,
                    "total_costs": 0.0,
                    "trade_count": 0,
                    "wins": 0,
                    "losses": 0,
                    "reentries": 0,
                    "max_drawdown_pct": 0.0,
                    "win_rate_pct": 0.0,
                    "profit_factor": 0.0,
                    "config": asdict(self.config),
                    "trades": [],
                }
                continue
            results[symbol] = self._simulate_symbol(symbol, candle_data, initial_balance)
        return results

    def _simulate_symbol(self, symbol: str, candle_data: pd.DataFrame, initial_balance: float) -> dict[str, float | int | list[dict[str, float | str]]]:
        working_data = candle_data.copy()
        working_data["sma_fast"] = calculate_sma(working_data, 10)
        working_data["sma_slow"] = calculate_sma(working_data, 30)
        balance = initial_balance
        peak_balance = initial_balance
        max_drawdown_pct = 0.0
        open_position: dict[str, float | int | str] | None = None
        trades: list[dict[str, float | int | str]] = []
        gross_pnl_total = 0.0
        total_commission = 0.0
        total_slippage_cost = 0.0
        total_spread_cost = 0.0
        reentries = 0

        for index in range(30, len(working_data)):
            current_window = working_data.iloc[: index + 1]
            current_row = working_data.iloc[index]
            current_price = float(current_row["close"])
            atr_value = calculate_atr(current_window.tail(20))
            signal_side = self._signal_side(current_row)
            if open_position is None:
                if signal_side is not None:
                    open_position = self._open_position(symbol, signal_side, current_price, atr_value, str(current_row["time"]), reentry_count=0)
                continue

            exit_signal = self._resolve_exit(open_position, current_row)
            if exit_signal is None:
                continue

            trade = self._close_position(symbol, open_position, float(exit_signal["base_exit_price"]), atr_value, str(exit_signal["exit_reason"]), str(current_row["time"]))
            trades.append(trade)
            balance += float(trade["pnl"])
            gross_pnl_total += float(trade["gross_pnl"])
            total_commission += float(trade["commission"])
            total_slippage_cost += float(trade["slippage_cost"])
            total_spread_cost += float(trade["spread_cost"])
            peak_balance = max(peak_balance, balance)
            if peak_balance > 0:
                max_drawdown_pct = max(max_drawdown_pct, ((peak_balance - balance) / peak_balance) * 100.0)

            should_reenter = (
                str(exit_signal["exit_reason"]) == ExitReason.STOP_LOSS.value
                and signal_side == str(open_position["side"])
                and int(open_position["reentry_count"]) < self.config.max_reentries
            )
            if should_reenter:
                next_reentry_count = int(open_position["reentry_count"]) + 1
                reentries += 1
                open_position = self._open_position(symbol, signal_side, current_price, atr_value, str(current_row["time"]), reentry_count=next_reentry_count)
                continue
            open_position = None

        if open_position is not None:
            final_row = working_data.iloc[-1]
            final_atr = calculate_atr(working_data.tail(20))
            trade = self._close_position(symbol, open_position, float(final_row["close"]), final_atr, ExitReason.END_OF_DATA.value, str(final_row["time"]))
            trades.append(trade)
            balance += float(trade["pnl"])
            gross_pnl_total += float(trade["gross_pnl"])
            total_commission += float(trade["commission"])
            total_slippage_cost += float(trade["slippage_cost"])
            total_spread_cost += float(trade["spread_cost"])
            peak_balance = max(peak_balance, balance)
            if peak_balance > 0:
                max_drawdown_pct = max(max_drawdown_pct, ((peak_balance - balance) / peak_balance) * 100.0)

        wins = sum(1 for trade in trades if float(trade["pnl"]) > 0)
        losses = sum(1 for trade in trades if float(trade["pnl"]) <= 0)
        total_pnl = balance - initial_balance
        gross_wins = sum(float(trade["gross_pnl"]) for trade in trades if float(trade["gross_pnl"]) > 0)
        gross_losses = abs(sum(float(trade["gross_pnl"]) for trade in trades if float(trade["gross_pnl"]) < 0))
        profit_factor = (gross_wins / gross_losses) if gross_losses > 0 else (gross_wins if gross_wins > 0 else 0.0)
        win_rate_pct = (wins / len(trades) * 100.0) if trades else 0.0
        return {
            "initial_balance": initial_balance,
            "final_balance": balance,
            "gross_pnl": gross_pnl_total,
            "total_pnl": total_pnl,
            "total_commission": total_commission,
            "total_slippage_cost": total_slippage_cost,
            "total_spread_cost": total_spread_cost,
            "total_costs": total_commission + total_slippage_cost + total_spread_cost,
            "trade_count": len(trades),
            "wins": wins,
            "losses": losses,
            "reentries": reentries,
            "max_drawdown_pct": round(max_drawdown_pct, 4),
            "win_rate_pct": round(win_rate_pct, 2),
            "profit_factor": round(profit_factor, 4),
            "config": asdict(self.config),
            "trades": trades,
        }

    def _open_position(self, symbol: str, side: str, reference_price: float, atr_value: float, entry_time: str, reentry_count: int) -> dict[str, float | int | str]:
        lot_size = self.config.base_lot * (self.config.reentry_multiplier ** reentry_count)
        adjusted_entry_price, spread_cost, slippage_cost, effective_spread_bps, effective_slippage_bps = self._apply_execution_costs(
            symbol=symbol,
            reference_price=reference_price,
            atr_value=atr_value,
            side=side,
            lot_size=lot_size,
            is_entry=True,
        )
        stop_distance = max(atr_value * self.config.stop_atr_multiplier, 1e-6)
        take_profit_distance = max(atr_value * self.config.take_profit_atr_multiplier, 1e-6)
        if side == "buy":
            stop_loss = adjusted_entry_price - stop_distance
            take_profit = adjusted_entry_price + take_profit_distance
        else:
            stop_loss = adjusted_entry_price + stop_distance
            take_profit = adjusted_entry_price - take_profit_distance
        return {
            "side": side,
            "entry_price": adjusted_entry_price,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "entry_time": entry_time,
            "reentry_count": reentry_count,
            "lot_size": lot_size,
            "entry_spread_cost": spread_cost,
            "entry_slippage_cost": slippage_cost,
            "entry_effective_spread_bps": effective_spread_bps,
            "entry_effective_slippage_bps": effective_slippage_bps,
        }

    def _close_position(self, symbol: str, open_position: dict[str, float | int | str], base_exit_price: float, atr_value: float, exit_reason: str, exit_time: str) -> dict[str, float | int | str]:
        lot_size = float(open_position["lot_size"])
        exit_price, exit_spread_cost, exit_slippage_cost, exit_effective_spread_bps, exit_effective_slippage_bps = self._apply_execution_costs(
            symbol=symbol,
            reference_price=base_exit_price,
            atr_value=atr_value,
            side=str(open_position["side"]),
            lot_size=lot_size,
            is_entry=False,
        )
        if str(open_position["side"]) == "buy":
            gross_pnl = (exit_price - float(open_position["entry_price"])) * 100000.0 * lot_size
        else:
            gross_pnl = (float(open_position["entry_price"]) - exit_price) * 100000.0 * lot_size
        commission = self._resolve_commission_per_lot(symbol) * lot_size
        total_spread_cost = float(open_position["entry_spread_cost"]) + exit_spread_cost
        total_slippage_cost = float(open_position["entry_slippage_cost"]) + exit_slippage_cost
        pnl = gross_pnl - commission
        return {
            "side": str(open_position["side"]),
            "entry_price": float(open_position["entry_price"]),
            "exit_price": exit_price,
            "gross_pnl": gross_pnl,
            "pnl": pnl,
            "commission": commission,
            "spread_cost": total_spread_cost,
            "slippage_cost": total_slippage_cost,
            "reason": exit_reason,
            "entry_time": str(open_position["entry_time"]),
            "exit_time": exit_time,
            "lot_size": lot_size,
            "reentry_count": int(open_position["reentry_count"]),
            "effective_spread_bps": round((float(open_position["entry_effective_spread_bps"]) + exit_effective_spread_bps) / 2.0, 4),
            "effective_slippage_bps": round((float(open_position["entry_effective_slippage_bps"]) + exit_effective_slippage_bps) / 2.0, 4),
        }

    def _resolve_exit(self, open_position: dict[str, float | int | str], current_row: pd.Series) -> dict[str, float | str] | None:
        if str(open_position["side"]) == "buy":
            if float(current_row["low"]) <= float(open_position["stop_loss"]):
                return {"base_exit_price": float(open_position["stop_loss"]), "exit_reason": ExitReason.STOP_LOSS.value}
            if float(current_row["high"]) >= float(open_position["take_profit"]):
                return {"base_exit_price": float(open_position["take_profit"]), "exit_reason": ExitReason.TAKE_PROFIT.value}
            return None
        if float(current_row["high"]) >= float(open_position["stop_loss"]):
            return {"base_exit_price": float(open_position["stop_loss"]), "exit_reason": ExitReason.STOP_LOSS.value}
        if float(current_row["low"]) <= float(open_position["take_profit"]):
            return {"base_exit_price": float(open_position["take_profit"]), "exit_reason": ExitReason.TAKE_PROFIT.value}
        return None

    def _apply_execution_costs(self, symbol: str, reference_price: float, atr_value: float, side: str, lot_size: float, is_entry: bool) -> tuple[float, float, float, float, float]:
        effective_spread_bps = self._resolve_symbol_spread_bps(symbol)
        effective_slippage_bps = self._resolve_effective_slippage_bps(reference_price, atr_value)
        spread_adjustment = self._bps_to_price(reference_price, effective_spread_bps)
        slippage_adjustment = self._bps_to_price(reference_price, effective_slippage_bps)
        direction_factor = 1.0 if side == "buy" else -1.0
        if not is_entry:
            direction_factor *= -1.0
        adjusted_price = reference_price + ((spread_adjustment + slippage_adjustment) * direction_factor)
        spread_cost = spread_adjustment * 100000.0 * lot_size
        slippage_cost = slippage_adjustment * 100000.0 * lot_size
        return adjusted_price, spread_cost, slippage_cost, effective_spread_bps, effective_slippage_bps

    def _resolve_symbol_spread_bps(self, symbol: str) -> float:
        return float(BACKTEST_SYMBOL_SPREAD_BPS.get(symbol, self.config.spread_bps))

    def _resolve_commission_per_lot(self, symbol: str) -> float:
        return float(BACKTEST_SYMBOL_COMMISSION_PER_LOT.get(symbol, self.config.commission_per_lot))

    def _resolve_effective_slippage_bps(self, reference_price: float, atr_value: float) -> float:
        if reference_price <= 0:
            return self.config.slippage_bps
        volatility_bps = (atr_value / reference_price) * 10000.0
        volatility_multiplier = 1.0 + min(volatility_bps / BACKTEST_VOLATILITY_SLIPPAGE_REFERENCE_BPS, BACKTEST_VOLATILITY_SLIPPAGE_MULTIPLIER_CAP)
        return round(self.config.slippage_bps * volatility_multiplier, 4)

    @staticmethod
    def _signal_side(current_row: pd.Series) -> str | None:
        if float(current_row["sma_fast"]) > float(current_row["sma_slow"]):
            return "buy"
        if float(current_row["sma_fast"]) < float(current_row["sma_slow"]):
            return "sell"
        return None

    @staticmethod
    def _bps_to_price(reference_price: float, basis_points: float) -> float:
        return reference_price * (basis_points / 10000.0)

    @staticmethod
    def _bars_per_hour(timeframe: str) -> int:
        timeframe_map = {
            "M1": 60,
            "M5": 12,
            "M15": 4,
            "M30": 2,
            "H1": 1,
            "H4": 1,
            "D1": 1,
        }
        return timeframe_map.get(timeframe, 12)
