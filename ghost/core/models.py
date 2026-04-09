"""Este módulo faz os tipos compartilhados do domínio e não faz acesso a MT5, disco ou rede.

Dependências externas: nenhuma.
Dependências internas: nenhuma.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class AssetType(str, Enum):
    """Classifica o tipo do ativo negociado."""

    FOREX = "forex"
    CRYPTO = "crypto"
    B3_FUTURES = "b3_futures"  # Contratos futuros B3: WIN (Mini Índice) e WDO (Mini Dólar)
    UNKNOWN = "unknown"


class AssetClass(str, Enum):
    """Classifica o ativo dentro de uma família de estratégia operacional."""

    FOREX_DIRECIONAL = "forex_direcional"
    FOREX_LATERAL = "forex_lateral"
    CRYPTO_MOMENTUM = "crypto_momentum"
    METAIS = "metais"
    FOREX_SCALPER_M1 = "forex_scalper_m1"  # Scalper M1 — entradas rápidas, SL/TP curtos
    B3_WIN = "b3_win"   # Mini Índice Bovespa
    B3_WDO = "b3_wdo"   # Mini Dólar
    PADRAO = "padrao"


class Signal(str, Enum):
    """Representa o sinal final usado pelo pipeline de decisão."""

    LONG = "long"
    SHORT = "short"
    NEUTRAL = "neutral"
    LONG_REVERSAL = "long_reversal"
    SHORT_REVERSAL = "short_reversal"
    LONG_SUPPORT_BREAK = "long_support_break"
    SHORT_SUPPORT_BREAK = "short_support_break"


class OrderSide(str, Enum):
    """Representa o lado da ordem no corretor."""

    BUY = "buy"
    SELL = "sell"


class MarketStatus(str, Enum):
    """Representa a disponibilidade operacional do mercado."""

    OPEN = "open"
    CLOSED = "closed"
    LOW_LIQUIDITY = "low_liquidity"
    DISCONNECTED = "disconnected"


class OrderStatus(str, Enum):
    """Representa o resultado operacional de uma ordem."""

    EXECUTED = "executed"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    FAILED = "failed"


class ExitReason(str, Enum):
    """Enumera os motivos estruturados de encerramento de posição."""

    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    TRAILING_STOP = "trailing_stop"
    RESISTANCE_LEVEL = "resistance_level"
    SUPPORT_LEVEL = "support_level"
    DAILY_TARGET = "daily_target"
    MARKET_INSTABILITY = "market_instability"
    MANUAL = "manual"
    END_OF_DATA = "end_of_data"


class RiskFilterType(str, Enum):
    """Enumera os filtros de risco aplicados no ciclo."""

    MARKET_CLOSED = "market_closed"
    LOW_LIQUIDITY = "low_liquidity"
    SYMBOL_COOLDOWN = "symbol_cooldown"
    MAX_POSITIONS = "max_positions"
    MAX_SYMBOL_POSITIONS = "max_symbol_positions"
    MAX_DRAWDOWN = "max_drawdown"
    MEMORY_BLOCK = "memory_block"
    PSYCHOLOGY_BLOCK = "psychology_block"
    CONNECTION_UNAVAILABLE = "connection_unavailable"
    SETUP_COOLDOWN = "setup_cooldown"
    ELIGIBILITY_PAUSED = "eligibility_paused"
    # Fase 6 - Autonomia de Produção Controlada
    SESSION_BUDGET = "session_budget"
    CORRELATION_OVEREXPOSURE = "correlation_overexposure"
    PERFORMANCE_DETERIORATION = "performance_deterioration"
    OPERATIONAL_PAUSED = "operational_paused"
    SESSION_CLOSED = "session_closed"
    SPREAD_TOO_HIGH = "spread_too_high"
    SESSION_BLOCKED = "session_blocked"
    ENTRY_TOO_CLOSE_TO_SUPPORT = "entry_too_close_to_support"


@dataclass(frozen=True)
class Candle:
    """Representa um candle normalizado do mercado."""

    timestamp: datetime
    open_price: float
    high_price: float
    low_price: float
    close_price: float
    tick_volume: float


@dataclass(frozen=True)
class TickSnapshot:
    """Representa o tick atual de um ativo."""

    symbol: str
    bid: float
    ask: float
    timestamp: datetime


@dataclass(frozen=True)
class AccountSnapshot:
    """Representa o estado resumido da conta no corretor."""

    balance: float
    equity: float
    profit: float
    margin: float
    free_margin: float
    margin_level: float
    timestamp: datetime


@dataclass(frozen=True)
class PivotLevels:
    """Representa os níveis de pivot calculados para um ativo."""

    pivot: float
    resistance_1: float
    support_1: float
    resistance_2: float
    support_2: float
    high_price: float
    low_price: float


@dataclass(frozen=True)
class VolumeSnapshot:
    """Representa a leitura de volume do candle atual versus histórico."""

    average_volume: float
    current_volume: float
    ratio: float
    spike_detected: bool


@dataclass(frozen=True)
class CandlePattern:
    """Representa um padrão de candle detectado e sua força."""

    name: str
    strength: int


@dataclass(frozen=True)
class StructuralContext:
    """Representa o contexto estrutural de price action em relação aos níveis chave."""

    near_key_level: bool
    rejection_signal: bool
    confirmation_signal: bool
    level_test_count: int
    proximity_score: float


@dataclass(frozen=True)
class RankingContext:
    """Representa o score multidimensional de ranking de um ativo no ciclo."""

    liquidity_score: float
    risk_score: float
    regime_score: float
    structural_score: float
    composite_rank_score: float
    rationale: str


@dataclass(frozen=True)
class AssetClassStrategyProfile:
    """Define as políticas operacionais de entrada, risco e saída para uma classe de ativo."""

    asset_class: AssetClass
    strategy_family: str
    lot_multiplier: float
    stop_loss_multiplier: float
    take_profit_multiplier: float
    min_confidence_threshold: float
    require_volume_spike: bool
    require_structural_rejection: bool
    block_on_neutral_rsi: bool
    neutral_rsi_low: float
    neutral_rsi_high: float
    max_reentry_count: int
    reentry_lot_multiplier: float
    trailing_atr_factor: float

    def as_metadata(self) -> dict[str, Any]:
        """Serializa o perfil da classe para uso em metadados do sinal.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário serializável com as políticas da classe de ativo.
        """

        return {
            "asset_class": self.asset_class.value,
            "strategy_family": self.strategy_family,
            "lot_multiplier": self.lot_multiplier,
            "stop_loss_multiplier": self.stop_loss_multiplier,
            "take_profit_multiplier": self.take_profit_multiplier,
            "min_confidence_threshold": self.min_confidence_threshold,
            "max_reentry_count": self.max_reentry_count,
            "trailing_atr_factor": self.trailing_atr_factor,
        }


@dataclass(frozen=True)
class TechnicalAnalysis:
    """Representa o conjunto consolidado de indicadores técnicos por ativo."""

    symbol: str
    asset_type: AssetType
    trend: str
    market_status: MarketStatus
    current_bid: float
    current_ask: float
    support_level: float
    resistance_level: float
    pivot_levels: PivotLevels | None
    fibonacci_levels: dict[str, float]
    rsi_value: float
    atr_value: float
    volume_snapshot: VolumeSnapshot | None
    whale_detected: bool
    candle_patterns: tuple[CandlePattern, ...] = ()
    ema_fast_atr_distance: float | None = field(default=None, metadata={"doc": "Distância entre EMA curta e longa normalizada pelo ATR."})
    atr_pct: float | None = field(default=None, metadata={"doc": "ATR percentual em relação ao preço médio atual."})
    volume_ratio: float | None = field(default=None, metadata={"doc": "Razão entre volume atual e média recente observada."})
    short_momentum_pct: float | None = field(default=None, metadata={"doc": "Retorno percentual curto dos candles mais recentes."})
    slow_ema_slope: float | None = field(default=None, metadata={"doc": "Inclinação percentual recente da EMA longa."})
    structural_context: StructuralContext | None = field(default=None, metadata={"doc": "Contexto estrutural de price action em relação aos níveis chave."})
    # ── Indicadores multi-timeframe (adicionados na evolução de abril/2026) ──────
    ema200_value: float | None = field(default=None, metadata={"doc": "Valor atual da EMA200 no D1 — filtro direcional absoluto."})
    ema200_direction: str | None = field(default=None, metadata={"doc": "Direção permitida pela EMA200: BUY_ONLY, SELL_ONLY ou None."})
    swing_highs: tuple[float, ...] = field(default=(), metadata={"doc": "Últimos N topo estruturais detectados no H4."})
    swing_lows: tuple[float, ...] = field(default=(), metadata={"doc": "Últimos N fundos estruturais detectados no H4."})
    bollinger_upper: float | None = field(default=None, metadata={"doc": "Banda superior de Bollinger(20,2) no H1."})
    bollinger_lower: float | None = field(default=None, metadata={"doc": "Banda inferior de Bollinger(20,2) no H1."})
    bollinger_mid: float | None = field(default=None, metadata={"doc": "Linha média de Bollinger(20,2) no H1."})
    bollinger_squeeze: bool = field(default=False, metadata={"doc": "True quando o volatilidade comprimida pré-movimento (squeeze)."})
    rsi_divergence: str | None = field(default=None, metadata={"doc": "Divergência RSI vs preço: bullish, bearish ou None."})
    atr_h4: float | None = field(default=None, metadata={"doc": "ATR(14) no H4 — referência de volatilidade para stop sizing."})
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SignalDecision:
    """Representa a saída do pipeline de sinais."""

    symbol: str
    signal: Signal
    reason: str
    confidence: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SymbolConfluenceProfile:
    """Representa um perfil calibrado de pesos e thresholds para um símbolo."""

    symbol: str
    source: str
    threshold_trending: float
    threshold_ranging: float
    threshold_volatile: float
    weights_trending: dict[str, float] = field(default_factory=dict)
    weights_ranging: dict[str, float] = field(default_factory=dict)
    weights_volatile: dict[str, float] = field(default_factory=dict)
    calibration_score: float = 0.0
    metrics: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime | None = None

    def as_metadata(self) -> dict[str, Any]:
        """Serializa o perfil calibrado para uso interno no pipeline de sinais.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário serializável com thresholds e pesos por regime.
        """

        return {
            "source": self.source,
            "thresholds": {
                "trending": self.threshold_trending,
                "ranging": self.threshold_ranging,
                "volatile": self.threshold_volatile,
            },
            "weights_by_regime": {
                "trending": self.weights_trending,
                "ranging": self.weights_ranging,
                "volatile": self.weights_volatile,
            },
            "calibration_score": self.calibration_score,
            "metrics": self.metrics,
            "updated_at": None if self.updated_at is None else self.updated_at.isoformat(),
        }


@dataclass
class StrategyMetrics:
    """Acumula métricas de aplicação por família de estratégia e por ativo."""

    strategy_family: str
    symbol: str
    applied_count: int = 0
    blocked_count: int = 0
    confirmed_count: int = 0

    def record_applied(self) -> None:
        """Incrementa o contador de aplicações."""
        self.applied_count += 1

    def record_blocked(self) -> None:
        """Incrementa o contador de bloqueios."""
        self.blocked_count += 1

    def record_confirmed(self) -> None:
        """Incrementa o contador de confirmações."""
        self.confirmed_count += 1

    def as_snapshot(self) -> dict[str, Any]:
        """Retorna um snapshot serializável das métricas acumuladas.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário com as contagens por categoria.
        """

        return {
            "strategy_family": self.strategy_family,
            "symbol": self.symbol,
            "applied_count": self.applied_count,
            "blocked_count": self.blocked_count,
            "confirmed_count": self.confirmed_count,
        }


@dataclass(frozen=True)
class RuntimeEvent:
    """Representa um evento versionado da trilha de dados do runtime."""

    event_type: str
    event_version: int
    timestamp: datetime
    cycle_id: str | None = None
    symbol: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CalibrationRunRecord:
    """Representa uma rodada persistida de calibração de confluência."""

    run_id: str
    generated_at: datetime
    days: int
    initial_balance: float
    symbols: tuple[str, ...]
    candidate_count: int
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RiskEvaluation:
    """Representa o resultado dos filtros de risco para um ativo."""

    allowed: bool
    reason: str
    active_filters: tuple[RiskFilterType, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SizingResult:
    """Representa o cálculo final de lote antes da execução."""

    lot_size: float
    soros_applied: bool
    capped_by_asset: bool
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OrderRequest:
    """Representa uma ordem preparada para envio ao corretor."""

    symbol: str
    side: OrderSide
    lot_size: float
    price: float
    stop_loss_price: float
    take_profit_price: float
    reason: str
    cycle_id: str
    signal: Signal
    comment: str


@dataclass(frozen=True)
class OrderResult:
    """Representa o resultado do envio de uma ordem."""

    status: OrderStatus
    message: str
    symbol: str
    side: OrderSide
    lot_size: float
    price: float
    stop_loss_price: float
    take_profit_price: float
    reason: str
    cycle_id: str
    order_id: int | None = None
    raw_response: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PositionSnapshot:
    """Representa uma posição aberta normalizada do corretor."""

    ticket: int
    symbol: str
    side: OrderSide
    volume: float
    entry_price: float
    current_price: float
    stop_loss_price: float | None
    take_profit_price: float | None
    profit: float
    open_time: datetime
    comment: str
    magic_number: int | None = None


@dataclass(frozen=True)
class TradeMetric:
    """Representa a métrica persistida de um trade encerrado."""

    symbol: str
    direction: str
    lot_size: float
    entry_price: float
    exit_price: float
    pnl: float
    pnl_pct: float
    duration_minutes: float
    exit_reason: str
    cycle_id: str
    timestamp: datetime
    opened_at: datetime | None = None


@dataclass(frozen=True)
class CycleMetric:
    """Representa a métrica persistida de um ciclo do agente."""

    cycle_id: str
    timestamp: datetime
    analyzed_symbols: int
    attempted_orders: int
    executed_orders: int
    active_filters: dict[str, int]
    module_errors: dict[str, int]


class DataSource(str, Enum):
    """Identifica a origem dos dados operacionais: execução real, replay, hipótese ou legado."""

    LIVE = "live"
    REPLAY = "replay"
    HYPOTHESIS = "hypothesis"
    LEGACY = "legacy"


@dataclass(frozen=True)
class CanonicalDecision:
    """Entidade canônica que representa a decisão tomada pelo pipeline em um ciclo.

    É o ponto de partida da cadeia decision → order → trade.
    """

    decision_id: str
    cycle_id: str
    symbol: str
    data_source: DataSource
    signal: str
    reason: str
    opportunity_score: float
    market_status: str
    strategy_name: str
    decided_at: datetime
    confluence_score: float | None = None
    market_regime: str | None = None
    ranking_position: int | None = None
    rationale: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CanonicalOrder:
    """Entidade canônica que representa a ordem enviada ao corretor.

    Referencia a decisão que a gerou e o ticket MT5 quando executada.
    """

    order_id: str
    decision_id: str | None
    ticket: int | None
    symbol: str
    side: str
    lot_size: float
    requested_price: float
    stop_loss_price: float
    take_profit_price: float
    status: str
    data_source: DataSource
    cycle_id: str
    created_at: datetime


@dataclass(frozen=True)
class CanonicalTrade:
    """Entidade canônica que representa um trade fechado com rastreabilidade completa.

    Liga o ticket MT5 à ordem canônica e à decisão original.
    PnL computado no momento do fechamento a partir do valor reportado pelo corretor.
    """

    trade_id: str
    order_id: str | None
    decision_id: str | None
    ticket: int | None
    symbol: str
    side: str
    lot_size: float
    entry_price: float
    exit_price: float
    pnl: float
    pnl_pct: float
    duration_minutes: float
    exit_reason: str
    data_source: DataSource
    cycle_id: str
    opened_at: datetime
    closed_at: datetime
    notes: str = ""


@dataclass(frozen=True)
class SymbolPnL:
    """PnL consolidado para um único símbolo dentro de um relatório canônico."""

    symbol: str
    total_trades: int
    wins: int
    losses: int
    win_rate_pct: float
    total_pnl: float
    avg_pnl: float


@dataclass(frozen=True)
class PnLReport:
    """Relatório de PnL gerado exclusivamente a partir de entidades canônicas.

    Nunca mistura fontes: data_source determina a origem de todos os trades contados.
    """

    generated_at: datetime
    data_source: DataSource
    period_start: datetime
    period_end: datetime
    total_trades: int
    wins: int
    losses: int
    win_rate_pct: float
    total_pnl: float
    avg_pnl: float
    by_symbol: dict[str, SymbolPnL] = field(default_factory=dict)
    invariant_violations: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ComparativeReport:
    """Comparativo canônico entre live, replay e hipótese para o mesmo período.

    live, replay e hypothesis são relatórios independentes — cada um da sua fonte.
    delta_live_vs_replay_pnl é None quando qualquer lado está vazio.
    """

    generated_at: datetime
    period_start: datetime
    period_end: datetime
    live: PnLReport | None
    replay: PnLReport | None
    hypothesis: PnLReport | None
    delta_live_vs_replay_pnl: float | None
    per_symbol_delta: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class DecisionLabel(str, Enum):
    """Rótulo supervisionado de uma decisão canônica para aprendizado offline."""

    WIN = "win"
    LOSS = "loss"
    BREAKEVEN = "breakeven"
    BLOQUEIO = "bloqueio"
    OPORTUNIDADE_REJEITADA = "oportunidade_rejeitada"


@dataclass(frozen=True)
class DecisionFeatureSnapshot:
    """Vetor de features capturado no momento exato de uma decisão.

    Versiona o schema via schema_version para reproductibilidade offline.
    """

    snapshot_id: str
    decision_id: str
    symbol: str
    cycle_id: str
    schema_version: int
    captured_at: datetime
    rsi_value: float | None
    atr_pct: float | None
    volume_ratio: float | None
    ema_fast_atr_distance: float | None
    slow_ema_slope: float | None
    short_momentum_pct: float | None
    trend: str
    market_regime: str | None
    confluence_score: float | None
    signal: str
    confidence: float
    asset_class: str | None
    strategy_family: str | None
    near_key_level: bool
    rejection_signal: bool
    composite_rank_score: float | None
    extra_features: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LabeledDecision:
    """Decisão canônica rotulada para compor dataset de treinamento."""

    decision_id: str
    label: DecisionLabel
    label_reason: str
    labeled_at: datetime
    snapshot: DecisionFeatureSnapshot | None = None


@dataclass(frozen=True)
class CalibrationRunComparison:
    """Comparativo entre duas rodadas de calibração históricas."""

    run_a: CalibrationRunRecord
    run_b: CalibrationRunRecord
    delta_candidate_count: int
    delta_days: int
    common_symbols: tuple[str, ...]
    only_in_a: tuple[str, ...]
    only_in_b: tuple[str, ...]
    generated_at: datetime
    notes: list[str] = field(default_factory=list)


class ModelArtifactStatus(str, Enum):
    """Status de ciclo de vida de um artefato de modelo ML."""

    SHADOW = "shadow"
    CHALLENGER = "challenger"
    CHAMPION = "champion"
    RETIRED = "retired"


class ModelFamily(str, Enum):
    """Família funcional de um modelo dentro do pipeline de decisão."""

    SIGNAL_FILTER = "signal_filter"
    SCORE_BOOSTER = "score_booster"
    ENTRY_GATE = "entry_gate"


@dataclass(frozen=True)
class WalkForwardMetrics:
    """Métricas de validação de uma janela temporal walk-forward."""

    window_index: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    train_samples: int
    test_samples: int
    accuracy: float
    win_rate_predicted: float
    sharpe_ratio: float | None = None
    max_drawdown_pct: float | None = None
    notes: str = ""


@dataclass(frozen=True)
class ExperimentRecord:
    """Registro de um experimento de treinamento offline versionado."""

    experiment_id: str
    created_at: datetime
    asset_class: str
    model_family: ModelFamily
    n_labeled_decisions: int
    n_walk_forward_windows: int
    walk_forward_metrics: tuple[WalkForwardMetrics, ...]
    mean_accuracy: float
    mean_sharpe: float | None
    mean_max_drawdown_pct: float | None
    artifact_payload: dict[str, Any] = field(default_factory=dict)
    notes: str = ""


@dataclass(frozen=True)
class ModelPromotionManifest:
    """Manifesto formal de promoção de um artefato de modelo ML.

    Guardião: status=CHAMPION exige criteria_met=True.
    Sem manifesto aprovado o modelo fica proibido em runtime.
    """

    manifest_id: str
    experiment_id: str
    model_id: str
    model_family: ModelFamily
    asset_class: str
    status: ModelArtifactStatus
    promoted_at: datetime
    promoted_by: str
    n_labeled_decisions: int
    n_walk_forward_windows: int
    criteria_met: bool
    min_sharpe_oos: float | None = None
    max_drawdown_oos_pct: float | None = None
    champion_sharpe_at_promotion: float | None = None
    criteria_detail: dict[str, Any] = field(default_factory=dict)
    artifact_payload: dict[str, Any] = field(default_factory=dict)
    notes: str = ""


# ---------------------------------------------------------------------------
# Fase 6 — Autonomia de Produção Controlada
# ---------------------------------------------------------------------------


class PauseReason(str, Enum):
    """Motivo estruturado de uma pausa operacional automática."""

    DAILY_LOSS_EXCEEDED = "daily_loss_exceeded"
    CONSECUTIVE_FAILURES = "consecutive_failures"
    PERFORMANCE_DETERIORATION = "performance_deterioration"
    CORRELATION_OVEREXPOSURE = "correlation_overexposure"
    MANUAL = "manual"


class FallbackComponent(str, Enum):
    """Componente que sofreu degradação e ativou política de fallback."""

    MT5 = "mt5"
    TELEGRAM = "telegram"
    AI = "ai"
    FEED = "feed"


@dataclass(frozen=True)
class OperationalPauseRecord:
    """Registro imutável de uma pausa operacional com motivo e rastreabilidade."""

    pause_id: str
    reason: PauseReason
    detail: str
    paused_at: datetime
    auto_resume_after: datetime | None = None
    resumed_at: datetime | None = None
    symbol: str | None = None


@dataclass(frozen=True)
class FallbackEvent:
    """Registro imutável de um evento de degradação de componente."""

    component: FallbackComponent
    consecutive_count: int
    detail: str
    occurred_at: datetime
    is_degraded: bool


@dataclass(frozen=True)
class SessionBudgetSnapshot:
    """Snapshot do orçamento operacional acumulado na sessão corrente."""

    total_executed: int
    by_symbol: dict[str, int]
    by_asset_type: dict[str, int]
    session_date: str
    generated_at: datetime


def signal_to_order_side(signal: Signal) -> OrderSide | None:
    """Converte um sinal final em lado de ordem.

    Parâmetros:
        signal: Sinal final consolidado pelo pipeline.

    Retorno:
        O lado da ordem correspondente ou None para sinal neutro.
    """

    if signal in {Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK}:
        return OrderSide.BUY
    if signal in {Signal.SHORT, Signal.SHORT_REVERSAL, Signal.SHORT_SUPPORT_BREAK}:
        return OrderSide.SELL
    return None
