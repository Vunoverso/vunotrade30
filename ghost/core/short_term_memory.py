"""Este módulo implementa a memória curta por símbolo e por setup dentro do ciclo.

Gerencia cooldowns por setup (mais granular que cooldown por símbolo) e detecta
padrões de falhas consecutivas para aplicar cooldown estendido.

Hierarquia de cooldown após Fase 1:
    1. Cooldown por símbolo: qualquer sinal no símbolo (RiskManager, 5 min, existente).
    2. Cooldown por setup: mesmo setup (strategy_name + direção) no símbolo (este módulo, 10 min).
    3. Cooldown estendido: N falhas consecutivas no mesmo setup (este módulo, 30 min).

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from ghost.config.settings import (
    SETUP_COOLDOWN_SECONDS,
    SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK,
    SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS,
    SHORT_TERM_MEMORY_MAX_ENTRIES_PER_SETUP,
)
from ghost.core.models import Signal


def make_setup_key(strategy_name: str, signal: Signal) -> str:
    """Cria a chave que identifica um setup: strategy_name + direção do sinal.

    Long signals (LONG, LONG_REVERSAL, LONG_SUPPORT_BREAK) → direction = "long".
    Short signals e demais → direction = "short".
    """
    long_signals = {Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK}
    direction = "long" if signal in long_signals else "short"
    return f"{strategy_name}:{direction}"


@dataclass(frozen=True)
class SetupOutcome:
    """Registro imutável de um resultado de setup dentro da memória curta."""

    symbol: str
    setup_key: str
    outcome: str  # "executed" | "order_failed" | "risk_blocked" | "budget_blocked" | "setup_cooldown"
    cycle_id: str
    timestamp: datetime


@dataclass
class ShortTermMemory:
    """Memória curta por símbolo e por setup para controle de cooldown e padrões de falha.

    Gerencia dois tipos de bloqueio:
    1. Cooldown padrão: após execução bem-sucedida, o mesmo setup aguarda SETUP_COOLDOWN_SECONDS.
    2. Cooldown estendido: após SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK falhas consecutivas,
       aplica SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS de espera.
    """

    _entries: dict[str, list[SetupOutcome]] = field(default_factory=dict)
    _max_per_setup: int = field(default=SHORT_TERM_MEMORY_MAX_ENTRIES_PER_SETUP)
    _consecutive_failure_block: int = field(default=SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK)
    _setup_cooldown_seconds: int = field(default=SETUP_COOLDOWN_SECONDS)
    _extended_cooldown_seconds: int = field(default=SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS)

    def record_outcome(
        self,
        symbol: str,
        setup_key: str,
        outcome: str,
        cycle_id: str,
        now: datetime | None = None,
    ) -> None:
        """Registra o resultado de um setup. Mantém no máximo _max_per_setup entradas por chave."""
        key = f"{symbol}:{setup_key}"
        entries = self._entries.setdefault(key, [])
        entries.append(
            SetupOutcome(
                symbol=symbol,
                setup_key=setup_key,
                outcome=outcome,
                cycle_id=cycle_id,
                timestamp=now or datetime.now(tz=UTC),
            )
        )
        if len(entries) > self._max_per_setup:
            self._entries[key] = entries[-self._max_per_setup :]

    def is_setup_blocked(
        self,
        symbol: str,
        setup_key: str,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        """Verifica se o setup está bloqueado por cooldown ou por falhas consecutivas.

        Retorna ``(True, reason)`` se bloqueado; ``(False, "")`` caso contrário.

        Ordem de verificação:
        1. Falhas consecutivas → cooldown estendido (prioridade mais alta).
        2. Última execução dentro da janela de cooldown padrão.
        """
        _now = now or datetime.now(tz=UTC)
        key = f"{symbol}:{setup_key}"
        entries = self._entries.get(key, [])
        if not entries:
            return False, ""

        # Regra 1: falhas consecutivas → cooldown estendido
        consecutive = self._count_consecutive_failures(entries)
        if consecutive >= self._consecutive_failure_block:
            last = entries[-1]
            elapsed = (_now - last.timestamp).total_seconds()
            if elapsed < self._extended_cooldown_seconds:
                remaining = int(self._extended_cooldown_seconds - elapsed)
                return (
                    True,
                    f"setup {setup_key} em cooldown estendido — {consecutive} falhas consecutivas; restam {remaining}s",
                )

        # Regra 2: cooldown padrão após execução bem-sucedida
        last_executed = next(
            (e for e in reversed(entries) if e.outcome == "executed"),
            None,
        )
        if last_executed is not None:
            elapsed = (_now - last_executed.timestamp).total_seconds()
            if elapsed < self._setup_cooldown_seconds:
                remaining = int(self._setup_cooldown_seconds - elapsed)
                return True, f"setup {setup_key} em cooldown ({remaining}s restantes)"

        return False, ""

    def _count_consecutive_failures(self, entries: list[SetupOutcome]) -> int:
        count = 0
        for entry in reversed(entries):
            if entry.outcome in ("order_failed", "risk_blocked"):
                count += 1
            else:
                break
        return count

    def get_recent_outcomes(self, symbol: str, setup_key: str, limit: int = 5) -> list[SetupOutcome]:
        """Retorna os últimos N resultados de um setup específico."""
        key = f"{symbol}:{setup_key}"
        return list(self._entries.get(key, [])[-limit:])

    def as_snapshot(self) -> dict:
        """Snapshot serializável do estado da memória curta."""
        return {
            key: {
                "total_entries": len(entries),
                "last_outcome": entries[-1].outcome if entries else None,
                "last_timestamp": entries[-1].timestamp.isoformat() if entries else None,
                "consecutive_failures": self._count_consecutive_failures(entries),
            }
            for key, entries in self._entries.items()
            if entries
        }

    def reset(self) -> None:
        """Limpa toda a memória curta (usar no início de nova sessão)."""
        self._entries.clear()
