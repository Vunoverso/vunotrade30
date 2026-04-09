"""Este módulo faz filtros de risco e exposição e não calcula indicadores nem envia ordens ao corretor.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ghost.config import settings as _cfg
from ghost.config.settings import (
    JSON_LOGGER_NAME,
    MAX_POSITIONS_PER_SYMBOL,
    MAX_SPREAD_PIPS,
    MIN_ENTRY_SUPPORT_ATR_FACTOR,
    SESSION_BLOCKED_SYMBOLS,
    SYMBOL_COOLDOWN_SECONDS,
)
from ghost.core.models import AccountSnapshot, AssetType, MarketStatus, PositionSnapshot, RiskEvaluation, RiskFilterType, Signal, SignalDecision, TechnicalAnalysis


LOGGER = logging.getLogger(JSON_LOGGER_NAME)


def calculate_daily_drawdown_pct(current_balance: float, session_start_balance: float) -> float:
    """Calcula o drawdown percentual da sessão em relação ao saldo inicial.

    Parâmetros:
        current_balance: Saldo atual da conta.
        session_start_balance: Saldo no início da sessão corrente.

    Retorno:
        O percentual de drawdown da sessão. Valores positivos representam perda acumulada.
    """

    if session_start_balance <= 0:
        return 0.0
    pnl_pct = ((current_balance - session_start_balance) / session_start_balance) * 100.0
    return abs(pnl_pct) if pnl_pct < 0 else 0.0


def is_symbol_in_cooldown(symbol: str, last_entry_by_symbol: dict[str, datetime], now: datetime, cooldown_seconds: int = SYMBOL_COOLDOWN_SECONDS) -> bool:
    """Verifica se um símbolo ainda está dentro da janela de cooldown.

    Parâmetros:
        symbol: Símbolo avaliado.
        last_entry_by_symbol: Mapa de última entrada por símbolo.
        now: Timestamp corrente.
        cooldown_seconds: Janela de cooldown em segundos.

    Retorno:
        True quando ainda não passou o tempo mínimo para nova entrada; False caso contrário.
    """

    last_entry = last_entry_by_symbol.get(symbol)
    if last_entry is None:
        return False
    elapsed_seconds = (now - last_entry).total_seconds()
    return elapsed_seconds < cooldown_seconds


def is_symbol_session_blocked(symbol: str, now: datetime) -> bool:
    """Verifica se o símbolo está bloqueado por horário de baixa liquidez.

    Parâmetros:
        symbol: Símbolo avaliado.
        now: Timestamp corrente em UTC.

    Retorno:
        True quando o símbolo está fora da janela operacional segura.
    """
    blocked_window = SESSION_BLOCKED_SYMBOLS.get(symbol)
    if blocked_window is None:
        return False
    start_utc, end_utc = blocked_window
    return start_utc <= now.hour < end_utc


def is_spread_too_high(technical_analysis: TechnicalAnalysis | None, max_spread_pips: float = MAX_SPREAD_PIPS) -> bool:
    """Verifica se o spread atual excede o máximo permitido.

    Parâmetros:
        technical_analysis: Análise técnica contendo bid/ask atuais.
        max_spread_pips: Spread máximo permitido em pips.

    Retorno:
        True quando spread excede o limite; False caso contrário.
    """
    if technical_analysis is None:
        return False
    spread = abs(technical_analysis.current_ask - technical_analysis.current_bid)
    # Converter spread para pips: forex standard = 0.0001 por pip, JPY = 0.01 por pip
    if "JPY" in technical_analysis.symbol:
        spread_pips = spread / 0.01
    else:
        spread_pips = spread / 0.0001
    return spread_pips > max_spread_pips


def is_entry_too_close_to_support(
    technical_analysis: TechnicalAnalysis | None,
    signal: Signal,
    min_factor: float = MIN_ENTRY_SUPPORT_ATR_FACTOR,
) -> bool:
    """Verifica se o preço de entrada está muito próximo do suporte/resistência.

    Impede entradas onde o stop loss seria acionado imediatamente.

    Parâmetros:
        technical_analysis: Análise técnica com níveis de S/R e ATR.
        signal: Sinal de entrada (LONG → verifica suporte; SHORT → verifica resistência).
        min_factor: Fator mínimo do ATR de distância a respeitar.

    Retorno:
        True quando a distância é insuficiente; False caso contrário.
    """
    if technical_analysis is None or technical_analysis.atr_value <= 0:
        return False
    min_distance = technical_analysis.atr_value * min_factor
    mid_price = (technical_analysis.current_bid + technical_analysis.current_ask) / 2.0

    if signal in (Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK):
        # Para longs, o suporte é o nível de proteção — se já estamos muito perto, SL será atingido rápido
        dist_to_support = abs(mid_price - technical_analysis.support_level)
        return dist_to_support < min_distance
    elif signal in (Signal.SHORT, Signal.SHORT_REVERSAL, Signal.SHORT_SUPPORT_BREAK):
        # Para shorts, a resistência é o nível de proteção
        dist_to_resistance = abs(technical_analysis.resistance_level - mid_price)
        return dist_to_resistance < min_distance
    return False


def should_allow_entry(
    symbol: str,
    market_status: MarketStatus,
    open_positions: list[PositionSnapshot],
    account_snapshot: AccountSnapshot,
    session_start_balance: float,
    last_entry_by_symbol: dict[str, datetime],
    signal_decision: SignalDecision,
    now: datetime,
    asset_type: AssetType | None = None,
    technical_analysis: TechnicalAnalysis | None = None,
) -> RiskEvaluation:
    """Executa os filtros de risco síncronos necessários antes de uma entrada.

    Parâmetros:
        symbol: Símbolo avaliado.
        market_status: Status atual do mercado.
        open_positions: Lista de posições abertas.
        account_snapshot: Snapshot da conta corrente.
        session_start_balance: Saldo no início da sessão.
        last_entry_by_symbol: Timestamps da última entrada por símbolo.
        signal_decision: Decisão do pipeline de sinais.
        now: Horário corrente em UTC.
        technical_analysis: Análise técnica consolidada (spread, S/R, ATR).

    Retorno:
        Um objeto RiskEvaluation indicando se a entrada é permitida.
    """

    active_filters: list[RiskFilterType] = []
    reasons: list[str] = []
    if market_status == MarketStatus.CLOSED:
        active_filters.append(RiskFilterType.MARKET_CLOSED)
        reasons.append("mercado fechado para o símbolo")
    elif market_status == MarketStatus.LOW_LIQUIDITY:
        active_filters.append(RiskFilterType.LOW_LIQUIDITY)
        reasons.append("fora da janela de alta liquidez")
    elif market_status == MarketStatus.DISCONNECTED:
        active_filters.append(RiskFilterType.CONNECTION_UNAVAILABLE)
        reasons.append("terminal MT5 desconectado")

    # Gate: sessão bloqueada por horário para símbolos sensíveis
    if is_symbol_session_blocked(symbol, now):
        active_filters.append(RiskFilterType.SESSION_BLOCKED)
        reasons.append(f"símbolo {symbol} bloqueado por sessão de baixa liquidez")

    # Gate: spread máximo excedido
    if is_spread_too_high(technical_analysis):
        spread_val = 0.0
        if technical_analysis is not None:
            raw = abs(technical_analysis.current_ask - technical_analysis.current_bid)
            spread_val = raw / (0.01 if "JPY" in symbol else 0.0001)
        active_filters.append(RiskFilterType.SPREAD_TOO_HIGH)
        reasons.append(f"spread muito alto ({spread_val:.1f} pips > máximo {MAX_SPREAD_PIPS})")

    # Gate: distância insuficiente entre entrada e suporte/resistência
    if is_entry_too_close_to_support(technical_analysis, signal_decision.signal):
        active_filters.append(RiskFilterType.ENTRY_TOO_CLOSE_TO_SUPPORT)
        reasons.append(f"entrada muito próxima do suporte/resistência (mínimo {MIN_ENTRY_SUPPORT_ATR_FACTOR}×ATR)")

    if is_symbol_in_cooldown(symbol, last_entry_by_symbol, now):
        active_filters.append(RiskFilterType.SYMBOL_COOLDOWN)
        reasons.append("símbolo em cooldown")

    if len(open_positions) >= _cfg.MAX_CONCURRENT_POSITIONS:
        active_filters.append(RiskFilterType.MAX_POSITIONS)
        reasons.append("limite global de posições abertas atingido")

    symbol_positions = [position for position in open_positions if position.symbol == symbol]
    if len(symbol_positions) >= MAX_POSITIONS_PER_SYMBOL:
        active_filters.append(RiskFilterType.MAX_SYMBOL_POSITIONS)
        reasons.append("limite de posições por símbolo atingido")

    drawdown_pct = calculate_daily_drawdown_pct(account_snapshot.balance, session_start_balance)
    if drawdown_pct >= _cfg.MAX_DAILY_LOSS_PCT:
        active_filters.append(RiskFilterType.MAX_DRAWDOWN)
        reasons.append(f"drawdown diário acima de {_cfg.MAX_DAILY_LOSS_PCT:.1f}%")

    if signal_decision.metadata.get("memory_block"):
        active_filters.append(RiskFilterType.MEMORY_BLOCK)
        reasons.append("memória adaptativa bloqueou o ativo")

    if signal_decision.metadata.get("psychology_block"):
        active_filters.append(RiskFilterType.PSYCHOLOGY_BLOCK)
        reasons.append("psicologia operacional bloqueou a entrada")

    allowed = len(active_filters) == 0 and signal_decision.signal != Signal.NEUTRAL
    reason = "entrada liberada" if allowed else "; ".join(reasons) or "sinal neutro"
    return RiskEvaluation(
        allowed=allowed,
        reason=reason,
        active_filters=tuple(active_filters),
        metadata={
            "symbol": symbol,
            "drawdown_pct": round(drawdown_pct, 4),
            "open_positions": len(open_positions),
            "symbol_positions": len(symbol_positions),
        },
    )


@dataclass
class RiskManager:
    """Mantém o estado de cooldown e executa a avaliação de risco da sessão."""

    last_entry_by_symbol: dict[str, datetime] = field(default_factory=dict)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))

    def register_entry(self, symbol: str, now: datetime | None = None) -> None:
        """Registra a entrada bem-sucedida de um símbolo para fins de cooldown.

        Parâmetros:
            symbol: Símbolo executado.
            now: Horário corrente opcional.

        Retorno:
            Nenhum.
        """

        self.last_entry_by_symbol[symbol] = now or datetime.now(tz=UTC)

    def evaluate_entry(
        self,
        symbol: str,
        market_status: MarketStatus,
        open_positions: list[PositionSnapshot],
        account_snapshot: AccountSnapshot,
        session_start_balance: float,
        signal_decision: SignalDecision,
        cycle_id: str,
        now: datetime | None = None,
        asset_type: AssetType | None = None,
        technical_analysis: TechnicalAnalysis | None = None,
    ) -> RiskEvaluation:
        """Executa a avaliação de risco com log estruturado por ciclo.

        Parâmetros:
            symbol: Símbolo avaliado.
            market_status: Status operacional do mercado.
            open_positions: Lista de posições abertas no momento.
            account_snapshot: Snapshot da conta corrente.
            session_start_balance: Saldo no início da sessão.
            signal_decision: Sinal consolidado pelo pipeline.
            cycle_id: Identificador do ciclo corrente.
            now: Horário corrente opcional.
            technical_analysis: Análise técnica consolidada (spread, S/R, ATR).

        Retorno:
            A avaliação final dos filtros de risco.
        """

        evaluation = should_allow_entry(
            symbol=symbol,
            market_status=market_status,
            open_positions=open_positions,
            account_snapshot=account_snapshot,
            session_start_balance=session_start_balance,
            last_entry_by_symbol=self.last_entry_by_symbol,
            signal_decision=signal_decision,
            now=now or datetime.now(tz=UTC),
            asset_type=asset_type,
            technical_analysis=technical_analysis,
        )
        log_level = logging.INFO if evaluation.allowed else logging.WARNING
        self.logger.log(
            log_level,
            "avaliação de risco concluída",
            extra={
                "context": {
                    "symbol": symbol,
                    "cycle_id": cycle_id,
                    "allowed": evaluation.allowed,
                    "reason": evaluation.reason,
                    "filters": [risk_filter.value for risk_filter in evaluation.active_filters],
                }
            },
        )
        return evaluation
