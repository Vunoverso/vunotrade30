"""Este módulo implementa a máquina de estados explícita do robô GHOST.

A máquina garante rastreabilidade completa de todas as transições operacionais
e detecta inconsistências de estado entre ciclos, aplicando política formal de
fallback e pausa de elegibilidade por reincidência.

Dependências externas: nenhuma.
Dependências internas: nenhuma.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum


class RobotState(str, Enum):
    """Estados operacionais explícitos do robô GHOST.

    Grafo de transições válidas:
        OBSERVANDO             → AGUARDANDO_CONFIRMACAO, ELEGIVEL, PAUSADO_POR_CONTEXTO
        AGUARDANDO_CONFIRMACAO → OBSERVANDO, ELEGIVEL, PAUSADO_POR_CONTEXTO
        ELEGIVEL               → OBSERVANDO, BLOQUEADO_POR_RISCO, BLOQUEADO_POR_BUDGET, PAUSADO_POR_CONTEXTO
        BLOQUEADO_POR_RISCO    → OBSERVANDO, PAUSADO_POR_CONTEXTO
        BLOQUEADO_POR_BUDGET   → OBSERVANDO, PAUSADO_POR_CONTEXTO
        PAUSADO_POR_CONTEXTO   → OBSERVANDO
    """

    OBSERVANDO = "observando"
    AGUARDANDO_CONFIRMACAO = "aguardando_confirmacao"
    ELEGIVEL = "elegivel"
    PAUSADO_POR_CONTEXTO = "pausado_por_contexto"
    BLOQUEADO_POR_RISCO = "bloqueado_por_risco"
    BLOQUEADO_POR_BUDGET = "bloqueado_por_budget"


VALID_TRANSITIONS: dict[RobotState, frozenset[RobotState]] = {
    RobotState.OBSERVANDO: frozenset({
        RobotState.AGUARDANDO_CONFIRMACAO,
        RobotState.ELEGIVEL,
        RobotState.PAUSADO_POR_CONTEXTO,
    }),
    RobotState.AGUARDANDO_CONFIRMACAO: frozenset({
        RobotState.OBSERVANDO,
        RobotState.ELEGIVEL,
        RobotState.PAUSADO_POR_CONTEXTO,
    }),
    RobotState.ELEGIVEL: frozenset({
        RobotState.OBSERVANDO,
        RobotState.BLOQUEADO_POR_RISCO,
        RobotState.BLOQUEADO_POR_BUDGET,
        RobotState.PAUSADO_POR_CONTEXTO,
    }),
    RobotState.BLOQUEADO_POR_RISCO: frozenset({
        RobotState.OBSERVANDO,
        RobotState.PAUSADO_POR_CONTEXTO,
    }),
    RobotState.BLOQUEADO_POR_BUDGET: frozenset({
        RobotState.OBSERVANDO,
        RobotState.PAUSADO_POR_CONTEXTO,
    }),
    RobotState.PAUSADO_POR_CONTEXTO: frozenset({
        RobotState.OBSERVANDO,
    }),
}


@dataclass(frozen=True)
class StateTransition:
    """Registro imutável de uma transição de estado."""

    from_state: RobotState
    to_state: RobotState
    cycle_id: str
    reason: str
    timestamp: datetime
    symbol: str | None = None
    was_valid: bool = True


@dataclass
class RobotStateMachine:
    """Máquina de estados explícita do robô com política formal de transições.

    Política de inconsistências:
    - Transição inválida: estado forçado para OBSERVANDO + incrementa inconsistency_count.
    - Ao atingir pause_threshold: eligibility_paused = True (execução bloqueada).
    - Resolução via resolve_inconsistency() após reconciliação manual.

    Uso típico por ciclo:
        sm.begin_processing(cycle_id)                   # início do ciclo
        sm.begin_processing(cycle_id, symbol="EURUSD")  # início de cada símbolo
        sm.transition(RobotState.ELEGIVEL, ...)         # candidato em avaliação
        sm.transition(RobotState.BLOQUEADO_POR_RISCO, ...) # risco bloqueou
    """

    current_state: RobotState = field(default=RobotState.OBSERVANDO)
    inconsistency_count: int = field(default=0)
    eligibility_paused: bool = field(default=False)
    pause_threshold: int = field(default=3)
    _history: list[StateTransition] = field(default_factory=list, repr=False)

    def transition(
        self,
        to: RobotState,
        cycle_id: str,
        reason: str,
        symbol: str | None = None,
    ) -> tuple[bool, StateTransition]:
        """Tenta transição para o estado ``to``.

        Retorna ``(True, record)`` quando a transição é válida.
        Retorna ``(False, record)`` quando inválida — estado é forçado para OBSERVANDO
        e inconsistency_count é incrementado. Ao atingir pause_threshold,
        eligibility_paused é marcado como True.
        """
        from_state = self.current_state
        valid = to in VALID_TRANSITIONS.get(from_state, frozenset())

        if valid:
            actual_to = to
        else:
            actual_to = RobotState.OBSERVANDO
            self.inconsistency_count += 1
            if self.inconsistency_count >= self.pause_threshold:
                self.eligibility_paused = True

        record = StateTransition(
            from_state=from_state,
            to_state=actual_to,
            cycle_id=cycle_id,
            reason=reason if valid else f"INVALIDA:{from_state.value}->{to.value}; forcado para observando",
            timestamp=datetime.now(tz=UTC),
            symbol=symbol,
            was_valid=valid,
        )
        self._history.append(record)
        self.current_state = actual_to
        return valid, record

    def begin_processing(self, cycle_id: str, symbol: str | None = None) -> StateTransition:
        """Reset administrativo para OBSERVANDO entre unidades de processamento.

        Não sujeito às regras de transição — é uma operação de limite de ciclo.
        Deve ser chamado no início de cada ciclo e entre símbolos no loop de execução.
        Não incrementa inconsistency_count independente do estado atual.
        """
        record = StateTransition(
            from_state=self.current_state,
            to_state=RobotState.OBSERVANDO,
            cycle_id=cycle_id,
            reason="inicio_processamento",
            timestamp=datetime.now(tz=UTC),
            symbol=symbol,
            was_valid=True,
        )
        self._history.append(record)
        self.current_state = RobotState.OBSERVANDO
        return record

    def resolve_inconsistency(self) -> None:
        """Limpa inconsistência e libera a pausa de elegibilidade após reconciliação."""
        self.inconsistency_count = 0
        self.eligibility_paused = False

    def recent_transitions(self, limit: int = 20) -> list[StateTransition]:
        """Retorna as últimas N transições registradas."""
        return list(self._history[-limit:])

    def as_snapshot(self) -> dict:
        """Snapshot serializável do estado atual e das últimas transições."""
        recent = self.recent_transitions(5)
        return {
            "current_state": self.current_state.value,
            "inconsistency_count": self.inconsistency_count,
            "eligibility_paused": self.eligibility_paused,
            "recent_transitions": [
                {
                    "from": t.from_state.value,
                    "to": t.to_state.value,
                    "symbol": t.symbol,
                    "reason": t.reason,
                    "valid": t.was_valid,
                }
                for t in recent
            ],
        }
