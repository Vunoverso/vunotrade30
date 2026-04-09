"""Este módulo faz score psicológico e bloqueios emocionais e não persiste estado em disco nem calcula indicadores técnicos.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models, ghost.core.signals.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from ghost.config.settings import (
    PSYCHOLOGY_CONSECUTIVE_LOSS_DECAY_HOURS,
    PSYCHOLOGY_DECAY_FACTOR,
    PSYCHOLOGY_DECAY_INTERVAL_SECONDS,
    PSYCHOLOGY_FEAR_LOSSES,
    PSYCHOLOGY_INITIAL_SCORE,
    PSYCHOLOGY_MIN_SCORE_TO_TRADE,
    PSYCHOLOGY_OVERCONFIDENCE_WINS,
    PSYCHOLOGY_SYMBOL_LOSS_DECAY_HOURS,
)
from ghost.core.models import Signal, TechnicalAnalysis
from ghost.core.signals import PsychologyEngineProtocol


class PsychologyStoreProtocol(Protocol):
    """Contrato mínimo do armazenamento de estado psicológico."""

    def load_psychology_state(self) -> dict[str, Any]: ...
    def save_psychology_state(self, payload: dict[str, Any]) -> None: ...


@dataclass
class InMemoryPsychologyStore:
    """Armazenamento em memória para bootstrap e testes do módulo psicológico."""

    payload: dict[str, Any] = field(
        default_factory=lambda: {
            "psychology_score": PSYCHOLOGY_INITIAL_SCORE,
            "last_emotion": "NEUTRAL",
            "consecutive_wins": 0,
            "consecutive_losses": 0,
            "discipline_violations": 0,
            "hesitation_count": 0,
            "emotional_patterns": {"fear": 0, "greed": 0, "regret": 0, "overconfidence": 0},
        }
    )

    def load_psychology_state(self) -> dict[str, Any]:
        return self.payload

    def save_psychology_state(self, payload: dict[str, Any]) -> None:
        self.payload = payload


@dataclass
class TradingPsychologyService(PsychologyEngineProtocol):
    """Gerencia score psicológico, emoções dominantes e bloqueios operacionais."""

    store: PsychologyStoreProtocol = field(default_factory=InMemoryPsychologyStore)

    def allow_entry(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]:
        """Avalia se o estado psicológico permite uma nova entrada.

        Parâmetros:
            symbol: Símbolo em avaliação.
            signal: Sinal final que será executado.
            technical_analysis: Contexto técnico consolidado do ativo.

        Retorno:
            Uma tupla com permissão, motivo e metadados psicológicos.
        """

        self._apply_decay()
        state = self.store.load_psychology_state()
        psychology_score = int(state.get("psychology_score", PSYCHOLOGY_INITIAL_SCORE))
        last_emotion = str(state.get("last_emotion", "NEUTRAL"))
        consecutive_wins = int(state.get("consecutive_wins", 0))

        losses_by_symbol: dict[str, int] = state.get("losses_by_symbol", {})
        symbol_losses = int(losses_by_symbol.get(symbol, 0))
        if symbol_losses >= PSYCHOLOGY_FEAR_LOSSES:
            return False, f"Proteção ativa: {symbol_losses} perdas seguidas em {symbol} — aguardando recuperação antes de entrar.", {"score": psychology_score, "emotion": last_emotion, "symbol_losses": symbol_losses}
        if last_emotion == "OVERCONFIDENCE" and consecutive_wins >= PSYCHOLOGY_OVERCONFIDENCE_WINS + 2:
            return False, f"Excesso de confiança: {consecutive_wins} vitórias seguidas — robô reduzindo risco.", {"score": psychology_score, "emotion": last_emotion}
        if psychology_score < PSYCHOLOGY_MIN_SCORE_TO_TRADE:
            return False, f"Score de confiança muito baixo ({psychology_score}) — sem entradas até recuperar.", {"score": psychology_score, "emotion": last_emotion}
        if technical_analysis.rsi_value < 20 and signal in {Signal.SHORT, Signal.SHORT_REVERSAL, Signal.SHORT_SUPPORT_BREAK}:
            self._increment_emotion("fear")
            return False, "RSI muito baixo — abrir venda agora seria por medo, não por oportunidade.", {"score": psychology_score, "emotion": "FEAR"}
        if technical_analysis.rsi_value > 80 and signal in {Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK}:
            self._increment_emotion("greed")
            return False, "RSI muito alto — abrir compra agora seria por ganância, não por oportunidade.", {"score": psychology_score, "emotion": "GREED"}
        return True, "Condição psicológica adequada para entrar.", {"score": psychology_score, "emotion": last_emotion}

    def register_trade_result(self, symbol: str, pnl: float, reason: str) -> None:
        """Atualiza o estado psicológico após o encerramento de um trade.

        Parâmetros:
            symbol: Símbolo negociado.
            pnl: Resultado financeiro do trade.
            reason: Motivo resumido do fechamento.

        Retorno:
            Nenhum.
        """

        state = self.store.load_psychology_state()
        losses_by_symbol: dict[str, int] = dict(state.get("losses_by_symbol", {}))
        if pnl > 0:
            state["consecutive_wins"] = int(state.get("consecutive_wins", 0)) + 1
            state["consecutive_losses"] = 0
            losses_by_symbol[symbol] = 0
            if state["consecutive_wins"] >= PSYCHOLOGY_OVERCONFIDENCE_WINS:
                state["last_emotion"] = "OVERCONFIDENCE"
                state["emotional_patterns"]["overconfidence"] += 1
        else:
            state["consecutive_losses"] = int(state.get("consecutive_losses", 0)) + 1
            state["consecutive_wins"] = 0
            losses_by_symbol[symbol] = losses_by_symbol.get(symbol, 0) + 1
            if losses_by_symbol[symbol] >= PSYCHOLOGY_FEAR_LOSSES:
                state["last_emotion"] = "FEAR"
                state["emotional_patterns"]["fear"] += 1
            if abs(pnl) > 50:
                state["emotional_patterns"]["regret"] += 1
        if pnl > 50:
            state["emotional_patterns"]["greed"] += 1
        state["losses_by_symbol"] = losses_by_symbol
        state["last_reason"] = reason
        state["psychology_score"] = self._recalculate_score(state)
        self.store.save_psychology_state(state)

    def get_summary(self) -> dict[str, Any]:
        """Retorna um resumo serializável do estado psicológico atual.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário com score, emoção dominante e padrões emocionais.
        """

        return self.store.load_psychology_state()

    def _apply_decay(self) -> None:
        """Aplica decay temporal nos contadores emocionais e de perdas.

        Dispara a cada PSYCHOLOGY_DECAY_INTERVAL_SECONDS. Reduz contadores
        emocionais por PSYCHOLOGY_DECAY_FACTOR e losses_by_symbol/consecutive_losses
        gradualmente, evitando paralisia permanente do robô.
        """
        state = self.store.load_psychology_state()
        now = datetime.now(tz=UTC)
        last_decay_iso = state.get("last_decay_at")
        if last_decay_iso:
            try:
                last_decay = datetime.fromisoformat(last_decay_iso)
            except (ValueError, TypeError):
                last_decay = now
        else:
            # Primeira execução: salvar timestamp e sair para começar a contar
            state["last_decay_at"] = now.isoformat()
            self.store.save_psychology_state(state)
            return

        elapsed_seconds = (now - last_decay).total_seconds()
        if elapsed_seconds < PSYCHOLOGY_DECAY_INTERVAL_SECONDS:
            return

        intervals = int(elapsed_seconds // PSYCHOLOGY_DECAY_INTERVAL_SECONDS)

        # Decay nos contadores emocionais (multiplicativo)
        emotional_patterns = state.get("emotional_patterns", {})
        factor = PSYCHOLOGY_DECAY_FACTOR ** intervals
        for key in emotional_patterns:
            old_val = int(emotional_patterns[key])
            emotional_patterns[key] = max(0, math.floor(old_val * factor))
        state["emotional_patterns"] = emotional_patterns

        # Decay nas losses consecutivas
        decay_consecutive_intervals = int(elapsed_seconds // (PSYCHOLOGY_CONSECUTIVE_LOSS_DECAY_HOURS * 3600))
        if decay_consecutive_intervals > 0:
            old_consecutive = int(state.get("consecutive_losses", 0))
            state["consecutive_losses"] = max(0, old_consecutive - decay_consecutive_intervals)

        # Decay nas losses por símbolo
        decay_symbol_intervals = int(elapsed_seconds // (PSYCHOLOGY_SYMBOL_LOSS_DECAY_HOURS * 3600))
        if decay_symbol_intervals > 0:
            losses_by_symbol: dict[str, int] = state.get("losses_by_symbol", {})
            for sym in losses_by_symbol:
                old_losses = int(losses_by_symbol[sym])
                losses_by_symbol[sym] = max(0, old_losses - decay_symbol_intervals)
            state["losses_by_symbol"] = losses_by_symbol

        # Atualizar emoção se score está se recuperando
        if int(state.get("consecutive_losses", 0)) < PSYCHOLOGY_FEAR_LOSSES:
            if state.get("last_emotion") == "FEAR":
                state["last_emotion"] = "NEUTRAL"

        state["last_decay_at"] = now.isoformat()
        state["psychology_score"] = self._recalculate_score(state)
        self.store.save_psychology_state(state)

    def _increment_emotion(self, emotion_name: str) -> None:
        state = self.store.load_psychology_state()
        state["emotional_patterns"][emotion_name] = int(state["emotional_patterns"].get(emotion_name, 0)) + 1
        state["last_emotion"] = emotion_name.upper()
        state["psychology_score"] = self._recalculate_score(state)
        self.store.save_psychology_state(state)

    @staticmethod
    def _recalculate_score(state: dict[str, Any]) -> int:
        score = PSYCHOLOGY_INITIAL_SCORE
        emotional_patterns = state.get("emotional_patterns", {})
        emotional_total = sum(int(value) for value in emotional_patterns.values())
        # Penalidade logarítmica: cresce rápido no início, desacelera depois
        # 0 emoções → 0 penalty; 10 → 7; 50 → 12; 150 → 15; 500 → 19; 1000+ → 21 max
        if emotional_total > 0:
            score -= min(int(math.log2(emotional_total + 1) * 3), 25)
        consecutive_losses = int(state.get("consecutive_losses", 0))
        score -= min(consecutive_losses * 2, 20)
        score -= min(int(state.get("discipline_violations", 0)) * 5, 15)
        score -= min(int(state.get("hesitation_count", 0)) * 3, 10)
        return max(0, min(100, score))
