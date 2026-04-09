"""Este módulo faz o ciclo de vida do agente e não implementa armazenamento definitivo nem integrações de notificação específicas.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.analysis, ghost.core.execution, ghost.core.market, ghost.core.risk, ghost.core.signals, ghost.core.sizing, ghost.core.trailing.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from ghost.config.settings import (
    ALL_SYMBOLS,
    AUTO_PAUSE_CONSECUTIVE_FAILURES,
    AUTO_PAUSE_DAILY_LOSS_THRESHOLD_PCT,
    CYCLE_INTERVAL_HIGH_LIQUIDITY_SECONDS,
    CYCLE_INTERVAL_LOW_LIQUIDITY_SECONDS,
    FAST_TIMEFRAME,
    FOREX_OPENING_SOON_MINUTES,
    FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD,
    FOREX_SCALPER_M1_FIB_MIN_SCORE,
    JSON_LOGGER_NAME,
    MACRO_CANDLES,
    MARKET_CLOSED_INTERVAL_SECONDS,
    MID_CANDLES,
    MID_TIMEFRAME,
    PIVOT_TIMEFRAME,
    RANKING_BUDGET_MAX_CRYPTO_EXECUTIONS,
    RANKING_BUDGET_MAX_EXECUTIONS_PER_SYMBOL,
    RANKING_BUDGET_MAX_FOREX_EXECUTIONS,
    RANKING_BUDGET_MAX_TOTAL_EXECUTIONS,
    RANKING_BUDGET_MAX_UNKNOWN_EXECUTIONS,
    RANKER_MIN_CANDIDATES_FOR_ML,
    RUNTIME_EVENTS_SCHEMA_VERSION,
    SIGNAL_PRE_DELAY_SECONDS,
    SLOW_TIMEFRAME,
    STATE_INCONSISTENCY_PAUSE_THRESHOLD,
    TREND_FAST_CANDLES,
    TREND_SLOW_CANDLES,
    get_symbol_settings,
)
from ghost.core.analysis import build_technical_analysis
from ghost.core.execution import OrderExecutionService
from ghost.core.market import MarketDataService
from ghost.core.models import AssetType, CanonicalDecision, CanonicalOrder, CanonicalTrade, CycleMetric, DataSource, DecisionFeatureSnapshot, ExitReason, MarketStatus, OrderRequest, OrderResult, OrderStatus, PauseReason, RiskFilterType, RuntimeEvent, Signal, SignalDecision, SymbolConfluenceProfile, TechnicalAnalysis, TradeMetric
from ghost.core.risk import RiskManager
from ghost.core.signals import AdaptiveEngineProtocol, NoOpAdaptiveEngine, NoOpPsychologyEngine, PsychologyEngineProtocol, consolidate_signal
from ghost.core.specialized_strategy import NoOpSpecializedStrategy, SpecializedStrategyProtocol
from ghost.core.strategy_profiles import SCALPER_M1_SYMBOLS as _SCALPER_M1_SYMBOLS
from ghost.core.sizing import AdaptiveSizingProtocol, NoOpAdaptiveSizing, calculate_lot_size
from ghost.core.trailing import TrailingManager
from ghost.core.state_machine import RobotState, RobotStateMachine
from ghost.core.short_term_memory import ShortTermMemory, make_setup_key
from ghost.core.production_controls import (
    AutoPauseResumePolicy,
    CorrelationExposureGuard,
    FallbackTracker,
    PerformanceDeteriorationWatcher,
    SessionBudgetManager,
)
from ghost.persistence.dataset import build_feature_snapshot
from ghost.ai.trade_monitor import TradeMonitorAI
from ghost.ai.advisory import ExternalAIAdvisor
from ghost.ml.runtime_scorer import ShadowScorer
from ghost.ml.challenger_adjuster import ChallengerAdjuster
from ghost.ml.rollback_guard import RollbackGuard, RollbackTrigger
from ghost.ml.ranker import MLRanker, RankerDecision

# Confluence profile pré-configurado para Scalper M1 — thresholds relaxados para mais entradas.
_SCALPER_M1_CONFLUENCE_PROFILE: dict[str, Any] = {
    "source": "scalper_m1",
    "thresholds": {
        "trending": FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD,
        "ranging": FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD,
        "volatile": FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD + 0.08,  # volátil um pouco mais exigente
    },
    "fib_min_score": FOREX_SCALPER_M1_FIB_MIN_SCORE,
}


class StateStoreProtocol(Protocol):
    """Contrato mínimo de estado usado pelo engine antes da implementação concreta."""

    def get_session_start_balance(self) -> float | None: ...
    def set_session_start_balance(self, balance: float) -> None: ...
    def get_accumulated_profit(self, symbol: str) -> float: ...
    def set_status_snapshot(self, payload: dict[str, Any]) -> None: ...
    def register_open_order(self, order_request: OrderRequest, order_result: OrderResult, opened_at: datetime | None = None) -> None: ...
    def close_trade_context(self, ticket: int, exit_price: float, exit_reason: str, closed_at: datetime | None, pnl: float) -> TradeMetric | None: ...
    def get_open_trade_tickets(self) -> list[int]: ...
    def update_open_trade_profit(self, ticket: int, profit: float) -> None: ...
    def register_mt5_position(self, position: Any) -> None: ...


class MetricsRepositoryProtocol(Protocol):
    """Contrato mínimo de métricas usado pelo engine antes da implementação concreta."""

    def record_cycle_metric(self, cycle_metric: CycleMetric) -> None: ...
    def record_trade_metric(self, trade_metric: TradeMetric) -> None: ...
    def record_runtime_event(self, runtime_event: RuntimeEvent) -> None: ...
    def get_symbol_confluence_profile(self, symbol: str) -> SymbolConfluenceProfile | None: ...
    def record_canonical_decision(self, decision: CanonicalDecision) -> None: ...
    def record_canonical_order(self, order: CanonicalOrder) -> None: ...
    def record_canonical_trade(self, trade: CanonicalTrade) -> None: ...
    def get_canonical_order_by_ticket(self, ticket: int) -> CanonicalOrder | None: ...
    def record_decision_feature_snapshot(self, snapshot: DecisionFeatureSnapshot) -> None: ...
    def record_shadow_prediction(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_family: str,
        model_probability: float,
        latency_ms: float,
        opportunity_score: float,
        signal: str,
    ) -> None: ...
    def get_decision_feature_snapshot(self, decision_id: str) -> DecisionFeatureSnapshot | None: ...
    def record_challenger_log(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_probability: float,
        original_score: float,
        adjusted_score: float,
        k_value: float,
        adjustment_active: bool,
        decision_source: str,
    ) -> None: ...
    def record_rollback_event(
        self,
        trigger: str,
        detail: str,
        should_rollback: bool,
        checked_at: datetime,
    ) -> None: ...
    def record_ranker_log(
        self,
        cycle_id: str,
        symbol: str,
        original_rank: int,
        ml_rank: int,
        opportunity_score: float,
        ml_score: float,
        model_probability: float,
        model_version: str,
        blend_active: bool,
        logged_at: datetime,
    ) -> None: ...


class NotifierProtocol(Protocol):
    """Contrato mínimo de notificação usado pelo engine antes da implementação concreta."""

    def notify(self, event_type: str, payload: dict[str, Any]) -> None: ...


@dataclass
class InMemoryStateStore:
    """Estado simples em memória para execução desacoplada durante bootstrap."""

    session_start_balance: float | None = None
    accumulated_profit_by_symbol: dict[str, float] = field(default_factory=dict)
    last_status_snapshot: dict[str, Any] = field(default_factory=dict)
    open_orders: dict[int, dict[str, Any]] = field(default_factory=dict)

    def get_session_start_balance(self) -> float | None:
        return self.session_start_balance

    def set_session_start_balance(self, balance: float) -> None:
        self.session_start_balance = balance

    def get_accumulated_profit(self, symbol: str) -> float:
        return float(self.accumulated_profit_by_symbol.get(symbol, 0.0))

    def set_status_snapshot(self, payload: dict[str, Any]) -> None:
        self.last_status_snapshot = payload

    def register_open_order(self, order_request: OrderRequest, order_result: OrderResult, opened_at: datetime | None = None) -> None:
        if order_result.order_id is None:
            return
        self.open_orders[order_result.order_id] = {
            "symbol": order_request.symbol,
            "direction": order_request.side.value,
            "lot_size": order_result.lot_size,
            "entry_price": order_result.price,
            "cycle_id": order_request.cycle_id,
            "opened_at": (opened_at or datetime.now(tz=UTC)).isoformat(),
        }

    def close_trade_context(self, ticket: int, exit_price: float, exit_reason: str, closed_at: datetime | None, pnl: float) -> TradeMetric | None:
        trade_context = self.open_orders.pop(ticket, None)
        if trade_context is None:
            return None
        closed_timestamp = closed_at or datetime.now(tz=UTC)
        opened_timestamp = datetime.fromisoformat(str(trade_context["opened_at"]))
        duration_minutes = max((closed_timestamp - opened_timestamp).total_seconds() / 60.0, 0.0)
        entry_price = float(trade_context["entry_price"])
        lot_size = float(trade_context["lot_size"])
        pnl_pct = (pnl / max(abs(entry_price * max(lot_size, 0.0001)), 1e-8)) * 100.0
        symbol = str(trade_context["symbol"])
        self.accumulated_profit_by_symbol[symbol] = float(self.accumulated_profit_by_symbol.get(symbol, 0.0)) + pnl
        return TradeMetric(
            symbol=symbol,
            direction=str(trade_context["direction"]),
            lot_size=lot_size,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            pnl_pct=pnl_pct,
            duration_minutes=duration_minutes,
            exit_reason=exit_reason,
            cycle_id=str(trade_context["cycle_id"]),
            timestamp=closed_timestamp,
        )


@dataclass
class InMemoryMetricsRepository:
    """Repositório temporário em memória para ciclos enquanto persistence não é plugada."""

    cycles: list[CycleMetric] = field(default_factory=list)
    trades: list[TradeMetric] = field(default_factory=list)
    runtime_events: list[RuntimeEvent] = field(default_factory=list)
    confluence_profiles: dict[str, SymbolConfluenceProfile] = field(default_factory=dict)
    canonical_decisions: list[CanonicalDecision] = field(default_factory=list)
    canonical_orders: list[CanonicalOrder] = field(default_factory=list)
    canonical_trades: list[CanonicalTrade] = field(default_factory=list)
    feature_snapshots: list[DecisionFeatureSnapshot] = field(default_factory=list)

    def record_cycle_metric(self, cycle_metric: CycleMetric) -> None:
        self.cycles.append(cycle_metric)

    def record_trade_metric(self, trade_metric: TradeMetric) -> None:
        self.trades.append(trade_metric)

    def record_runtime_event(self, runtime_event: RuntimeEvent) -> None:
        self.runtime_events.append(runtime_event)

    def get_symbol_confluence_profile(self, symbol: str) -> SymbolConfluenceProfile | None:
        return self.confluence_profiles.get(symbol)

    def record_canonical_decision(self, decision: CanonicalDecision) -> None:
        self.canonical_decisions.append(decision)

    def record_canonical_order(self, order: CanonicalOrder) -> None:
        self.canonical_orders.append(order)

    def record_canonical_trade(self, trade: CanonicalTrade) -> None:
        self.canonical_trades.append(trade)

    def get_canonical_order_by_ticket(self, ticket: int) -> CanonicalOrder | None:
        return next((o for o in self.canonical_orders if o.ticket == ticket), None)

    def record_decision_feature_snapshot(self, snapshot: DecisionFeatureSnapshot) -> None:
        self.feature_snapshots.append(snapshot)

    def record_shadow_prediction(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_family: str,
        model_probability: float,
        latency_ms: float,
        opportunity_score: float,
        signal: str,
    ) -> None:
        pass  # in-memory: shadow predictions descartadas (sem persistência neste modo)

    def get_decision_feature_snapshot(self, decision_id: str) -> DecisionFeatureSnapshot | None:
        return next((s for s in self.feature_snapshots if s.decision_id == decision_id), None)

    def record_challenger_log(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_probability: float,
        original_score: float,
        adjusted_score: float,
        k_value: float,
        adjustment_active: bool,
        decision_source: str,
    ) -> None:
        pass  # in-memory: challenger log descartado (sem persistência neste modo)

    def record_rollback_event(
        self,
        trigger: str,
        detail: str,
        should_rollback: bool,
        checked_at: datetime,
    ) -> None:
        pass  # in-memory: rollback log descartado (sem persistência neste modo)

    def record_ranker_log(
        self,
        cycle_id: str,
        symbol: str,
        original_rank: int,
        ml_rank: int,
        opportunity_score: float,
        ml_score: float,
        model_probability: float,
        model_version: str,
        blend_active: bool,
        logged_at: datetime,
    ) -> None:
        pass  # in-memory: ranker log descartado (sem persistência neste modo)


@dataclass
class NullNotifier:
    """Notificador nulo para manter o engine operacional sem integrações externas."""

    def notify(self, event_type: str, payload: dict[str, Any]) -> None:
        return None


@dataclass(frozen=True)
class SymbolCycleOutcome:
    """Resume o resultado operacional de um símbolo dentro do ciclo corrente."""

    symbol: str
    analyzed: bool
    order_attempted: int
    order_executed: int
    risk_filters: tuple[str, ...] = ()
    market_status: str = MarketStatus.DISCONNECTED.value
    signal: str = Signal.NEUTRAL.value
    decision_reason: str = ""
    strategy_name: str = "PADRAO_DIRECIONAL"
    opportunity_score: float = 0.0
    ranking_position: int | None = None


@dataclass(frozen=True)
class PreparedSymbolCandidate:
    """Representa um símbolo analisado e elegível para ranking no ciclo atual."""

    symbol: str
    market_status: MarketStatus
    technical_analysis: Any
    signal_decision: SignalDecision
    strategy_name: str
    opportunity_score: float


@dataclass(frozen=True)
class RankedCandidateDecision:
    """Representa a decisão de orçamento aplicada a um candidato ranqueado."""

    candidate: PreparedSymbolCandidate
    ranking_position: int
    budget_allowed: bool
    budget_reason: str = "within_budget"


@dataclass
class TradingEngine:
    """Orquestra o loop operacional do agente GHOST."""

    market_data_service: MarketDataService
    execution_service: OrderExecutionService
    risk_manager: RiskManager
    trailing_manager: TrailingManager
    adaptive_engine: AdaptiveEngineProtocol = field(default_factory=NoOpAdaptiveEngine)
    psychology_engine: PsychologyEngineProtocol = field(default_factory=NoOpPsychologyEngine)
    adaptive_sizing: AdaptiveSizingProtocol = field(default_factory=NoOpAdaptiveSizing)
    specialized_strategy: SpecializedStrategyProtocol = field(default_factory=NoOpSpecializedStrategy)
    state_store: StateStoreProtocol = field(default_factory=InMemoryStateStore)
    metrics_repository: MetricsRepositoryProtocol = field(default_factory=InMemoryMetricsRepository)
    notifier: NotifierProtocol = field(default_factory=NullNotifier)
    trade_monitor: TradeMonitorAI = field(default_factory=TradeMonitorAI)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))
    symbols: tuple[str, ...] = ALL_SYMBOLS
    running: bool = False
    cycle_counter: int = 0
    state_machine: RobotStateMachine = field(default_factory=lambda: RobotStateMachine(pause_threshold=STATE_INCONSISTENCY_PAUSE_THRESHOLD))
    short_term_memory: ShortTermMemory = field(default_factory=ShortTermMemory)
    # Fase 6 — controles de autonomia de produção controlada
    session_budget: SessionBudgetManager = field(default_factory=SessionBudgetManager)
    correlation_guard: CorrelationExposureGuard = field(default_factory=CorrelationExposureGuard)
    performance_watcher: PerformanceDeteriorationWatcher = field(default_factory=PerformanceDeteriorationWatcher)
    pause_policy: AutoPauseResumePolicy = field(default_factory=AutoPauseResumePolicy)
    fallback_tracker: FallbackTracker = field(default_factory=FallbackTracker)
    # Fase 1 — Shadow Mode: predição observacional sem efeito nas decisões
    shadow_scorer: ShadowScorer | None = field(default=None)
    # Fase 3 — Challenger: ajuste de score com coleira (k=0.2), ativo só com CHALLENGER/CHAMPION
    challenger_adjuster: ChallengerAdjuster | None = field(default=None)
    # Fase 4 — Champion: rollback automático com 4 triggers
    rollback_guard: RollbackGuard | None = field(default=None)
    # Fase 5 — Ranker: reordena candidatos por ml_score antes do budget
    ranker: MLRanker | None = field(default=None)
    # Visual Shadow Gate: árbitro textual pré-execução (opcional, VISUAL_SHADOW_GATE_ENABLED controla)
    advisor: ExternalAIAdvisor | None = field(default=None)
    # Cache do estado de rollback — True = modelo desativado preventivamente
    _rollback_active: bool = field(default=False, init=False, repr=False)
    # Ciclo em que o rollback foi verificado pela última vez
    _rollback_last_checked_cycle: int = field(default=-1, init=False, repr=False)
    _consecutive_failures: int = field(default=0, init=False, repr=False)
    # Pre-sinal: rastreia (signal_value, first_seen_at) por símbolo para atraso de 3 min
    _pending_signals: dict[str, tuple[str, datetime]] = field(default_factory=dict, init=False, repr=False)
    # Contador de tentativas de busca de deal para tickets órfãos (fechados externamente)
    _orphan_retry_count: dict[int, int] = field(default_factory=dict, init=False, repr=False)
    # A3 — hot-reload de config_override.json
    _config_override_path: Path | None = field(default=None, repr=False)
    _config_last_mtime: float = field(default=0.0, init=False, repr=False)

    def _transition_state(self, to: RobotState, cycle_id: str, reason: str, symbol: str | None = None) -> bool:
        """Realiza transição de estado com registro de evento crítico em transição inválida."""
        valid, record = self.state_machine.transition(to, cycle_id, reason, symbol)
        if not valid:
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="state_transition_invalid",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=datetime.now(tz=UTC),
                    cycle_id=cycle_id,
                    symbol=symbol,
                    payload={
                        "from_state": record.from_state.value,
                        "attempted_to": to.value,
                        "forced_to": record.to_state.value,
                        "inconsistency_count": self.state_machine.inconsistency_count,
                        "eligibility_paused": self.state_machine.eligibility_paused,
                    },
                )
            )
        return valid

    def _check_config_reload(self) -> None:
        """Recarrega config_override.json se o arquivo foi modificado desde a última verificação."""
        if self._config_override_path is None:
            return
        try:
            mtime = os.path.getmtime(self._config_override_path)
        except OSError:
            return
        if self._config_last_mtime == 0.0:
            # Primeira verificação: captura mtime inicial sem recarregar (já carregado no startup)
            self._config_last_mtime = mtime
            return
        if mtime != self._config_last_mtime:
            from ghost.config.settings import load_config_override
            load_config_override(self._config_override_path)
            self._config_last_mtime = mtime
            self.logger.info(
                "config_override recarregado",
                extra={"context": {"path": str(self._config_override_path), "mtime": mtime}},
            )

    def run_forever(self) -> None:
        """Executa o agente em loop contínuo até interrupção explícita.

        Parâmetros:
            Nenhum.

        Retorno:
            Nenhum.
        """

        self.running = True
        self.notifier.notify("session_started", {
            "symbols": list(self.symbols),
            "mode": "demo",
        })
        self._sync_mt5_history_to_trade_metrics()
        while self.running:
            try:
                cycle_metric = self.run_cycle()
                sleep_seconds = self._resolve_sleep_seconds(cycle_metric.active_filters)
                time.sleep(sleep_seconds)
            except KeyboardInterrupt:
                self.stop()
            except Exception:
                self.logger.critical("falha crítica no loop do engine", extra={"context": {"cycle_counter": self.cycle_counter}}, exc_info=True)
                time.sleep(CYCLE_INTERVAL_LOW_LIQUIDITY_SECONDS)

    def run_cycle(self, now: datetime | None = None) -> CycleMetric:
        """Executa um ciclo completo de análise, trailing e tentativa de ordens.

        Parâmetros:
            now: Horário corrente em UTC; útil para injeção em testes. Se omitido, usa datetime.now(UTC).

        Retorno:
            A métrica consolidada do ciclo executado.
        """

        now = now or datetime.now(tz=UTC)
        cycle_id = f"{now.strftime('%Y%m%dT%H%M%S')}-{uuid4().hex[:8]}"
        self.cycle_counter += 1

        # A3 — hot-reload config_override.json se modificado
        self._check_config_reload()

        # Fase 4 — Champion: verifica triggers de rollback a cada 10 ciclos
        self._run_rollback_check(cycle_id)

        # Sincroniza limites de orçamento com configuração atual (suporta edição via dashboard sem reiniciar)
        self.session_budget.refresh_limits()

        # Fase 6: auto-resume por tempo e verificação de pausa operacional
        self.pause_policy.check_and_maybe_auto_resume(now)
        if self.pause_policy.is_paused:
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="operational_paused",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=now,
                    cycle_id=cycle_id,
                    payload=self.pause_policy.as_snapshot(),
                )
            )
            cycle_metric = self._build_cycle_metric(cycle_id, 0, 0, 0, {RiskFilterType.OPERATIONAL_PAUSED.value: 1}, {})
            self.metrics_repository.record_cycle_metric(cycle_metric)
            return cycle_metric

        self.state_machine.begin_processing(cycle_id)
        if not self.market_data_service.is_connected() and not self.market_data_service.connect(symbols=self.symbols):
            self.fallback_tracker.record_mt5_error("connection_failure", now)
            self._consecutive_failures += 1
            self.pause_policy.evaluate_consecutive_failures(self._consecutive_failures, now)
            cycle_metric = self._build_cycle_metric(cycle_id, 0, 0, 0, {"connection_unavailable": len(self.symbols)}, {"market": 1})
            self.metrics_repository.record_cycle_metric(cycle_metric)
            return cycle_metric

        self.fallback_tracker.record_mt5_ok()
        self._consecutive_failures = 0

        account_snapshot = self.market_data_service.fetch_account_snapshot()
        if account_snapshot is None:
            self.fallback_tracker.record_mt5_error("account_snapshot_unavailable", now)
            cycle_metric = self._build_cycle_metric(cycle_id, 0, 0, 0, {}, {"market": 1})
            self.metrics_repository.record_cycle_metric(cycle_metric)
            return cycle_metric

        if self.state_store.get_session_start_balance() is None:
            self.state_store.set_session_start_balance(account_snapshot.balance)

        # Fase 6: avaliação de perda diária para auto-pause
        session_start_balance = self.state_store.get_session_start_balance()
        if session_start_balance and session_start_balance > 0:
            daily_loss_pct = ((account_snapshot.balance - session_start_balance) / session_start_balance) * 100.0
            if self.pause_policy.evaluate_daily_loss(daily_loss_pct, now):
                self.metrics_repository.record_runtime_event(
                    RuntimeEvent(
                        event_type="operational_paused",
                        event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                        timestamp=now,
                        cycle_id=cycle_id,
                        payload={**self.pause_policy.as_snapshot(), "trigger": "daily_loss"},
                    )
                )
                cycle_metric = self._build_cycle_metric(cycle_id, 0, 0, 0, {RiskFilterType.OPERATIONAL_PAUSED.value: 1}, {})
                self.metrics_repository.record_cycle_metric(cycle_metric)
                return cycle_metric

        open_positions = self.market_data_service.fetch_positions()
        self._manage_open_positions(cycle_id, open_positions, account_snapshot)

        analyzed_symbols = 0
        attempted_orders = 0
        executed_orders = 0
        active_filters: dict[str, int] = {}
        module_errors: dict[str, int] = {}
        symbol_outcomes: list[SymbolCycleOutcome] = []
        ranked_candidates: list[PreparedSymbolCandidate] = []

        for symbol in self.symbols:
            try:
                candidate, symbol_outcome = self._analyze_symbol(symbol, cycle_id)
                if symbol_outcome is not None:
                    symbol_outcomes.append(symbol_outcome)
                    analyzed_symbols += 1 if symbol_outcome.analyzed else 0
                    for risk_filter in symbol_outcome.risk_filters:
                        active_filters[risk_filter] = active_filters.get(risk_filter, 0) + 1
                if candidate is not None:
                    ranked_candidates.append(candidate)
                    analyzed_symbols += 1
            except Exception:
                module_errors["engine"] = module_errors.get("engine", 0) + 1
                symbol_outcomes.append(
                    SymbolCycleOutcome(
                        symbol=symbol,
                        analyzed=False,
                        order_attempted=0,
                        order_executed=0,
                        risk_filters=("engine_error",),
                        market_status=MarketStatus.DISCONNECTED.value,
                        decision_reason="erro interno ao processar símbolo",
                        strategy_name="PADRAO_DIRECIONAL",
                    )
                )
                self.logger.error("erro ao processar símbolo", extra={"context": {"symbol": symbol, "cycle_id": cycle_id}}, exc_info=True)

        if (
            self.ranker is not None
            and not self._rollback_active
            and len(ranked_candidates) >= RANKER_MIN_CANDIDATES_FOR_ML
        ):
            ranked_candidates, ranker_decisions = self.ranker.rank(ranked_candidates)
            self._try_record_ranker_log(cycle_id, ranker_decisions)
        else:
            ranked_candidates.sort(key=lambda item: item.opportunity_score, reverse=True)
        ranked_candidate_decisions, execution_budget = self._apply_execution_budget(ranked_candidates)
        if ranked_candidate_decisions:
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="cycle_ranking",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=datetime.now(tz=UTC),
                    cycle_id=cycle_id,
                    payload={
                        "budget": execution_budget,
                        "ranking": [self._serialize_ranking_decision(ranking_decision) for ranking_decision in ranked_candidate_decisions[:10]],
                    },
                )
            )
        for ranking_decision in ranked_candidate_decisions:
            self.state_machine.begin_processing(cycle_id, symbol=ranking_decision.candidate.symbol)
            if not ranking_decision.budget_allowed:
                self._transition_state(RobotState.ELEGIVEL, cycle_id, "candidato_no_ranking", ranking_decision.candidate.symbol)
                self._transition_state(RobotState.BLOQUEADO_POR_BUDGET, cycle_id, ranking_decision.budget_reason, ranking_decision.candidate.symbol)
                self._record_decision_event(
                    cycle_id=cycle_id,
                    symbol=ranking_decision.candidate.symbol,
                    signal_decision=ranking_decision.candidate.signal_decision,
                    market_status=ranking_decision.candidate.market_status,
                    strategy_name=ranking_decision.candidate.strategy_name,
                    ranking_position=ranking_decision.ranking_position,
                    opportunity_score=ranking_decision.candidate.opportunity_score,
                    technical_analysis=ranking_decision.candidate.technical_analysis,
                )
                self.metrics_repository.record_runtime_event(
                    RuntimeEvent(
                        event_type="ranking_budget_blocked",
                        event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                        timestamp=datetime.now(tz=UTC),
                        cycle_id=cycle_id,
                        symbol=ranking_decision.candidate.symbol,
                        payload={
                            "ranking_position": ranking_decision.ranking_position,
                            "reason": ranking_decision.budget_reason,
                            "opportunity_score": ranking_decision.candidate.opportunity_score,
                            "asset_type": ranking_decision.candidate.technical_analysis.asset_type.value,
                        },
                    )
                )
                symbol_outcome = SymbolCycleOutcome(
                    symbol=ranking_decision.candidate.symbol,
                    analyzed=True,
                    order_attempted=0,
                    order_executed=0,
                    risk_filters=("ranking_budget",),
                    market_status=ranking_decision.candidate.market_status.value,
                    signal=ranking_decision.candidate.signal_decision.signal.value,
                    decision_reason=ranking_decision.budget_reason,
                    strategy_name=ranking_decision.candidate.strategy_name,
                    opportunity_score=ranking_decision.candidate.opportunity_score,
                    ranking_position=ranking_decision.ranking_position,
                )
            elif self.state_machine.eligibility_paused:
                self.metrics_repository.record_runtime_event(
                    RuntimeEvent(
                        event_type="eligibility_paused",
                        event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                        timestamp=datetime.now(tz=UTC),
                        cycle_id=cycle_id,
                        symbol=ranking_decision.candidate.symbol,
                        payload={
                            "inconsistency_count": self.state_machine.inconsistency_count,
                            "state_snapshot": self.state_machine.as_snapshot(),
                        },
                    )
                )
                symbol_outcome = SymbolCycleOutcome(
                    symbol=ranking_decision.candidate.symbol,
                    analyzed=True,
                    order_attempted=0,
                    order_executed=0,
                    risk_filters=(RiskFilterType.ELIGIBILITY_PAUSED.value,),
                    market_status=ranking_decision.candidate.market_status.value,
                    signal=ranking_decision.candidate.signal_decision.signal.value,
                    decision_reason="elegibilidade pausada por inconsistências de estado",
                    strategy_name=ranking_decision.candidate.strategy_name,
                    opportunity_score=ranking_decision.candidate.opportunity_score,
                    ranking_position=ranking_decision.ranking_position,
                )
            else:
                symbol_outcome = self._execute_candidate(
                    ranking_decision.candidate,
                    cycle_id,
                    account_snapshot,
                    ranking_decision.ranking_position,
                    now=now,
                )
            symbol_outcomes.append(symbol_outcome)
            attempted_orders += symbol_outcome.order_attempted
            executed_orders += symbol_outcome.order_executed
            for risk_filter in symbol_outcome.risk_filters:
                active_filters[risk_filter] = active_filters.get(risk_filter, 0) + 1

        status_snapshot = self._build_status_snapshot(
            cycle_id=cycle_id,
            account_snapshot=account_snapshot,
            open_positions=open_positions,
            attempted_orders=attempted_orders,
            executed_orders=executed_orders,
            symbol_outcomes=symbol_outcomes,
            ranked_candidate_decisions=ranked_candidate_decisions,
            execution_budget=execution_budget,
        )
        self.state_store.set_status_snapshot(status_snapshot)
        cycle_metric = self._build_cycle_metric(cycle_id, analyzed_symbols, attempted_orders, executed_orders, active_filters, module_errors)
        self.metrics_repository.record_cycle_metric(cycle_metric)
        self._maybe_notify_market_context(status_snapshot, attempted_orders, executed_orders)
        return cycle_metric

    def stop(self) -> None:
        """Solicita a parada do loop principal e desconecta o terminal.

        Parâmetros:
            Nenhum.

        Retorno:
            Nenhum.
        """

        self.running = False
        self.market_data_service.disconnect()

    def _sync_mt5_history_to_trade_metrics(self) -> None:
        """Importa trades fechadas no dia do histórico MT5 para trade_metrics.

        Usado no startup do run_forever para popular o dashboard
        com trades anteriores ao início da sessão corrente (inclusive manuais).
        Ignora trades já gravadas (mesmo timestamp+symbol+direction).
        """
        try:
            if not hasattr(self.market_data_service, "fetch_closed_trades_today"):
                return
            closed_trades = self.market_data_service.fetch_closed_trades_today()
            if not closed_trades:
                return
            for trade_data in closed_trades:
                ts = datetime.fromisoformat(trade_data["timestamp"])
                # Dedup: se o repositório concreto suportar, verifica duplicata antes de inserir
                if hasattr(self.metrics_repository, "has_trade_near_timestamp"):
                    if self.metrics_repository.has_trade_near_timestamp(
                        trade_data["symbol"], trade_data["direction"], ts, tolerance_sec=90
                    ):
                        continue
                trade_metric = TradeMetric(
                    symbol=trade_data["symbol"],
                    direction=trade_data["direction"],
                    lot_size=trade_data["lot_size"],
                    entry_price=trade_data["entry_price"],
                    exit_price=trade_data["exit_price"],
                    pnl=trade_data["pnl"],
                    pnl_pct=0.0,
                    duration_minutes=trade_data["duration_minutes"],
                    exit_reason=trade_data["exit_reason"],
                    cycle_id="mt5_import",
                    timestamp=ts,
                )
                self.metrics_repository.record_trade_metric(trade_metric)
            self.logger.info(
                "histórico MT5 sincronizado",
                extra={"context": {"trades_importadas": len(closed_trades)}},
            )
        except Exception:
            self.logger.warning("falha ao sincronizar histórico MT5", extra={"context": {}}, exc_info=True)

    def _analyze_symbol(self, symbol: str, cycle_id: str) -> tuple[PreparedSymbolCandidate | None, SymbolCycleOutcome | None]:
        market_status = self.market_data_service.get_market_status(symbol)
        tick_snapshot = self.market_data_service.fetch_tick(symbol)
        if tick_snapshot is None:
            return None, SymbolCycleOutcome(symbol=symbol, analyzed=False, order_attempted=0, order_executed=0, risk_filters=("tick_unavailable",), market_status=market_status.value, decision_reason="tick indisponível")
        fast_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=FAST_TIMEFRAME, count=TREND_FAST_CANDLES)
        slow_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=SLOW_TIMEFRAME, count=TREND_SLOW_CANDLES)
        daily_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=PIVOT_TIMEFRAME, count=1, start_position=1)
        mid_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=MID_TIMEFRAME, count=MID_CANDLES)
        macro_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=PIVOT_TIMEFRAME, count=MACRO_CANDLES)
        if fast_candle_data.empty or slow_candle_data.empty:
            return None, SymbolCycleOutcome(symbol=symbol, analyzed=False, order_attempted=0, order_executed=0, risk_filters=("candle_unavailable",), market_status=market_status.value, decision_reason="candles indisponíveis")

        symbol_settings = get_symbol_settings(symbol)
        technical_analysis = build_technical_analysis(
            symbol=symbol,
            asset_type=symbol_settings.asset_type,
            market_status=market_status,
            bid_price=tick_snapshot.bid,
            ask_price=tick_snapshot.ask,
            fast_candle_data=fast_candle_data,
            slow_candle_data=slow_candle_data,
            daily_candle_data=daily_candle_data,
            mid_candle_data=mid_candle_data,
            macro_candle_data=macro_candle_data,
        )
        calibration_profile = self.metrics_repository.get_symbol_confluence_profile(symbol)
        if calibration_profile is not None:
            technical_analysis = replace(
                technical_analysis,
                metadata={
                    **technical_analysis.metadata,
                    "confluence_profile": calibration_profile.as_metadata(),
                },
            )
        # Scalper M1: injetar thresholds relaxados quando não há calibração manual
        if calibration_profile is None and symbol.upper() in _SCALPER_M1_SYMBOLS:
            technical_analysis = replace(
                technical_analysis,
                metadata={
                    **technical_analysis.metadata,
                    "confluence_profile": _SCALPER_M1_CONFLUENCE_PROFILE,
                },
            )
        signal_decision = consolidate_signal(
            technical_analysis=technical_analysis,
            adaptive_engine=self.adaptive_engine,
            psychology_engine=self.psychology_engine,
            cycle_id=cycle_id,
        )
        signal_decision = self.specialized_strategy.apply_strategy(signal_decision, technical_analysis)
        strategy_name = str(signal_decision.metadata.get("strategy_name", "PADRAO_DIRECIONAL"))
        opportunity_score = float(signal_decision.metadata.get("opportunity_score", 0.0) or 0.0)
        if signal_decision.signal == Signal.NEUTRAL:
            risk_filters = ("specialized_strategy",) if signal_decision.metadata.get("specialized_strategy_block") else ()
            self._record_decision_event(
                cycle_id=cycle_id,
                symbol=symbol,
                signal_decision=signal_decision,
                market_status=market_status,
                strategy_name=strategy_name,
                ranking_position=None,
                opportunity_score=opportunity_score,
                technical_analysis=technical_analysis,
            )
            return None, SymbolCycleOutcome(
                symbol=symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=risk_filters,
                market_status=market_status.value,
                signal=signal_decision.signal.value,
                decision_reason=signal_decision.reason,
                strategy_name=strategy_name,
                opportunity_score=opportunity_score,
            )
        return PreparedSymbolCandidate(
            symbol=symbol,
            market_status=market_status,
            technical_analysis=technical_analysis,
            signal_decision=signal_decision,
            strategy_name=strategy_name,
            opportunity_score=float(
                (signal_decision.metadata.get("ranking_context") or {}).get("composite_rank_score")
                or signal_decision.metadata.get("opportunity_score")
                or 0.0
            ),
        ), None

    def _execute_candidate(self, candidate: PreparedSymbolCandidate, cycle_id: str, account_snapshot: Any, ranking_position: int, now: datetime | None = None) -> SymbolCycleOutcome:
        setup_key = make_setup_key(candidate.strategy_name, candidate.signal_decision.signal)
        decision_id = self._record_decision_event(
            cycle_id=cycle_id,
            symbol=candidate.symbol,
            signal_decision=candidate.signal_decision,
            market_status=candidate.market_status,
            strategy_name=candidate.strategy_name,
            ranking_position=ranking_position,
            opportunity_score=candidate.opportunity_score,
            technical_analysis=candidate.technical_analysis,
        )
        # Fase 1 — Shadow Mode: predição observacional, nunca altera decisão
        self._try_record_shadow_prediction(decision_id, candidate, cycle_id)
        # Fase 3 — Challenger: ajuste de score logado; só altera decisões quando CHALLENGER/CHAMPION
        self._try_record_challenger_log(decision_id, candidate, cycle_id)
        # Memória curta: cooldown por setup antes da avaliação de risco
        setup_blocked, setup_block_reason = self.short_term_memory.is_setup_blocked(candidate.symbol, setup_key)
        if setup_blocked:
            self._transition_state(RobotState.ELEGIVEL, cycle_id, "candidato_aprovado_pelo_budget", candidate.symbol)
            self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, setup_block_reason, candidate.symbol)
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="entry_blocked",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=datetime.now(tz=UTC),
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "ranking_position": ranking_position,
                        "reason": setup_block_reason,
                        "active_filters": [RiskFilterType.SETUP_COOLDOWN.value],
                        "opportunity_score": candidate.opportunity_score,
                    },
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=(RiskFilterType.SETUP_COOLDOWN.value,),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=setup_block_reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )
        # Fase 6: verificação de orçamento de sessão
        now_exec = now or datetime.now(tz=UTC)
        asset_type_val = candidate.technical_analysis.asset_type.value
        session_blocked, session_reason = self.session_budget.check(candidate.symbol, asset_type_val, now_exec)
        if session_blocked:
            self._transition_state(RobotState.ELEGIVEL, cycle_id, "candidato_aprovado_pelo_budget", candidate.symbol)
            self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, session_reason, candidate.symbol)
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="entry_blocked",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=now_exec,
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "ranking_position": ranking_position,
                        "reason": session_reason,
                        "active_filters": [RiskFilterType.SESSION_BUDGET.value],
                        "opportunity_score": candidate.opportunity_score,
                    },
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=(RiskFilterType.SESSION_BUDGET.value,),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=session_reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )

        self._transition_state(RobotState.ELEGIVEL, cycle_id, "avaliando_risco", candidate.symbol)
        open_positions = self.market_data_service.fetch_positions()

        # Fase 6: verificação de exposição por correlação
        corr_blocked, corr_reason = self.correlation_guard.check(candidate.symbol, open_positions)
        if corr_blocked:
            self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, corr_reason, candidate.symbol)
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="entry_blocked",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=now_exec,
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "ranking_position": ranking_position,
                        "reason": corr_reason,
                        "active_filters": [RiskFilterType.CORRELATION_OVEREXPOSURE.value],
                        "opportunity_score": candidate.opportunity_score,
                    },
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=(RiskFilterType.CORRELATION_OVEREXPOSURE.value,),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=corr_reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )

        # Fase 6: verificação de deterioração de performance
        perf_degraded, perf_reason = self.performance_watcher.is_deteriorating(candidate.symbol)
        if perf_degraded:
            self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, perf_reason, candidate.symbol)
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="entry_blocked",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=now_exec,
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "ranking_position": ranking_position,
                        "reason": perf_reason,
                        "active_filters": [RiskFilterType.PERFORMANCE_DETERIORATION.value],
                        "opportunity_score": candidate.opportunity_score,
                    },
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=(RiskFilterType.PERFORMANCE_DETERIORATION.value,),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=perf_reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )

        risk_evaluation = self.risk_manager.evaluate_entry(
            symbol=candidate.symbol,
            market_status=candidate.market_status,
            open_positions=open_positions,
            account_snapshot=account_snapshot,
            session_start_balance=self.state_store.get_session_start_balance() or account_snapshot.balance,
            signal_decision=candidate.signal_decision,
            cycle_id=cycle_id,
            now=now_exec,
            asset_type=candidate.technical_analysis.asset_type,
            technical_analysis=candidate.technical_analysis,
        )
        if not risk_evaluation.allowed:
            self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, risk_evaluation.reason, candidate.symbol)
            self.short_term_memory.record_outcome(candidate.symbol, setup_key, "risk_blocked", cycle_id)
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="entry_blocked",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=datetime.now(tz=UTC),
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "ranking_position": ranking_position,
                        "reason": risk_evaluation.reason,
                        "active_filters": [risk_filter.value for risk_filter in risk_evaluation.active_filters],
                        "opportunity_score": candidate.opportunity_score,
                    },
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=tuple(risk_filter.value for risk_filter in risk_evaluation.active_filters),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=risk_evaluation.reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )

        stop_distance, _ = self.execution_service.calculate_dynamic_stop_distances(candidate.technical_analysis.atr_value, candidate.signal_decision.signal)
        symbol_settings = get_symbol_settings(candidate.symbol)
        sizing_result = calculate_lot_size(
            symbol=candidate.symbol,
            asset_type=symbol_settings.asset_type,
            account_balance=account_snapshot.balance,
            stop_distance=stop_distance,
            accumulated_profit=self.state_store.get_accumulated_profit(candidate.symbol),
            adaptive_sizing=self.adaptive_sizing,
        )
        order_request = self.execution_service.prepare_order_request(
            signal_decision=candidate.signal_decision,
            technical_analysis=candidate.technical_analysis,
            sizing_result=sizing_result,
            cycle_id=cycle_id,
        )
        if order_request is None:
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=("order_request_unavailable",),
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason="ordem não pôde ser preparada",
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )

        # ── Pre-sinal: aguarda SIGNAL_PRE_DELAY_SECONDS antes de executar ───────
        _now = datetime.now(tz=UTC)
        _signal_val = candidate.signal_decision.signal.value
        _pending = self._pending_signals.get(candidate.symbol)
        if _pending is None or _pending[0] != _signal_val:
            # Primeira detecção do sinal — registrar e notificar antecipação
            self._pending_signals[candidate.symbol] = (_signal_val, _now)
            _direction = "COMPRA" if _signal_val.startswith("long") else "VENDA"
            self.notifier.notify("pre_signal", {
                "symbol": candidate.symbol,
                "signal": _signal_val,
                "direction": _direction,
                "timeframe": FAST_TIMEFRAME,
                "trend_timeframe": SLOW_TIMEFRAME,
                "price": order_request.price,
                "stop_loss": order_request.stop_loss_price,
                "take_profit": order_request.take_profit_price,
                "reason": candidate.signal_decision.reason,
                "lot": order_request.lot_size,
                "delay_seconds": SIGNAL_PRE_DELAY_SECONDS,
            })
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="pre_signal",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=_now,
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={"signal": _signal_val, "direction": _direction},
                )
            )
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=("pre_signal_delay",),
                market_status=candidate.market_status.value,
                signal=_signal_val,
                decision_reason=f"pré-sinal enviado — entrada em {SIGNAL_PRE_DELAY_SECONDS // 60} min",
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )
        elif (_now - _pending[1]).total_seconds() < SIGNAL_PRE_DELAY_SECONDS:
            # Sinal confirmando mas ainda dentro do prazo de espera
            _remaining = int(SIGNAL_PRE_DELAY_SECONDS - (_now - _pending[1]).total_seconds())
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=0,
                order_executed=0,
                risk_filters=("pre_signal_waiting",),
                market_status=candidate.market_status.value,
                signal=_signal_val,
                decision_reason=f"aguardando pré-sinal — {_remaining}s restantes",
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )
        else:
            # Prazo atingido — limpar fila e executar
            self._pending_signals.pop(candidate.symbol, None)
        # ─────────────────────────────────────────────────────────────────────────

        # Visual Shadow Gate: árbitro textual de IA antes de enviar a ordem
        from ghost.config import settings as _cfg_gate
        if getattr(_cfg_gate, 'VISUAL_SHADOW_GATE_ENABLED', False) and self.advisor is not None:
            gate_result = self.advisor.gate_pre_execution(
                symbol=candidate.symbol,
                signal=candidate.signal_decision.signal.value,
                confidence=candidate.signal_decision.confidence,
                technical_analysis=candidate.technical_analysis,
                provider=getattr(_cfg_gate, 'VISUAL_SHADOW_GATE_PROVIDER', 'auto'),
            )
            self.metrics_repository.record_runtime_event(
                RuntimeEvent(
                    event_type="visual_shadow_gate",
                    event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                    timestamp=datetime.now(tz=UTC),
                    cycle_id=cycle_id,
                    symbol=candidate.symbol,
                    payload={
                        "allowed": gate_result["allowed"],
                        "reason": gate_result["reason"],
                        "block_on_reject": getattr(_cfg_gate, 'VISUAL_SHADOW_GATE_BLOCK_ON_REJECT', False),
                    },
                )
            )
            if not gate_result["allowed"] and getattr(_cfg_gate, 'VISUAL_SHADOW_GATE_BLOCK_ON_REJECT', False):
                self._transition_state(RobotState.BLOQUEADO_POR_RISCO, cycle_id, f"visual_gate_veto: {gate_result['reason'][:60]}", candidate.symbol)
                return SymbolCycleOutcome(
                    symbol=candidate.symbol,
                    analyzed=True,
                    order_attempted=0,
                    order_executed=0,
                    risk_filters=("visual_shadow_gate",),
                    market_status=candidate.market_status.value,
                    signal=candidate.signal_decision.signal.value,
                    decision_reason=f"visual gate vetou: {gate_result['reason'][:80]}",
                    strategy_name=candidate.strategy_name,
                    opportunity_score=candidate.opportunity_score,
                    ranking_position=ranking_position,
                )

        order_result = self.execution_service.place_order(order_request)
        _entry_time = datetime.now(tz=UTC)
        if order_result.status == OrderStatus.EXECUTED:
            self.notifier.notify("order_result", {
                "cycle_id": cycle_id,
                "order_result": order_result,
                "timeframe": FAST_TIMEFRAME,
                "trend_timeframe": SLOW_TIMEFRAME,
                "opened_at": _entry_time.strftime("%H:%M"),
            })
        self.metrics_repository.record_runtime_event(
            RuntimeEvent(
                event_type="order_attempt",
                event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                timestamp=datetime.now(tz=UTC),
                cycle_id=cycle_id,
                symbol=candidate.symbol,
                payload={
                    "ranking_position": ranking_position,
                    "status": order_result.status.value,
                    "message": order_result.message,
                    "opportunity_score": candidate.opportunity_score,
                },
            )
        )
        self.metrics_repository.record_canonical_order(
            CanonicalOrder(
                order_id=f"ord-{uuid4().hex}",
                decision_id=decision_id,
                ticket=order_result.order_id,
                symbol=candidate.symbol,
                side=order_request.side.value,
                lot_size=order_result.lot_size,
                requested_price=order_result.price,
                stop_loss_price=order_result.stop_loss_price,
                take_profit_price=order_result.take_profit_price,
                status=order_result.status.value,
                data_source=DataSource.LIVE,
                cycle_id=cycle_id,
                created_at=datetime.now(tz=UTC),
            )
        )
        if order_result.status == OrderStatus.EXECUTED:
            self._transition_state(RobotState.OBSERVANDO, cycle_id, "ordem_executada", candidate.symbol)
            self.short_term_memory.record_outcome(candidate.symbol, setup_key, "executed", cycle_id)
            self.risk_manager.register_entry(candidate.symbol)
            self.state_store.register_open_order(order_request, order_result, opened_at=datetime.now(tz=UTC))
            # Fase 6: registrar execução no orçamento de sessão
            self.session_budget.record_execution(candidate.symbol, asset_type_val, datetime.now(tz=UTC))
            return SymbolCycleOutcome(
                symbol=candidate.symbol,
                analyzed=True,
                order_attempted=1,
                order_executed=1,
                market_status=candidate.market_status.value,
                signal=candidate.signal_decision.signal.value,
                decision_reason=candidate.signal_decision.reason,
                strategy_name=candidate.strategy_name,
                opportunity_score=candidate.opportunity_score,
                ranking_position=ranking_position,
            )
        outcome_str = "order_failed" if order_result.status == OrderStatus.REJECTED else "setup_cooldown"
        self.short_term_memory.record_outcome(candidate.symbol, setup_key, outcome_str, cycle_id)
        return SymbolCycleOutcome(
            symbol=candidate.symbol,
            analyzed=True,
            order_attempted=1,
            order_executed=0,
            risk_filters=(order_result.status.value,),
            market_status=candidate.market_status.value,
            signal=candidate.signal_decision.signal.value,
            decision_reason=order_result.message,
            strategy_name=candidate.strategy_name,
            opportunity_score=candidate.opportunity_score,
            ranking_position=ranking_position,
        )

    def _record_decision_event(
        self,
        cycle_id: str,
        symbol: str,
        signal_decision: SignalDecision,
        market_status: MarketStatus,
        strategy_name: str,
        ranking_position: int | None,
        opportunity_score: float,
        technical_analysis: TechnicalAnalysis | None = None,
    ) -> str:
        decision_id = f"dec-{uuid4().hex}"
        self.metrics_repository.record_runtime_event(
            RuntimeEvent(
                event_type="signal_decision",
                event_version=RUNTIME_EVENTS_SCHEMA_VERSION,
                timestamp=datetime.now(tz=UTC),
                cycle_id=cycle_id,
                symbol=symbol,
                payload={
                    "signal": signal_decision.signal.value,
                    "reason": signal_decision.reason,
                    "market_status": market_status.value,
                    "strategy_name": strategy_name,
                    "regime": signal_decision.metadata.get("regime", "unknown"),
                    "raw_score": signal_decision.metadata.get("raw_score", 0.0),
                    "threshold_used": signal_decision.metadata.get("threshold_used", 0.0),
                    "opportunity_score": opportunity_score,
                    "ranking_position": ranking_position,
                    "profile_source": signal_decision.metadata.get("profile_source", "default"),
                },
            )
        )
        self.metrics_repository.record_canonical_decision(
            CanonicalDecision(
                decision_id=decision_id,
                cycle_id=cycle_id,
                symbol=symbol,
                data_source=DataSource.LIVE,
                signal=signal_decision.signal.value,
                reason=signal_decision.reason,
                opportunity_score=opportunity_score,
                market_status=market_status.value,
                strategy_name=strategy_name,
                decided_at=datetime.now(tz=UTC),
                confluence_score=float(signal_decision.metadata.get("raw_score") or 0.0),
                market_regime=signal_decision.metadata.get("regime"),
                ranking_position=ranking_position,
                rationale={
                    k: v for k, v in signal_decision.metadata.items()
                    if k in ("regime", "raw_score", "threshold_used", "profile_source", "rationale")
                },
            )
        )
        if technical_analysis is not None:
            snapshot = build_feature_snapshot(
                decision_id=decision_id,
                cycle_id=cycle_id,
                technical_analysis=technical_analysis,
                signal_decision=signal_decision,
            )
            self.metrics_repository.record_decision_feature_snapshot(snapshot)
        return decision_id

    def _try_record_shadow_prediction(
        self,
        decision_id: str,
        candidate: PreparedSymbolCandidate,
        cycle_id: str,
    ) -> None:
        """Executa o shadow scorer e persiste a predição. Nunca propaga exceção."""
        if self.shadow_scorer is None:
            return
        try:
            asset_class = candidate.technical_analysis.asset_type.value.upper()
            snapshot = self.metrics_repository.__class__.__name__  # apenas para detectar tipo
            # Busca snapshot de features associado à decisão recém-gravada
            feature_snapshot = None
            get_snap = getattr(self.metrics_repository, "get_decision_feature_snapshot", None)
            if get_snap is not None:
                feature_snapshot = get_snap(decision_id)
            if feature_snapshot is None:
                return
            prob, latency_ms, model_version = self.shadow_scorer.predict(feature_snapshot, asset_class)
            self.metrics_repository.record_shadow_prediction(
                decision_id=decision_id,
                cycle_id=cycle_id,
                symbol=candidate.symbol,
                asset_class=asset_class,
                model_version=model_version,
                model_family=self.shadow_scorer.model_family.value,
                model_probability=prob,
                latency_ms=latency_ms,
                opportunity_score=candidate.opportunity_score,
                signal=candidate.signal_decision.signal.value,
            )
        except Exception:
            self.logger.warning(
                "shadow prediction falhou — descartada",
                extra={"context": {"decision_id": decision_id, "symbol": candidate.symbol}},
                exc_info=True,
            )

    def _try_record_challenger_log(
        self,
        decision_id: str,
        candidate: PreparedSymbolCandidate,
        cycle_id: str,
    ) -> None:
        """Registra ajuste challenger (ativo ou contrafactual). Nunca propaga exceção.

        Em Fase 4, se _rollback_active=True, força adjustment_active=False no log
        para garantir rastreabilidade do período de rollback.
        """
        if self.challenger_adjuster is None:
            return
        try:
            asset_class = candidate.technical_analysis.asset_type.value.upper()
            feature_snapshot = self.metrics_repository.get_decision_feature_snapshot(decision_id)
            if feature_snapshot is None:
                return
            result = self.challenger_adjuster.adjust(
                feature_snapshot, candidate.opportunity_score, asset_class
            )
            # Fase 4 — rollback override: se rollback ativo, desativa ajuste neste ciclo
            if self._rollback_active and result.adjustment_active:
                from dataclasses import replace as _replace
                result = _replace(
                    result,
                    adjustment_active=False,
                    adjusted_score=result.original_score,
                    decision_source="heuristic",
                )
            self.metrics_repository.record_challenger_log(
                decision_id=decision_id,
                cycle_id=cycle_id,
                symbol=candidate.symbol,
                asset_class=asset_class,
                model_version=result.model_version,
                model_probability=result.model_probability,
                original_score=result.original_score,
                adjusted_score=result.adjusted_score,
                k_value=result.k,
                adjustment_active=result.adjustment_active,
                decision_source=result.decision_source,
            )
        except Exception:
            self.logger.warning(
                "challenger log falhou — descartado",
                extra={"context": {"decision_id": decision_id, "symbol": candidate.symbol}},
                exc_info=True,
            )

    def _try_record_ranker_log(
        self,
        cycle_id: str,
        decisions: list[RankerDecision],
    ) -> None:
        """Registra decisões do ranker no ranker_log. Nunca propaga exceção."""
        if not decisions:
            return
        try:
            now = datetime.now(tz=UTC)
            for d in decisions:
                self.metrics_repository.record_ranker_log(
                    cycle_id=cycle_id,
                    symbol=d.symbol,
                    original_rank=d.original_rank,
                    ml_rank=d.ml_rank,
                    opportunity_score=d.opportunity_score,
                    ml_score=d.ml_score,
                    model_probability=d.model_probability,
                    model_version=d.model_version,
                    blend_active=d.blend_active,
                    logged_at=now,
                )
        except Exception:
            self.logger.warning("ranker log falhou — descartado", exc_info=True)

    def _run_rollback_check(self, cycle_id: str) -> None:
        """Verifica triggers de rollback a cada 10 ciclos. Nunca propaga exceção.

        Atualiza self._rollback_active. Registra evento no rollback_log quando
        should_rollback muda de estado.
        """
        if self.rollback_guard is None:
            return
        # verifica a cada 10 ciclos para não sobrecarregar SQLite
        if (self.cycle_counter - self._rollback_last_checked_cycle) < 10:
            return
        try:
            self._rollback_last_checked_cycle = self.cycle_counter
            status = self.rollback_guard.check()
            prev_active = self._rollback_active
            self._rollback_active = status.should_rollback
            # loga evento quando muda de estado
            if status.should_rollback != prev_active or status.should_rollback:
                self.metrics_repository.record_rollback_event(
                    trigger=status.trigger.value,
                    detail=status.detail,
                    should_rollback=status.should_rollback,
                    checked_at=status.checked_at,
                )
            if status.should_rollback:
                self.logger.warning(
                    "rollback ativado: modelo desativado preventivamente",
                    extra={"context": {
                        "trigger": status.trigger.value,
                        "detail": status.detail,
                        "cycle_id": cycle_id,
                    }},
                )
            elif prev_active and not status.should_rollback:
                self.logger.info(
                    "rollback desativado: m\u00e9tricas voltaram ao normal",
                    extra={"context": {"cycle_id": cycle_id}},
                )
        except Exception:
            self.logger.warning("rollback check falhou \u2014 estado mantido", exc_info=True)


    def _apply_execution_budget(self, ranked_candidates: list[PreparedSymbolCandidate]) -> tuple[list[RankedCandidateDecision], dict[str, Any]]:
        budget_limits = self._build_execution_budget()
        selected_total = 0
        selected_by_symbol: dict[str, int] = {}
        selected_by_asset_type = {asset_type: 0 for asset_type in budget_limits["asset_type_limits"]}
        ranking_decisions: list[RankedCandidateDecision] = []
        for ranking_position, candidate in enumerate(ranked_candidates, start=1):
            asset_type_key = candidate.technical_analysis.asset_type.value
            if asset_type_key not in selected_by_asset_type:
                asset_type_key = AssetType.UNKNOWN.value
            budget_reason = self._resolve_budget_block_reason(candidate, asset_type_key, selected_total, selected_by_symbol, selected_by_asset_type, budget_limits)
            if budget_reason is None:
                selected_total += 1
                selected_by_symbol[candidate.symbol] = selected_by_symbol.get(candidate.symbol, 0) + 1
                selected_by_asset_type[asset_type_key] = selected_by_asset_type.get(asset_type_key, 0) + 1
                ranking_decisions.append(RankedCandidateDecision(candidate=candidate, ranking_position=ranking_position, budget_allowed=True))
                continue
            ranking_decisions.append(
                RankedCandidateDecision(
                    candidate=candidate,
                    ranking_position=ranking_position,
                    budget_allowed=False,
                    budget_reason=budget_reason,
                )
            )
        return ranking_decisions, {
            **budget_limits,
            "selected_candidates": selected_total,
            "selected_by_symbol": selected_by_symbol,
            "selected_by_asset_type": selected_by_asset_type,
            "blocked_candidates": sum(1 for ranking_decision in ranking_decisions if not ranking_decision.budget_allowed),
        }

    @staticmethod
    def _build_execution_budget() -> dict[str, Any]:
        return {
            "max_total_executions": RANKING_BUDGET_MAX_TOTAL_EXECUTIONS,
            "max_executions_per_symbol": RANKING_BUDGET_MAX_EXECUTIONS_PER_SYMBOL,
            "asset_type_limits": {
                AssetType.FOREX.value: RANKING_BUDGET_MAX_FOREX_EXECUTIONS,
                AssetType.CRYPTO.value: RANKING_BUDGET_MAX_CRYPTO_EXECUTIONS,
                AssetType.UNKNOWN.value: RANKING_BUDGET_MAX_UNKNOWN_EXECUTIONS,
            },
        }

    @staticmethod
    def _resolve_budget_block_reason(
        candidate: PreparedSymbolCandidate,
        asset_type_key: str,
        selected_total: int,
        selected_by_symbol: dict[str, int],
        selected_by_asset_type: dict[str, int],
        budget_limits: dict[str, Any],
    ) -> str | None:
        if selected_total >= int(budget_limits["max_total_executions"]):
            return f"orcamento total do ciclo esgotado ({int(budget_limits['max_total_executions'])})"
        if selected_by_symbol.get(candidate.symbol, 0) >= int(budget_limits["max_executions_per_symbol"]):
            return f"orcamento do ativo {candidate.symbol} esgotado"
        asset_type_limit = int(budget_limits["asset_type_limits"].get(asset_type_key, 0))
        if selected_by_asset_type.get(asset_type_key, 0) >= asset_type_limit:
            return f"orcamento da classe {asset_type_key} esgotado ({asset_type_limit})"
        return None

    @staticmethod
    def _serialize_ranking_decision(ranking_decision: RankedCandidateDecision) -> dict[str, Any]:
        candidate = ranking_decision.candidate
        ranking_context = candidate.signal_decision.metadata.get("ranking_context") or {}
        return {
            "symbol": candidate.symbol,
            "signal": candidate.signal_decision.signal.value,
            "regime": candidate.signal_decision.metadata.get("regime", "unknown"),
            "opportunity_score": candidate.opportunity_score,
            "composite_rank_score": ranking_context.get("composite_rank_score", candidate.opportunity_score),
            "liquidity_score": ranking_context.get("liquidity_score"),
            "risk_score": ranking_context.get("risk_score"),
            "structural_score": ranking_context.get("structural_score"),
            "ranking_rationale": ranking_context.get("rationale", ""),
            "strategy_name": candidate.strategy_name,
            "ranking_position": ranking_decision.ranking_position,
            "budget_allowed": ranking_decision.budget_allowed,
            "budget_reason": ranking_decision.budget_reason,
            "asset_type": candidate.technical_analysis.asset_type.value,
        }

    def _manage_open_positions(self, cycle_id: str, open_positions: list[Any], account_snapshot: Any) -> None:
        # ── Detectar fechamentos externos (SL/TP do broker ou manuais) ──────────
        live_tickets: set[int] = {int(p.ticket) for p in open_positions if p.ticket is not None}
        state_tickets: list[int] = self.state_store.get_open_trade_tickets()
        _MAX_ORPHAN_RETRIES = 5
        for orphan_ticket in state_tickets:
            if orphan_ticket not in live_tickets:
                # Posição foi fechada fora do bot — buscar preço e pnl no histórico MT5
                closed_deal = self.market_data_service.fetch_last_closed_deal(orphan_ticket)
                if closed_deal is None:
                    # Deal ainda não disponível no histórico MT5 (timing race).
                    # Aguardar até _MAX_ORPHAN_RETRIES ciclos antes de usar fallback.
                    attempts = self._orphan_retry_count.get(orphan_ticket, 0) + 1
                    self._orphan_retry_count[orphan_ticket] = attempts
                    if attempts < _MAX_ORPHAN_RETRIES:
                        self.logger.debug(
                            "deal orfão aguardando histórico MT5",
                            extra={"context": {"ticket": orphan_ticket, "tentativa": attempts}},
                        )
                        continue
                    # Fallback após esgotar tentativas: registra sem dados de deal
                    self.logger.warning(
                        "deal orfão não encontrado após retries, usando fallback",
                        extra={"context": {"ticket": orphan_ticket}},
                    )
                self._orphan_retry_count.pop(orphan_ticket, None)
                exit_price = closed_deal.get("exit_price", 0.0) if closed_deal else 0.0
                pnl = closed_deal.get("profit", 0.0) if closed_deal else 0.0
                exit_reason = closed_deal.get("reason", "sl_tp_ou_manual") if closed_deal else "sl_tp_ou_manual"
                trade_metric = self.state_store.close_trade_context(
                    ticket=orphan_ticket,
                    exit_price=exit_price,
                    exit_reason=exit_reason,
                    closed_at=datetime.now(tz=UTC),
                    pnl=pnl,
                )
                if trade_metric is not None:
                    self.metrics_repository.record_trade_metric(trade_metric)
                    self.performance_watcher.record_outcome(trade_metric.symbol, trade_metric.pnl)
                    self.logger.info(
                        "posição fechada externamente registrada",
                        extra={"context": {"ticket": orphan_ticket, "pnl": pnl, "reason": exit_reason}},
                    )
        # ── Reconciliar posições MT5 sem registro em open_trades ───────────────
        state_tickets_set = set(state_tickets)
        for position_snapshot in open_positions:
            if position_snapshot.ticket is not None and int(position_snapshot.ticket) not in state_tickets_set:
                self.state_store.register_mt5_position(position_snapshot)
                self.logger.info(
                    "posição MT5 reconciliada — registro criado em open_trades",
                    extra={"context": {"ticket": position_snapshot.ticket, "symbol": position_snapshot.symbol, "profit": position_snapshot.profit}},
                )
        # ─────────────────────────────────────────────────────────────────────────
        for position_snapshot in open_positions:
            # Atualizar profit flutuante no estado
            if position_snapshot.ticket is not None:
                self.state_store.update_open_trade_profit(int(position_snapshot.ticket), float(position_snapshot.profit))
            tick_snapshot = self.market_data_service.fetch_tick(position_snapshot.symbol)
            if tick_snapshot is None:
                continue
            fast_candle_data = self.market_data_service.fetch_candles(position_snapshot.symbol, timeframe=FAST_TIMEFRAME, count=TREND_FAST_CANDLES)
            slow_candle_data = self.market_data_service.fetch_candles(position_snapshot.symbol, timeframe=SLOW_TIMEFRAME, count=TREND_SLOW_CANDLES)
            daily_candle_data = self.market_data_service.fetch_candles(position_snapshot.symbol, timeframe=PIVOT_TIMEFRAME, count=1, start_position=1)
            mid_candle_data = self.market_data_service.fetch_candles(position_snapshot.symbol, timeframe=MID_TIMEFRAME, count=MID_CANDLES)
            macro_candle_data = self.market_data_service.fetch_candles(position_snapshot.symbol, timeframe=PIVOT_TIMEFRAME, count=MACRO_CANDLES)
            if fast_candle_data.empty or slow_candle_data.empty:
                continue
            symbol_settings = get_symbol_settings(position_snapshot.symbol)
            technical_analysis = build_technical_analysis(
                symbol=position_snapshot.symbol,
                asset_type=symbol_settings.asset_type,
                market_status=self.market_data_service.get_market_status(position_snapshot.symbol),
                bid_price=tick_snapshot.bid,
                ask_price=tick_snapshot.ask,
                fast_candle_data=fast_candle_data,
                slow_candle_data=slow_candle_data,
                daily_candle_data=daily_candle_data,
                mid_candle_data=mid_candle_data,
                macro_candle_data=macro_candle_data,
            )
            trailing_decision = self.trailing_manager.evaluate_position(position_snapshot, technical_analysis)
            if trailing_decision.should_close and trailing_decision.exit_reason is not None:
                close_result = self.execution_service.close_position(position_snapshot, trailing_decision.exit_reason, cycle_id)
                self._handle_close_result(position_snapshot, close_result, cycle_id)
            elif trailing_decision.new_stop_loss_price is not None:
                self.execution_service.update_position_stops(
                    position_snapshot=position_snapshot,
                    stop_loss_price=trailing_decision.new_stop_loss_price,
                    take_profit_price=trailing_decision.new_take_profit_price,
                    cycle_id=cycle_id,
                )
            else:
                # ── IA de monitoramento: roda quando trailing não agiu ─────────
                monitor_decision = self.trade_monitor.evaluate(position_snapshot, technical_analysis)
                if monitor_decision.should_close and monitor_decision.exit_reason is not None:
                    close_result = self.execution_service.close_position(position_snapshot, monitor_decision.exit_reason, cycle_id)
                    self._handle_close_result(position_snapshot, close_result, cycle_id)
                elif monitor_decision.new_stop_loss_price is not None:
                    self.execution_service.update_position_stops(
                        position_snapshot=position_snapshot,
                        stop_loss_price=monitor_decision.new_stop_loss_price,
                        take_profit_price=position_snapshot.take_profit_price,
                        cycle_id=cycle_id,
                    )

    def _handle_close_result(self, position_snapshot: Any, close_result: OrderResult, cycle_id: str) -> None:
        if close_result.status != OrderStatus.EXECUTED or position_snapshot.ticket is None:
            return
        trade_metric = self.state_store.close_trade_context(
            ticket=position_snapshot.ticket,
            exit_price=close_result.price,
            exit_reason=close_result.reason,
            closed_at=datetime.now(tz=UTC),
            pnl=position_snapshot.profit,
        )
        if trade_metric is not None:
            self.metrics_repository.record_trade_metric(trade_metric)
            # Fase 6: registrar resultado para vigilância de performance
            self.performance_watcher.record_outcome(trade_metric.symbol, trade_metric.pnl)
            canonical_order = self.metrics_repository.get_canonical_order_by_ticket(position_snapshot.ticket)
            closed_at = trade_metric.timestamp
            opened_at = trade_metric.opened_at or (
                closed_at - timedelta(minutes=trade_metric.duration_minutes)
            )
            self.metrics_repository.record_canonical_trade(
                CanonicalTrade(
                    trade_id=f"trd-{uuid4().hex}",
                    order_id=canonical_order.order_id if canonical_order is not None else None,
                    decision_id=canonical_order.decision_id if canonical_order is not None else None,
                    ticket=position_snapshot.ticket,
                    symbol=trade_metric.symbol,
                    side=trade_metric.direction,
                    lot_size=trade_metric.lot_size,
                    entry_price=trade_metric.entry_price,
                    exit_price=trade_metric.exit_price,
                    pnl=trade_metric.pnl,
                    pnl_pct=trade_metric.pnl_pct,
                    duration_minutes=trade_metric.duration_minutes,
                    exit_reason=trade_metric.exit_reason,
                    data_source=DataSource.LIVE,
                    cycle_id=trade_metric.cycle_id,
                    opened_at=opened_at,
                    closed_at=closed_at,
                    notes="" if canonical_order is not None else "ordem_canonica_nao_encontrada",
                )
            )
        technical_analysis = self._build_symbol_analysis(position_snapshot.symbol)
        if technical_analysis is not None:
            self.adaptive_engine.register_trade_outcome(
                symbol=position_snapshot.symbol,
                signal=Signal.LONG if position_snapshot.side.value == "buy" else Signal.SHORT,
                technical_analysis=technical_analysis,
                pnl=position_snapshot.profit,
                reason=close_result.reason,
            )
        self.psychology_engine.register_trade_result(position_snapshot.symbol, position_snapshot.profit, close_result.reason)
        self.notifier.notify(
            "trade_closed",
            {
                "cycle_id": cycle_id,
                "symbol": position_snapshot.symbol,
                "ticket": position_snapshot.ticket,
                "pnl": position_snapshot.profit,
                "exit_reason": close_result.reason,
                "side": position_snapshot.side.value,
                "entry_price": position_snapshot.entry_price,
                "exit_price": position_snapshot.current_price,
                "lot": position_snapshot.volume,
            },
        )

    def _build_symbol_analysis(self, symbol: str) -> Any:
        tick_snapshot = self.market_data_service.fetch_tick(symbol)
        if tick_snapshot is None:
            return None
        fast_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=FAST_TIMEFRAME, count=TREND_FAST_CANDLES)
        slow_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=SLOW_TIMEFRAME, count=TREND_SLOW_CANDLES)
        daily_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=PIVOT_TIMEFRAME, count=1, start_position=1)
        mid_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=MID_TIMEFRAME, count=MID_CANDLES)
        macro_candle_data = self.market_data_service.fetch_candles(symbol, timeframe=PIVOT_TIMEFRAME, count=MACRO_CANDLES)
        if fast_candle_data.empty or slow_candle_data.empty:
            return None
        symbol_settings = get_symbol_settings(symbol)
        return build_technical_analysis(
            symbol=symbol,
            asset_type=symbol_settings.asset_type,
            market_status=self.market_data_service.get_market_status(symbol),
            bid_price=tick_snapshot.bid,
            ask_price=tick_snapshot.ask,
            fast_candle_data=fast_candle_data,
            slow_candle_data=slow_candle_data,
            daily_candle_data=daily_candle_data,
            mid_candle_data=mid_candle_data,
            macro_candle_data=macro_candle_data,
        )


    @staticmethod
    def _build_cycle_metric(
        cycle_id: str,
        analyzed_symbols: int,
        attempted_orders: int,
        executed_orders: int,
        active_filters: dict[str, int],
        module_errors: dict[str, int],
    ) -> CycleMetric:
        return CycleMetric(
            cycle_id=cycle_id,
            timestamp=datetime.now(tz=UTC),
            analyzed_symbols=analyzed_symbols,
            attempted_orders=attempted_orders,
            executed_orders=executed_orders,
            active_filters=active_filters,
            module_errors=module_errors,
        )

    @staticmethod
    def _resolve_sleep_seconds(active_filters: dict[str, int]) -> int:
        if active_filters.get("market_closed"):
            return MARKET_CLOSED_INTERVAL_SECONDS
        if active_filters.get("low_liquidity"):
            return CYCLE_INTERVAL_LOW_LIQUIDITY_SECONDS
        return CYCLE_INTERVAL_HIGH_LIQUIDITY_SECONDS

    def _build_status_snapshot(
        self,
        cycle_id: str,
        account_snapshot: Any,
        open_positions: list[Any],
        attempted_orders: int,
        executed_orders: int,
        symbol_outcomes: list[SymbolCycleOutcome],
        ranked_candidate_decisions: list[RankedCandidateDecision],
        execution_budget: dict[str, Any],
    ) -> dict[str, Any]:
        current_time = datetime.now(tz=UTC)
        symbols_by_status = {
            MarketStatus.OPEN.value: [],
            MarketStatus.LOW_LIQUIDITY.value: [],
            MarketStatus.CLOSED.value: [],
            MarketStatus.DISCONNECTED.value: [],
        }
        strategy_summary: dict[str, int] = {}
        latest_decisions: dict[str, dict[str, Any]] = {}
        for outcome in symbol_outcomes:
            symbols_by_status.setdefault(outcome.market_status, []).append(outcome.symbol)
            strategy_summary[outcome.strategy_name] = strategy_summary.get(outcome.strategy_name, 0) + 1
            latest_decisions[outcome.symbol] = {
                "market_status": outcome.market_status,
                "signal": outcome.signal,
                "reason": outcome.decision_reason,
                "filters": list(outcome.risk_filters),
                "strategy": outcome.strategy_name,
                "opportunity_score": outcome.opportunity_score,
                "ranking_position": outcome.ranking_position,
            }
        return {
            "cycle_id": cycle_id,
            "cycle_counter": self.cycle_counter,
            "generated_at_utc": current_time.isoformat(),
            "balance": account_snapshot.balance,
            "equity": account_snapshot.equity,
            "profit": account_snapshot.profit,
            "open_positions": len(open_positions),
            "attempted_orders": attempted_orders,
            "executed_orders": executed_orders,
            "market_summary": {status_name: len(symbols) for status_name, symbols in symbols_by_status.items()},
            "symbols_by_status": symbols_by_status,
            "strategy_summary": strategy_summary,
            "latest_decisions": latest_decisions,
            "execution_budget": execution_budget,
            "opportunity_ranking": [self._serialize_ranking_decision(ranking_decision) for ranking_decision in ranked_candidate_decisions[:5]],
            "session_mode": self._resolve_session_mode(symbols_by_status),
            "context_hint": self._build_context_hint(symbols_by_status, attempted_orders, executed_orders),
            "next_forex_open_utc": self._next_forex_open(current_time).isoformat(),
        }

    def _maybe_notify_market_context(self, status_snapshot: dict[str, Any], attempted_orders: int, executed_orders: int) -> None:
        session_mode = status_snapshot.get("session_mode", "")
        if session_mode != "mercado_fechado" or executed_orders > 0:
            return
        market_summary = status_snapshot.get("market_summary", {})
        next_open_raw = status_snapshot.get("next_forex_open_utc", "")
        forex_open = self._filter_symbols_by_asset_type(
            status_snapshot.get("symbols_by_status", {}).get(MarketStatus.OPEN.value, []),
            AssetType.FOREX,
        )
        crypto_open = self._filter_symbols_by_asset_type(
            status_snapshot.get("symbols_by_status", {}).get(MarketStatus.OPEN.value, []),
            AssetType.CRYPTO,
        )
        # Verifica se está dentro da janela de pré-aviso de abertura
        try:
            next_open_dt = datetime.fromisoformat(str(next_open_raw).replace("Z", "+00:00"))
            minutes_until_open = (next_open_dt - datetime.now(tz=UTC)).total_seconds() / 60.0
        except Exception:
            minutes_until_open = float("inf")
        if 0 < minutes_until_open <= FOREX_OPENING_SOON_MINUTES:
            self.notifier.notify("market_opening_soon", {
                "fingerprint": f"opening_soon:{next_open_raw}",
                "next_forex_open_utc": next_open_raw,
                "minutes_until_open": int(minutes_until_open),
            })
            return
        self.notifier.notify("market_closed", {
            "fingerprint": "mercado_fechado",
            "next_forex_open_utc": next_open_raw,
            "closed_count": market_summary.get(MarketStatus.CLOSED.value, 0),
            "open_count": market_summary.get(MarketStatus.OPEN.value, 0),
            "forex_open": forex_open,
            "crypto_open": crypto_open,
        })

    def _resolve_session_mode(self, symbols_by_status: dict[str, list[str]]) -> str:
        open_symbols = symbols_by_status.get(MarketStatus.OPEN.value, [])
        disconnected_symbols = symbols_by_status.get(MarketStatus.DISCONNECTED.value, [])
        low_liquidity_symbols = symbols_by_status.get(MarketStatus.LOW_LIQUIDITY.value, [])
        forex_open = self._filter_symbols_by_asset_type(open_symbols, AssetType.FOREX)
        crypto_open = self._filter_symbols_by_asset_type(open_symbols, AssetType.CRYPTO)
        if disconnected_symbols and len(disconnected_symbols) == len(self.symbols):
            return "terminal_desconectado"
        if crypto_open and not forex_open:
            return "cripto_24_7"
        if low_liquidity_symbols and not open_symbols:
            return "janela_reduzida"
        if open_symbols:
            return "mercado_aberto"
        return "mercado_fechado"

    def _build_context_hint(self, symbols_by_status: dict[str, list[str]], attempted_orders: int, executed_orders: int) -> str:
        open_symbols = symbols_by_status.get(MarketStatus.OPEN.value, [])
        closed_symbols = symbols_by_status.get(MarketStatus.CLOSED.value, [])
        low_liquidity_symbols = symbols_by_status.get(MarketStatus.LOW_LIQUIDITY.value, [])
        forex_open = self._filter_symbols_by_asset_type(open_symbols, AssetType.FOREX)
        crypto_open = self._filter_symbols_by_asset_type(open_symbols, AssetType.CRYPTO)
        if crypto_open and not forex_open:
            return "Forex fechado; cripto segue em monitoramento 24/7"
        if closed_symbols and len(closed_symbols) == len(self.symbols):
            return "Mercado fechado para todos os símbolos monitorados"
        if low_liquidity_symbols and len(low_liquidity_symbols) >= max(1, len(self.symbols) // 2):
            return "Mercado em baixa liquidez; monitoramento reduzido"
        if attempted_orders == 0 and executed_orders == 0:
            return "Sem setup confirmado neste ciclo"
        if executed_orders > 0:
            return "Ordens executadas no último ciclo"
        return "Monitoramento ativo"

    @staticmethod
    def _next_forex_open(reference_time: datetime) -> datetime:
        """Retorna o próximo horário de abertura do Forex (domingo 22:00 UTC)."""
        weekday = reference_time.weekday()  # 0=seg … 4=sex, 5=sáb, 6=dom
        base_22h = reference_time.replace(hour=22, minute=0, second=0, microsecond=0)
        if weekday == 6:  # domingo — abre hoje às 22:00 UTC (se ainda não passou)
            if reference_time < base_22h:
                return base_22h
            return base_22h + timedelta(days=7)  # próximo domingo
        if weekday == 5:  # sábado → amanhã (domingo) às 22:00 UTC
            return base_22h + timedelta(days=1)
        if weekday == 4:  # sexta → domingo em 2 dias às 22:00 UTC
            return base_22h + timedelta(days=2)
        # seg–qui: mercado aberto; próxima abertura no domingo seguinte
        days_to_sunday = 6 - weekday
        return base_22h + timedelta(days=days_to_sunday)

    @staticmethod
    def _filter_symbols_by_asset_type(symbols: list[str], asset_type: AssetType) -> list[str]:
        return [symbol for symbol in symbols if get_symbol_settings(symbol).asset_type == asset_type]
