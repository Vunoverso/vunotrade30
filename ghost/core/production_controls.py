"""Controles de autonomia de produção para o modo operacional controlado (Fase 6).

Cada componente deste módulo é plugável no TradingEngine sem criar um motor de decisão
paralelo. Toda lógica entra como componente auxiliar dentro do pipeline único existente.

Componentes:
- SessionBudgetManager: orçamento acumulado por sessão (dia), por ativo e por classe.
- CorrelationExposureGuard: limite de exposição entre ativos correlacionados.
- PerformanceDeteriorationWatcher: observação de janela deslizante de performance por ativo.
- AutoPauseResumePolicy: pause automático por contexto com auto-resume por tempo.
- FallbackTracker: rastreamento de degradação de componentes externos.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ghost.config import settings as _cfg
from ghost.config.settings import (
    AUTO_PAUSE_CONSECUTIVE_FAILURES,
    AUTO_PAUSE_COOLDOWN_MINUTES,
    AUTO_PAUSE_DAILY_LOSS_THRESHOLD_PCT,
    CORRELATION_EXPOSURE_MAX_SAME_GROUP,
    FALLBACK_AI_MAX_CONSECUTIVE_ERRORS,
    FALLBACK_FEED_STALE_SECONDS,
    FALLBACK_MT5_MAX_CONSECUTIVE_ERRORS,
    FALLBACK_TELEGRAM_MAX_CONSECUTIVE_ERRORS,
    PERFORMANCE_WATCHER_MIN_TRADES_FOR_EVAL,
    PERFORMANCE_WATCHER_MIN_WIN_RATE_PCT,
    PERFORMANCE_WATCHER_WINDOW,
    SESSION_BUDGET_MAX_EXECUTIONS_UNKNOWN,
)
from ghost.core.models import (
    FallbackComponent,
    FallbackEvent,
    OperationalPauseRecord,
    PauseReason,
    SessionBudgetSnapshot,
)

# ---------------------------------------------------------------------------
# SessionBudgetManager
# ---------------------------------------------------------------------------


@dataclass
class SessionBudgetManager:
    """Rastreia execuções da sessão diária por ativo e por classe de ativo.

    Reseta automaticamente ao detectar uma nova data de calendário.
    """

    max_total: int = field(default_factory=lambda: _cfg.SESSION_BUDGET_MAX_EXECUTIONS_TOTAL)
    max_per_symbol: int = field(default_factory=lambda: _cfg.SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL)
    max_by_asset_type: dict[str, int] = field(
        default_factory=lambda: {
            "forex": _cfg.SESSION_BUDGET_MAX_EXECUTIONS_FOREX,
            "crypto": _cfg.SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO,
            "unknown": SESSION_BUDGET_MAX_EXECUTIONS_UNKNOWN,
        }
    )
    _session_date: str = field(default="", init=False, repr=False)
    _total: int = field(default=0, init=False, repr=False)
    _by_symbol: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _by_asset_type: dict[str, int] = field(default_factory=dict, init=False, repr=False)

    def _maybe_reset(self, now: datetime) -> None:
        day_str = now.strftime("%Y-%m-%d")
        if self._session_date != day_str:
            self._session_date = day_str
            self._total = 0
            self._by_symbol = {}
            self._by_asset_type = {}

    def refresh_limits(self) -> None:
        """Atualiza os limites do orçamento a partir da configuração atual.
        Deve ser chamado a cada ciclo do engine para refletir mudanças salvas via dashboard.
        """
        self.max_total = _cfg.SESSION_BUDGET_MAX_EXECUTIONS_TOTAL
        self.max_per_symbol = _cfg.SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL
        self.max_by_asset_type["forex"] = _cfg.SESSION_BUDGET_MAX_EXECUTIONS_FOREX
        self.max_by_asset_type["crypto"] = _cfg.SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO

    def check(self, symbol: str, asset_type: str, now: datetime) -> tuple[bool, str]:
        """Verifica se o símbolo pode ser executado dentro do orçamento da sessão.

        Retorno:
            (bloqueado, motivo) — True quando bloqueado.
        """
        self._maybe_reset(now)
        if self._total >= self.max_total:
            return True, f"orcamento_sessao_total_esgotado ({self.max_total})"
        if self._by_symbol.get(symbol, 0) >= self.max_per_symbol:
            return True, f"orcamento_sessao_{symbol}_esgotado ({self.max_per_symbol})"
        at_key = asset_type.lower()
        asset_limit = self.max_by_asset_type.get(at_key, 0)
        if self._by_asset_type.get(at_key, 0) >= asset_limit:
            return True, f"orcamento_sessao_classe_{at_key}_esgotado ({asset_limit})"
        return False, ""

    def record_execution(self, symbol: str, asset_type: str, now: datetime) -> None:
        """Registra uma execução efetiva na contagem da sessão."""
        self._maybe_reset(now)
        self._total += 1
        self._by_symbol[symbol] = self._by_symbol.get(symbol, 0) + 1
        at_key = asset_type.lower()
        self._by_asset_type[at_key] = self._by_asset_type.get(at_key, 0) + 1

    def snapshot(self, now: datetime) -> SessionBudgetSnapshot:
        """Retorna snapshot serializável do estado atual de orçamento."""
        self._maybe_reset(now)
        return SessionBudgetSnapshot(
            total_executed=self._total,
            by_symbol=dict(self._by_symbol),
            by_asset_type=dict(self._by_asset_type),
            session_date=self._session_date,
            generated_at=now,
        )


# ---------------------------------------------------------------------------
# CorrelationExposureGuard
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CorrelationExposureGuard:
    """Impede sobre-exposição em grupos de ativos correlacionados.

    Exemplo: EURUSD e GBPUSD no mesmo grupo — máximo 2 posições abertas simultâneas.
    """

    groups: tuple[frozenset[str], ...] = field(
        default_factory=lambda: (
            frozenset({"EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"}),
            frozenset({"USDJPY", "USDCAD", "USDCHF"}),
            frozenset({"BTCUSD", "ETHUSD", "BNBUSD", "XRPUSD", "ADAUSD"}),
        )
    )
    max_per_group: int = CORRELATION_EXPOSURE_MAX_SAME_GROUP

    def _find_group(self, symbol: str) -> frozenset[str] | None:
        for group in self.groups:
            if symbol in group:
                return group
        return None

    def check(self, symbol: str, open_positions: list[Any]) -> tuple[bool, str]:
        """Verifica se adicionar o símbolo excederia o limite de correlação.

        Parâmetros:
            symbol: Símbolo pretendido para nova entrada.
            open_positions: Lista de PositionSnapshot com atributo .symbol.

        Retorno:
            (bloqueado, motivo) — True quando bloqueado.
        """
        group = self._find_group(symbol)
        if group is None:
            return False, ""
        count = sum(1 for p in open_positions if hasattr(p, "symbol") and p.symbol in group)
        if count >= self.max_per_group:
            return True, f"exposicao_correlacionada_{symbol}_max_{self.max_per_group}"
        return False, ""


# ---------------------------------------------------------------------------
# PerformanceDeteriorationWatcher
# ---------------------------------------------------------------------------


@dataclass
class PerformanceDeteriorationWatcher:
    """Observa janela deslizante de PnL por ativo e detecta deterioração de performance.

    Critério: win rate abaixo de min_win_rate_pct com ao menos min_trades_for_eval trades.
    """

    window_size: int = PERFORMANCE_WATCHER_WINDOW
    min_win_rate_pct: float = PERFORMANCE_WATCHER_MIN_WIN_RATE_PCT
    min_trades_for_eval: int = PERFORMANCE_WATCHER_MIN_TRADES_FOR_EVAL
    _outcomes: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)

    def record_outcome(self, symbol: str, pnl: float) -> None:
        """Registra o resultado de um trade fechado para o símbolo."""
        if symbol not in self._outcomes:
            self._outcomes[symbol] = deque(maxlen=self.window_size)
        self._outcomes[symbol].append(pnl)

    def is_deteriorating(self, symbol: str) -> tuple[bool, str]:
        """Avalia se o ativo está em deterioração de performance.

        Retorno:
            (deteriorando, motivo) — True quando deteriorando.
        """
        window = list(self._outcomes.get(symbol, []))
        if len(window) < self.min_trades_for_eval:
            return False, ""
        wins = sum(1 for p in window if p > 0)
        win_rate = (wins / len(window)) * 100.0
        if win_rate < self.min_win_rate_pct:
            return True, (
                f"deterioracao_{symbol}_winrate_{win_rate:.0f}pct "
                f"(janela={len(window)},min={self.min_win_rate_pct:.0f}pct)"
            )
        return False, ""

    def window_snapshot(self, symbol: str) -> dict[str, Any]:
        """Retorna snapshot serializável da janela de um símbolo."""
        window = list(self._outcomes.get(symbol, []))
        wins = sum(1 for p in window if p > 0) if window else 0
        return {
            "symbol": symbol,
            "window_size": len(window),
            "wins": wins,
            "losses": len(window) - wins,
            "win_rate_pct": (wins / len(window) * 100.0) if window else 0.0,
            "total_pnl": sum(window),
        }


# ---------------------------------------------------------------------------
# AutoPauseResumePolicy
# ---------------------------------------------------------------------------


@dataclass
class AutoPauseResumePolicy:
    """Gerencia pause automático com auto-resume por tempo ou resolução manual.

    Políticas suportadas:
    - Perda diária acima do limite → pause com auto-resume em cooldown_minutes.
    - Falhas consecutivas → pause com auto-resume.
    - Deterioração de performance → pause com auto-resume.
    - Manual → pause sem auto-resume automático.
    """

    cooldown_minutes: float = AUTO_PAUSE_COOLDOWN_MINUTES
    daily_loss_threshold_pct: float = AUTO_PAUSE_DAILY_LOSS_THRESHOLD_PCT
    consecutive_failures_threshold: int = AUTO_PAUSE_CONSECUTIVE_FAILURES
    _is_paused: bool = field(default=False, init=False, repr=False)
    _pause_reason: PauseReason | None = field(default=None, init=False, repr=False)
    _pause_detail: str = field(default="", init=False, repr=False)
    _paused_at: datetime | None = field(default=None, init=False, repr=False)
    _auto_resume_after: datetime | None = field(default=None, init=False, repr=False)
    _history: list[OperationalPauseRecord] = field(default_factory=list, init=False, repr=False)

    @property
    def is_paused(self) -> bool:
        return self._is_paused

    @property
    def pause_reason(self) -> PauseReason | None:
        return self._pause_reason

    @property
    def history(self) -> list[OperationalPauseRecord]:
        return list(self._history)

    def pause(
        self,
        reason: PauseReason,
        detail: str,
        now: datetime,
        auto_resume_after: datetime | None = None,
        symbol: str | None = None,
    ) -> OperationalPauseRecord:
        """Ativa pausa operacional. Idempotente — ignora se já pausado."""
        if self._is_paused:
            return self._history[-1]
        self._is_paused = True
        self._pause_reason = reason
        self._pause_detail = detail
        self._paused_at = now
        self._auto_resume_after = auto_resume_after
        record = OperationalPauseRecord(
            pause_id=str(uuid.uuid4()),
            reason=reason,
            detail=detail,
            paused_at=now,
            auto_resume_after=auto_resume_after,
            symbol=symbol,
        )
        self._history.append(record)
        return record

    def resume(self, now: datetime | None = None) -> None:
        """Desativa a pausa e atualiza o registro histórico."""
        if not self._is_paused:
            return
        resolved_at = now or datetime.now(tz=UTC)
        if self._history:
            last = self._history[-1]
            self._history[-1] = dataclasses.replace(last, resumed_at=resolved_at)
        self._is_paused = False
        self._pause_reason = None
        self._pause_detail = ""
        self._paused_at = None
        self._auto_resume_after = None

    def check_and_maybe_auto_resume(self, now: datetime) -> bool:
        """Verifica se o tempo de pausa esgotou e auto-resume deve ocorrer.

        Retorno:
            True quando a pausa foi encerrada por auto-resume.
        """
        if not self._is_paused or self._auto_resume_after is None:
            return False
        if now >= self._auto_resume_after:
            self.resume(now)
            return True
        return False

    def evaluate_daily_loss(self, daily_loss_pct: float, now: datetime) -> bool:
        """Avalia se a perda diária excedeu o limite e aciona pausa se necessário.

        Parâmetros:
            daily_loss_pct: Variação percentual do saldo desde o início da sessão
                           (negativo = perda; ex: -5.0 = perda de 5%).

        Retorno:
            True quando pausa foi acionada ou já estava ativa.
        """
        if self._is_paused:
            return True
        if daily_loss_pct <= -abs(self.daily_loss_threshold_pct):
            auto_resume = now + timedelta(minutes=self.cooldown_minutes)
            self.pause(
                reason=PauseReason.DAILY_LOSS_EXCEEDED,
                detail=f"perda_diaria_{daily_loss_pct:.2f}pct (limite={self.daily_loss_threshold_pct:.1f}pct)",
                now=now,
                auto_resume_after=auto_resume,
            )
            return True
        return False

    def evaluate_consecutive_failures(self, count: int, now: datetime) -> bool:
        """Avalia se o número de falhas consecutivas excedeu o limite.

        Retorno:
            True quando pausa foi acionada ou já estava ativa.
        """
        if self._is_paused:
            return True
        if count >= self.consecutive_failures_threshold:
            auto_resume = now + timedelta(minutes=self.cooldown_minutes)
            self.pause(
                reason=PauseReason.CONSECUTIVE_FAILURES,
                detail=f"falhas_consecutivas_{count} (limite={self.consecutive_failures_threshold})",
                now=now,
                auto_resume_after=auto_resume,
            )
            return True
        return False

    def evaluate_performance_deterioration(self, symbol: str, detail: str, now: datetime) -> bool:
        """Aciona pausa por deterioração de performance de um ativo.

        Retorno:
            True quando pausa foi acionada ou já estava ativa.
        """
        if self._is_paused:
            return True
        auto_resume = now + timedelta(minutes=self.cooldown_minutes)
        self.pause(
            reason=PauseReason.PERFORMANCE_DETERIORATION,
            detail=detail,
            now=now,
            auto_resume_after=auto_resume,
            symbol=symbol,
        )
        return True

    def as_snapshot(self) -> dict[str, Any]:
        """Snapshot serializável do estado atual de pausa."""
        return {
            "is_paused": self._is_paused,
            "pause_reason": self._pause_reason.value if self._pause_reason else None,
            "detail": self._pause_detail,
            "paused_at": self._paused_at.isoformat() if self._paused_at else None,
            "auto_resume_after": self._auto_resume_after.isoformat() if self._auto_resume_after else None,
            "total_pauses": len(self._history),
        }


# ---------------------------------------------------------------------------
# FallbackTracker
# ---------------------------------------------------------------------------


@dataclass
class FallbackTracker:
    """Rastreia erros consecutivos de componentes externos para degradação graceful.

    Quando um componente supera o limite de erros consecutivos, é marcado como
    degradado — o engine pode usar isso para tomar ações defensivas sem parar.
    """

    max_consecutive_mt5_errors: int = FALLBACK_MT5_MAX_CONSECUTIVE_ERRORS
    max_consecutive_telegram_errors: int = FALLBACK_TELEGRAM_MAX_CONSECUTIVE_ERRORS
    max_consecutive_ai_errors: int = FALLBACK_AI_MAX_CONSECUTIVE_ERRORS
    feed_stale_seconds: float = FALLBACK_FEED_STALE_SECONDS
    _consecutive_mt5_errors: int = field(default=0, init=False, repr=False)
    _consecutive_telegram_errors: int = field(default=0, init=False, repr=False)
    _consecutive_ai_errors: int = field(default=0, init=False, repr=False)
    _last_feed_ok: dict[str, datetime] = field(default_factory=dict, init=False, repr=False)
    _events: list[FallbackEvent] = field(default_factory=list, init=False, repr=False)

    # --- MT5 ---

    def record_mt5_ok(self) -> None:
        """Registra sucesso de comunicação com o MT5 e zera contador de erros."""
        self._consecutive_mt5_errors = 0

    def record_mt5_error(self, detail: str, now: datetime) -> FallbackEvent:
        """Registra falha de comunicação com o MT5.

        Retorno:
            FallbackEvent com is_degraded=True quando limite é atingido.
        """
        self._consecutive_mt5_errors += 1
        event = FallbackEvent(
            component=FallbackComponent.MT5,
            consecutive_count=self._consecutive_mt5_errors,
            detail=detail,
            occurred_at=now,
            is_degraded=self._consecutive_mt5_errors >= self.max_consecutive_mt5_errors,
        )
        self._events.append(event)
        return event

    @property
    def is_mt5_degraded(self) -> bool:
        return self._consecutive_mt5_errors >= self.max_consecutive_mt5_errors

    # --- Telegram ---

    def record_telegram_ok(self) -> None:
        self._consecutive_telegram_errors = 0

    def record_telegram_error(self, detail: str, now: datetime) -> FallbackEvent:
        self._consecutive_telegram_errors += 1
        event = FallbackEvent(
            component=FallbackComponent.TELEGRAM,
            consecutive_count=self._consecutive_telegram_errors,
            detail=detail,
            occurred_at=now,
            is_degraded=self._consecutive_telegram_errors >= self.max_consecutive_telegram_errors,
        )
        self._events.append(event)
        return event

    @property
    def is_telegram_degraded(self) -> bool:
        return self._consecutive_telegram_errors >= self.max_consecutive_telegram_errors

    # --- IA externa ---

    def record_ai_ok(self) -> None:
        self._consecutive_ai_errors = 0

    def record_ai_error(self, detail: str, now: datetime) -> FallbackEvent:
        self._consecutive_ai_errors += 1
        event = FallbackEvent(
            component=FallbackComponent.AI,
            consecutive_count=self._consecutive_ai_errors,
            detail=detail,
            occurred_at=now,
            is_degraded=self._consecutive_ai_errors >= self.max_consecutive_ai_errors,
        )
        self._events.append(event)
        return event

    @property
    def is_ai_degraded(self) -> bool:
        return self._consecutive_ai_errors >= self.max_consecutive_ai_errors

    # --- Feed ---

    def record_feed_ok(self, symbol: str, now: datetime) -> None:
        """Registra tick/candle recebido com sucesso para o símbolo."""
        self._last_feed_ok[symbol] = now

    def is_feed_stale(self, symbol: str, now: datetime) -> bool:
        """Retorna True se o símbolo não recebeu dados dentro da janela esperada.

        Nota: símbolos nunca rastreados retornam False (não temos base para julgar).
        """
        last = self._last_feed_ok.get(symbol)
        if last is None:
            return False
        return (now - last).total_seconds() > self.feed_stale_seconds

    @property
    def events(self) -> list[FallbackEvent]:
        return list(self._events)

    def as_snapshot(self) -> dict[str, Any]:
        """Snapshot serializável do estado atual de saúde dos componentes."""
        return {
            "mt5": {
                "consecutive_errors": self._consecutive_mt5_errors,
                "is_degraded": self.is_mt5_degraded,
                "max": self.max_consecutive_mt5_errors,
            },
            "telegram": {
                "consecutive_errors": self._consecutive_telegram_errors,
                "is_degraded": self.is_telegram_degraded,
                "max": self.max_consecutive_telegram_errors,
            },
            "ai": {
                "consecutive_errors": self._consecutive_ai_errors,
                "is_degraded": self.is_ai_degraded,
                "max": self.max_consecutive_ai_errors,
            },
            "feed_tracked_symbols": len(self._last_feed_ok),
        }
