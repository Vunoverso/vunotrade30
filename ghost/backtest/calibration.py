"""Este módulo faz calibração controlada de confluência por símbolo e não envia ordens reais nem acessa MT5 diretamente.

Dependências externas: pandas.
Dependências internas: ghost.backtest.engine, ghost.config.settings, ghost.core.analysis, ghost.core.models, ghost.core.signals.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pandas as pd

from ghost.backtest.engine import BacktestEngine, BacktestExecutionConfig, HistoricalDataProvider
from ghost.config.settings import BACKTEST_DEFAULT_INITIAL_BALANCE, BACKTEST_DEFAULT_SYMBOLS, FAST_TIMEFRAME, PIVOT_TIMEFRAME, SLOW_TIMEFRAME, TREND_FAST_CANDLES, TREND_SLOW_CANDLES, get_symbol_settings
from ghost.core.analysis import build_technical_analysis
from ghost.core.models import AssetType, ExitReason, MarketStatus, Signal, SymbolConfluenceProfile, signal_to_order_side
from ghost.core.signals import determine_base_signal


@dataclass(frozen=True)
class CalibrationCandidate:
    """Representa um candidato de calibração de pesos e thresholds por símbolo."""

    name: str
    threshold_trending: float
    threshold_ranging: float
    threshold_volatile: float
    weights_trending: dict[str, float]
    weights_ranging: dict[str, float]
    weights_volatile: dict[str, float]

    def as_profile(self, symbol: str, calibration_score: float, metrics: dict[str, Any]) -> SymbolConfluenceProfile:
        """Converte o candidato em um perfil calibrado persistível.

        Parâmetros:
            symbol: Símbolo associado ao perfil.
            calibration_score: Score final do candidato no replay controlado.
            metrics: Métricas resumidas do replay do candidato.

        Retorno:
            Um SymbolConfluenceProfile pronto para persistência.
        """

        return SymbolConfluenceProfile(
            symbol=symbol,
            source=f"backtest:{self.name}",
            threshold_trending=self.threshold_trending,
            threshold_ranging=self.threshold_ranging,
            threshold_volatile=self.threshold_volatile,
            weights_trending=self.weights_trending,
            weights_ranging=self.weights_ranging,
            weights_volatile=self.weights_volatile,
            calibration_score=calibration_score,
            metrics=metrics,
            updated_at=datetime.now(tz=UTC),
        )


@dataclass
class ConfluenceCalibrator:
    """Executa replay controlado para sugerir perfis calibrados de confluência."""

    data_provider: HistoricalDataProvider
    execution_config: BacktestExecutionConfig = BacktestExecutionConfig()

    def run(
        self,
        days: int = 30,
        symbols: tuple[str, ...] = BACKTEST_DEFAULT_SYMBOLS,
        initial_balance: float = BACKTEST_DEFAULT_INITIAL_BALANCE,
    ) -> dict[str, Any]:
        """Executa a calibração controlada para um conjunto de símbolos.

        Parâmetros:
            days: Janela aproximada de histórico em dias.
            symbols: Símbolos incluídos na calibração.
            initial_balance: Banca inicial do replay para cada candidato.

        Retorno:
            Um relatório serializável com candidatos e perfis recomendados por símbolo.
        """

        generated_at = datetime.now(tz=UTC)
        run_id = uuid4().hex
        estimated_fast_bars = max(days * 24 * BacktestEngine._bars_per_hour(FAST_TIMEFRAME), 400)
        estimated_slow_bars = max(days * 24 * BacktestEngine._bars_per_hour(SLOW_TIMEFRAME), TREND_SLOW_CANDLES + 40)
        estimated_daily_bars = max(days + 10, 15)
        report: dict[str, Any] = {
            "run_id": run_id,
            "generated_at_utc": generated_at.isoformat(),
            "days": days,
            "initial_balance": initial_balance,
            "candidate_pool_size": 0,
            "candidates_evaluated": 0,
            "candidate_names": [],
            "symbols": {},
        }
        candidate_names: set[str] = set()
        for symbol in symbols:
            fast_data = self.data_provider(symbol, FAST_TIMEFRAME, estimated_fast_bars)
            slow_data = self.data_provider(symbol, SLOW_TIMEFRAME, estimated_slow_bars)
            daily_data = self.data_provider(symbol, PIVOT_TIMEFRAME, estimated_daily_bars)
            candidate_profiles = _build_candidate_profiles(symbol)
            candidate_names.update(candidate.name for candidate in candidate_profiles)
            report["candidates_evaluated"] += len(candidate_profiles)
            candidates_report: list[dict[str, Any]] = []
            best_profile: SymbolConfluenceProfile | None = None
            for candidate in candidate_profiles:
                metrics = self._simulate_candidate(symbol, fast_data, slow_data, daily_data, candidate, initial_balance)
                calibration_score = _build_calibration_score(metrics)
                profile = candidate.as_profile(symbol=symbol, calibration_score=calibration_score, metrics=metrics)
                candidates_report.append({
                    "candidate": candidate.name,
                    "calibration_score": calibration_score,
                    "metrics": metrics,
                    "profile": profile.as_metadata(),
                })
                if best_profile is None or calibration_score > best_profile.calibration_score:
                    best_profile = profile
            report["symbols"][symbol] = {
                "asset_type": get_symbol_settings(symbol).asset_type.value,
                "candidate_count": len(candidates_report),
                "recommended_profile": None if best_profile is None else _serialize_profile(best_profile),
                "candidates": sorted(candidates_report, key=lambda item: float(item["calibration_score"]), reverse=True),
            }
        report["candidate_pool_size"] = len(candidate_names)
        report["candidate_names"] = sorted(candidate_names)
        return report

    def _simulate_candidate(
        self,
        symbol: str,
        fast_data: pd.DataFrame,
        slow_data: pd.DataFrame,
        daily_data: pd.DataFrame,
        candidate: CalibrationCandidate,
        initial_balance: float,
    ) -> dict[str, Any]:
        working_fast = fast_data.copy()
        if working_fast.empty or slow_data.empty:
            return {
                "trade_count": 0,
                "wins": 0,
                "losses": 0,
                "total_pnl": 0.0,
                "win_rate_pct": 0.0,
                "profit_factor": 0.0,
                "max_drawdown_pct": 0.0,
            }
        balance = initial_balance
        peak_balance = initial_balance
        max_drawdown_pct = 0.0
        wins = 0
        losses = 0
        gross_wins = 0.0
        gross_losses = 0.0
        open_position: dict[str, Any] | None = None
        trade_count = 0
        cost_model = BacktestEngine(data_provider=self.data_provider, config=self.execution_config)
        for index in range(max(TREND_FAST_CANDLES, 40), len(working_fast)):
            current_row = working_fast.iloc[index]
            if open_position is not None:
                exit_payload = _resolve_replay_exit(open_position, current_row)
                if exit_payload is not None:
                    trade = _close_replay_position(cost_model, symbol, open_position, float(exit_payload["base_exit_price"]), float(open_position["atr_value"]), str(exit_payload["exit_reason"]))
                    trade_count += 1
                    balance += float(trade["pnl"])
                    if float(trade["pnl"]) > 0:
                        wins += 1
                        gross_wins += float(trade["gross_pnl"])
                    else:
                        losses += 1
                        gross_losses += abs(float(trade["gross_pnl"]))
                    peak_balance = max(peak_balance, balance)
                    if peak_balance > 0:
                        max_drawdown_pct = max(max_drawdown_pct, ((peak_balance - balance) / peak_balance) * 100.0)
                    open_position = None
            if open_position is not None:
                continue
            fast_window = working_fast.iloc[: index + 1].tail(TREND_FAST_CANDLES).reset_index(drop=True)
            slow_window = slow_data[slow_data["time"] <= current_row["time"]].tail(TREND_SLOW_CANDLES).reset_index(drop=True)
            daily_window = daily_data[daily_data["time"] <= current_row["time"]].tail(1).reset_index(drop=True)
            if fast_window.empty or slow_window.empty or daily_window.empty:
                continue
            symbol_settings = get_symbol_settings(symbol)
            technical_analysis = build_technical_analysis(
                symbol=symbol,
                asset_type=symbol_settings.asset_type,
                market_status=MarketStatus.OPEN,
                bid_price=float(current_row["close"]),
                ask_price=float(current_row["close"]),
                fast_candle_data=fast_window,
                slow_candle_data=slow_window,
                daily_candle_data=daily_window,
            )
            technical_analysis = replace(
                technical_analysis,
                metadata={
                    **technical_analysis.metadata,
                    "confluence_profile": candidate.as_profile(symbol=symbol, calibration_score=0.0, metrics={}).as_metadata(),
                },
            )
            decision = determine_base_signal(technical_analysis)
            order_side = signal_to_order_side(decision.signal)
            if order_side is None:
                continue
            open_position = _open_replay_position(cost_model, symbol, order_side.value, float(current_row["close"]), technical_analysis.atr_value)
        if open_position is not None:
            trade = _close_replay_position(cost_model, symbol, open_position, float(working_fast.iloc[-1]["close"]), float(open_position["atr_value"]), ExitReason.END_OF_DATA.value)
            trade_count += 1
            balance += float(trade["pnl"])
            if float(trade["pnl"]) > 0:
                wins += 1
                gross_wins += float(trade["gross_pnl"])
            else:
                losses += 1
                gross_losses += abs(float(trade["gross_pnl"]))
            peak_balance = max(peak_balance, balance)
            if peak_balance > 0:
                max_drawdown_pct = max(max_drawdown_pct, ((peak_balance - balance) / peak_balance) * 100.0)
        total_pnl = balance - initial_balance
        win_rate_pct = (wins / trade_count * 100.0) if trade_count > 0 else 0.0
        profit_factor = (gross_wins / gross_losses) if gross_losses > 0 else (gross_wins if gross_wins > 0 else 0.0)
        return {
            "trade_count": trade_count,
            "wins": wins,
            "losses": losses,
            "total_pnl": round(total_pnl, 4),
            "win_rate_pct": round(win_rate_pct, 2),
            "profit_factor": round(profit_factor, 4),
            "max_drawdown_pct": round(max_drawdown_pct, 4),
        }


def _open_replay_position(cost_model: BacktestEngine, symbol: str, side: str, reference_price: float, atr_value: float) -> dict[str, Any]:
    adjusted_entry_price, spread_cost, slippage_cost, effective_spread_bps, effective_slippage_bps = cost_model._apply_execution_costs(
        symbol=symbol,
        reference_price=reference_price,
        atr_value=atr_value,
        side=side,
        lot_size=cost_model.config.base_lot,
        is_entry=True,
    )
    stop_distance = max(atr_value * cost_model.config.stop_atr_multiplier, 1e-6)
    take_profit_distance = max(atr_value * cost_model.config.take_profit_atr_multiplier, 1e-6)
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
        "lot_size": cost_model.config.base_lot,
        "entry_spread_cost": spread_cost,
        "entry_slippage_cost": slippage_cost,
        "entry_effective_spread_bps": effective_spread_bps,
        "entry_effective_slippage_bps": effective_slippage_bps,
        "atr_value": atr_value,
    }


def _close_replay_position(cost_model: BacktestEngine, symbol: str, open_position: dict[str, Any], base_exit_price: float, atr_value: float, exit_reason: str) -> dict[str, float | str]:
    exit_price, exit_spread_cost, exit_slippage_cost, _, _ = cost_model._apply_execution_costs(
        symbol=symbol,
        reference_price=base_exit_price,
        atr_value=atr_value,
        side=str(open_position["side"]),
        lot_size=float(open_position["lot_size"]),
        is_entry=False,
    )
    if str(open_position["side"]) == "buy":
        gross_pnl = (exit_price - float(open_position["entry_price"])) * 100000.0 * float(open_position["lot_size"])
    else:
        gross_pnl = (float(open_position["entry_price"]) - exit_price) * 100000.0 * float(open_position["lot_size"])
    commission = cost_model._resolve_commission_per_lot(symbol) * float(open_position["lot_size"])
    pnl = gross_pnl - commission - float(open_position["entry_spread_cost"]) - float(open_position["entry_slippage_cost"]) - exit_spread_cost - exit_slippage_cost
    return {
        "gross_pnl": gross_pnl,
        "pnl": pnl,
        "reason": exit_reason,
    }


def _resolve_replay_exit(open_position: dict[str, Any], current_row: pd.Series) -> dict[str, float | str] | None:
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


def _build_calibration_score(metrics: dict[str, Any]) -> float:
    trade_count = int(metrics.get("trade_count", 0) or 0)
    if trade_count == 0:
        return -999.0
    total_pnl = float(metrics.get("total_pnl", 0.0) or 0.0)
    profit_factor = float(metrics.get("profit_factor", 0.0) or 0.0)
    win_rate_pct = float(metrics.get("win_rate_pct", 0.0) or 0.0)
    max_drawdown_pct = float(metrics.get("max_drawdown_pct", 0.0) or 0.0)
    return round(total_pnl + (profit_factor * 20.0) + (win_rate_pct * 0.5) - (max_drawdown_pct * 5.0), 4)


def _serialize_profile(profile: SymbolConfluenceProfile) -> dict[str, Any]:
    return {
        "symbol": profile.symbol,
        "source": profile.source,
        "threshold_trending": profile.threshold_trending,
        "threshold_ranging": profile.threshold_ranging,
        "threshold_volatile": profile.threshold_volatile,
        "weights_trending": profile.weights_trending,
        "weights_ranging": profile.weights_ranging,
        "weights_volatile": profile.weights_volatile,
        "calibration_score": profile.calibration_score,
        "metrics": profile.metrics,
        "updated_at": None if profile.updated_at is None else profile.updated_at.isoformat(),
    }


def _build_candidate_profiles(symbol: str) -> tuple[CalibrationCandidate, ...]:
    symbol_settings = get_symbol_settings(symbol)
    return _build_base_candidate_profiles() + _build_asset_candidate_profiles(symbol_settings.asset_type)


def _build_base_candidate_profiles() -> tuple[CalibrationCandidate, ...]:
    return (
        CalibrationCandidate(
            name="balanced_default",
            threshold_trending=0.60,
            threshold_ranging=0.70,
            threshold_volatile=0.80,
            weights_trending={"ema_structure": 0.30, "slope_structure": 0.20, "momentum_context": 0.20, "volume_confirmation": 0.15, "rsi_context": 0.15},
            weights_ranging={"ema_structure": 0.20, "slope_structure": 0.15, "momentum_context": 0.15, "volume_confirmation": 0.15, "rsi_context": 0.35},
            weights_volatile={"ema_structure": 0.20, "slope_structure": 0.15, "momentum_context": 0.25, "volume_confirmation": 0.25, "rsi_context": 0.15},
        ),
        CalibrationCandidate(
            name="trend_following",
            threshold_trending=0.56,
            threshold_ranging=0.74,
            threshold_volatile=0.86,
            weights_trending={"ema_structure": 0.34, "slope_structure": 0.22, "momentum_context": 0.24, "volume_confirmation": 0.12, "rsi_context": 0.08},
            weights_ranging={"ema_structure": 0.18, "slope_structure": 0.14, "momentum_context": 0.16, "volume_confirmation": 0.14, "rsi_context": 0.38},
            weights_volatile={"ema_structure": 0.16, "slope_structure": 0.14, "momentum_context": 0.28, "volume_confirmation": 0.28, "rsi_context": 0.14},
        ),
        CalibrationCandidate(
            name="range_guarded",
            threshold_trending=0.62,
            threshold_ranging=0.66,
            threshold_volatile=0.84,
            weights_trending={"ema_structure": 0.28, "slope_structure": 0.18, "momentum_context": 0.18, "volume_confirmation": 0.16, "rsi_context": 0.20},
            weights_ranging={"ema_structure": 0.14, "slope_structure": 0.12, "momentum_context": 0.14, "volume_confirmation": 0.12, "rsi_context": 0.48},
            weights_volatile={"ema_structure": 0.18, "slope_structure": 0.15, "momentum_context": 0.22, "volume_confirmation": 0.25, "rsi_context": 0.20},
        ),
        CalibrationCandidate(
            name="volatile_defensive",
            threshold_trending=0.61,
            threshold_ranging=0.73,
            threshold_volatile=0.90,
            weights_trending={"ema_structure": 0.29, "slope_structure": 0.20, "momentum_context": 0.20, "volume_confirmation": 0.17, "rsi_context": 0.14},
            weights_ranging={"ema_structure": 0.20, "slope_structure": 0.15, "momentum_context": 0.15, "volume_confirmation": 0.12, "rsi_context": 0.38},
            weights_volatile={"ema_structure": 0.14, "slope_structure": 0.14, "momentum_context": 0.22, "volume_confirmation": 0.32, "rsi_context": 0.18},
        ),
        CalibrationCandidate(
            name="trend_accelerated",
            threshold_trending=0.53,
            threshold_ranging=0.77,
            threshold_volatile=0.88,
            weights_trending={"ema_structure": 0.32, "slope_structure": 0.24, "momentum_context": 0.26, "volume_confirmation": 0.10, "rsi_context": 0.08},
            weights_ranging={"ema_structure": 0.18, "slope_structure": 0.12, "momentum_context": 0.18, "volume_confirmation": 0.12, "rsi_context": 0.40},
            weights_volatile={"ema_structure": 0.16, "slope_structure": 0.14, "momentum_context": 0.30, "volume_confirmation": 0.26, "rsi_context": 0.14},
        ),
        CalibrationCandidate(
            name="mean_reversion_light",
            threshold_trending=0.64,
            threshold_ranging=0.63,
            threshold_volatile=0.85,
            weights_trending={"ema_structure": 0.24, "slope_structure": 0.18, "momentum_context": 0.16, "volume_confirmation": 0.16, "rsi_context": 0.26},
            weights_ranging={"ema_structure": 0.12, "slope_structure": 0.10, "momentum_context": 0.12, "volume_confirmation": 0.12, "rsi_context": 0.54},
            weights_volatile={"ema_structure": 0.16, "slope_structure": 0.14, "momentum_context": 0.18, "volume_confirmation": 0.26, "rsi_context": 0.26},
        ),
    )


def _build_asset_candidate_profiles(asset_type: AssetType) -> tuple[CalibrationCandidate, ...]:
    if asset_type == AssetType.FOREX:
        return (
            CalibrationCandidate(
                name="forex_session_breakout",
                threshold_trending=0.55,
                threshold_ranging=0.75,
                threshold_volatile=0.87,
                weights_trending={"ema_structure": 0.33, "slope_structure": 0.23, "momentum_context": 0.22, "volume_confirmation": 0.14, "rsi_context": 0.08},
                weights_ranging={"ema_structure": 0.18, "slope_structure": 0.14, "momentum_context": 0.18, "volume_confirmation": 0.14, "rsi_context": 0.36},
                weights_volatile={"ema_structure": 0.18, "slope_structure": 0.14, "momentum_context": 0.24, "volume_confirmation": 0.28, "rsi_context": 0.16},
            ),
            CalibrationCandidate(
                name="forex_range_scalp",
                threshold_trending=0.63,
                threshold_ranging=0.61,
                threshold_volatile=0.86,
                weights_trending={"ema_structure": 0.24, "slope_structure": 0.18, "momentum_context": 0.18, "volume_confirmation": 0.14, "rsi_context": 0.26},
                weights_ranging={"ema_structure": 0.12, "slope_structure": 0.10, "momentum_context": 0.12, "volume_confirmation": 0.14, "rsi_context": 0.52},
                weights_volatile={"ema_structure": 0.16, "slope_structure": 0.14, "momentum_context": 0.20, "volume_confirmation": 0.24, "rsi_context": 0.26},
            ),
        )
    if asset_type == AssetType.CRYPTO:
        return (
            CalibrationCandidate(
                name="crypto_momentum",
                threshold_trending=0.54,
                threshold_ranging=0.79,
                threshold_volatile=0.78,
                weights_trending={"ema_structure": 0.28, "slope_structure": 0.20, "momentum_context": 0.26, "volume_confirmation": 0.18, "rsi_context": 0.08},
                weights_ranging={"ema_structure": 0.16, "slope_structure": 0.12, "momentum_context": 0.20, "volume_confirmation": 0.18, "rsi_context": 0.34},
                weights_volatile={"ema_structure": 0.14, "slope_structure": 0.12, "momentum_context": 0.30, "volume_confirmation": 0.30, "rsi_context": 0.14},
            ),
            CalibrationCandidate(
                name="crypto_breakout_guarded",
                threshold_trending=0.58,
                threshold_ranging=0.76,
                threshold_volatile=0.83,
                weights_trending={"ema_structure": 0.30, "slope_structure": 0.20, "momentum_context": 0.24, "volume_confirmation": 0.16, "rsi_context": 0.10},
                weights_ranging={"ema_structure": 0.16, "slope_structure": 0.12, "momentum_context": 0.18, "volume_confirmation": 0.18, "rsi_context": 0.36},
                weights_volatile={"ema_structure": 0.12, "slope_structure": 0.12, "momentum_context": 0.28, "volume_confirmation": 0.32, "rsi_context": 0.16},
            ),
        )
    return ()