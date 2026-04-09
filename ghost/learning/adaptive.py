"""Este módulo faz classificação adaptativa, memória de losses e sizing por ativo e não acessa MT5, disco ou notificações diretamente.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models, ghost.core.signals, ghost.core.sizing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from ghost.config.settings import MEMORY_BLOCK_MIN_LOSSES, MEMORY_DECAY_INTERVAL_HOURS, MEMORY_DECAY_MIN_AGE_HOURS
from ghost.core.models import AssetType, Signal, TechnicalAnalysis
from ghost.core.signals import AdaptiveEngineProtocol
from ghost.core.sizing import AdaptiveSizingProtocol, SizingProfile


@dataclass(frozen=True)
class AdaptiveAssetProfile:
    """Representa a configuração adaptativa principal de um ativo."""

    category: str
    use_soros: bool
    soros_multiplier: float
    max_lot: float
    invert_signals: bool
    reason: str


class AdaptiveMemoryStoreProtocol(Protocol):
    """Contrato mínimo do armazenamento de memória adaptativa."""

    def load_loss_memory(self) -> dict[str, Any]: ...
    def save_loss_memory(self, payload: dict[str, Any]) -> None: ...


@dataclass
class InMemoryAdaptiveStore:
    """Armazena a memória adaptativa em memória para bootstrap e testes."""

    payload: dict[str, Any] = field(default_factory=lambda: {"patterns": {}, "stats": {}})

    def load_loss_memory(self) -> dict[str, Any]:
        return self.payload

    def save_loss_memory(self, payload: dict[str, Any]) -> None:
        self.payload = payload


DEFAULT_ADAPTIVE_PROFILES: dict[str, AdaptiveAssetProfile] = {
    "USDJPY": AdaptiveAssetProfile("LUCRO",       True,  1.5, 2.0, False, "+57K em backtest; manter estratégia com SOROS"),
    "USDCHF": AdaptiveAssetProfile("LUCRO",       True,  1.3, 1.5, False, "ativo com ganho consistente; manter estratégia"),
    "GBPUSD": AdaptiveAssetProfile("LUCRO",       False, 1.0, 1.0, False, "ganho modesto; operar sem SOROS"),
    "EURUSD": AdaptiveAssetProfile("LUCRO",       True,  1.2, 1.2, False, "ativo positivo; manter estratégia com SOROS leve"),
    # CONSERVADOR = opera com lote reduzido mas NAO inverte sinais.
    # Inversão dinâmica ainda acontece via register_trade_outcome (aprendizado real).
    "XAUUSD": AdaptiveAssetProfile("CONSERVADOR", False, 1.0, 0.5, False, "perda histórica removida: sniper mode garante qualidade"),
    "USDCAD": AdaptiveAssetProfile("CONSERVADOR", False, 1.0, 0.7, False, "loss com inversão: sinal direto com lote reduzido"),
    "AUDUSD": AdaptiveAssetProfile("CONSERVADOR", False, 1.0, 0.7, False, "falso rompimento: sniper RSI extremo já filtra entradas"),
    "BTCUSD": AdaptiveAssetProfile("CONSERVADOR", False, 1.0, 0.5, False, "cripto volátil: lote mínimo, sem inversão forçada"),
    "NZDUSD": AdaptiveAssetProfile("NEUTRO",      False, 1.0, 0.5, False, "ativo neutro; operar de forma conservadora"),
}


@dataclass
class AdaptiveLearningService(AdaptiveEngineProtocol, AdaptiveSizingProtocol):
    """Centraliza classificação adaptativa, inversão de sinal e memória de losses."""

    store: AdaptiveMemoryStoreProtocol = field(default_factory=InMemoryAdaptiveStore)

    def get_asset_profile(self, symbol: str) -> AdaptiveAssetProfile:
        """Retorna o perfil adaptativo configurado para um ativo.

        Parâmetros:
            symbol: Símbolo consultado.

        Retorno:
            O perfil adaptativo configurado ou um perfil padrão seguro.
        """

        return DEFAULT_ADAPTIVE_PROFILES.get(
            symbol,
            AdaptiveAssetProfile("DESCONHECIDO", False, 1.0, 0.2, False, "ativo sem histórico adaptativo; usar perfil seguro"),
        )

    def get_sizing_profile(self, symbol: str) -> SizingProfile:
        """Retorna o perfil de sizing compatível com o módulo de lote.

        Parâmetros:
            symbol: Símbolo consultado.

        Retorno:
            Um SizingProfile normalizado para o símbolo.
        """

        profile = self.get_asset_profile(symbol)
        asset_type = self._infer_asset_type(symbol)
        return SizingProfile(
            symbol=symbol,
            asset_type=asset_type,
            use_soros=profile.use_soros,
            soros_multiplier=profile.soros_multiplier,
            max_lot=profile.max_lot,
            category=profile.category,
        )

    def should_block_signal(self, symbol: str, technical_analysis: TechnicalAnalysis) -> tuple[bool, str, dict[str, Any]]:
        """Avalia se a memória de perdas deve bloquear a entrada atual.

        Parâmetros:
            symbol: Símbolo em avaliação.
            technical_analysis: Contexto técnico consolidado do ativo.

        Retorno:
            Uma tupla com decisão de bloqueio, motivo e metadados da memória.
        """

        self._apply_memory_decay()
        memory_payload = self.store.load_loss_memory()
        pattern_signature = self._build_pattern_signature(technical_analysis)
        record = memory_payload.get("patterns", {}).get(pattern_signature)
        if not record:
            return False, "padrão sem histórico ruim conhecido", {}
        loss_count = int(record.get("loss_count", 0))
        if loss_count >= MEMORY_BLOCK_MIN_LOSSES and not record.get("preferred_signal"):
            return True, "memória adaptativa bloqueou padrão com perdas recorrentes", {"pattern_signature": pattern_signature, "loss_count": loss_count}
        return False, "padrão conhecido, mas sem bloqueio obrigatório", {"pattern_signature": pattern_signature, "loss_count": loss_count}

    def adapt_signal(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis) -> tuple[Signal, str, dict[str, Any]]:
        """Adapta o sinal final com base na categoria do ativo e na memória histórica.

        Parâmetros:
            symbol: Símbolo em avaliação.
            signal: Sinal base vindo da análise local.
            technical_analysis: Contexto técnico consolidado do ativo.

        Retorno:
            O sinal adaptado, o motivo da decisão e metadados contextuais.
        """

        profile = self.get_asset_profile(symbol)
        memory_payload = self.store.load_loss_memory()
        pattern_signature = self._build_pattern_signature(technical_analysis)
        preferred_signal = memory_payload.get("patterns", {}).get(pattern_signature, {}).get("preferred_signal")
        if preferred_signal:
            adapted_signal = Signal(preferred_signal)
            return adapted_signal, "sinal invertido pela memória de losses do padrão", {"pattern_signature": pattern_signature, "category": profile.category}
        if profile.invert_signals:
            adapted_signal = self._invert_signal(signal)
            return adapted_signal, profile.reason, {"category": profile.category}
        return signal, profile.reason, {"category": profile.category}

    def register_trade_outcome(self, symbol: str, signal: Signal, technical_analysis: TechnicalAnalysis, pnl: float, reason: str) -> None:
        """Registra o resultado de um trade para aprendizado futuro.

        Parâmetros:
            symbol: Símbolo negociado.
            signal: Sinal que originou o trade.
            technical_analysis: Contexto técnico no momento da entrada.
            pnl: Resultado financeiro do trade.
            reason: Motivo resumido do resultado ou do fechamento.

        Retorno:
            Nenhum.
        """

        if pnl >= 0:
            return
        memory_payload = self.store.load_loss_memory()
        pattern_signature = self._build_pattern_signature(technical_analysis)
        patterns = memory_payload.setdefault("patterns", {})
        record = patterns.setdefault(
            pattern_signature,
            {
                "symbol": symbol,
                "loss_count": 0,
                "pnl_total": 0.0,
                "last_reason": "",
                "last_signal": signal.value,
                "preferred_signal": None,
            },
        )
        record["loss_count"] = int(record.get("loss_count", 0)) + 1
        record["pnl_total"] = float(record.get("pnl_total", 0.0)) + pnl
        record["last_reason"] = reason
        record["last_signal"] = signal.value
        record["last_updated_at"] = datetime.now(tz=UTC).isoformat()
        if record["loss_count"] >= 3:
            record["preferred_signal"] = self._invert_signal(signal).value
        self.store.save_loss_memory(memory_payload)

    def _apply_memory_decay(self) -> None:
        """Aplica decay temporal nos padrões de perda da memória adaptativa.

        Para cada padrão com last_updated_at mais antigo que MEMORY_DECAY_MIN_AGE_HOURS,
        reduz loss_count em 1 a cada MEMORY_DECAY_INTERVAL_HOURS. Remove padrões
        com loss_count <= 0 e reseta preferred_signal quando loss_count < 3.
        Evita bloqueio permanente de setups válidos.
        """
        memory_payload = self.store.load_loss_memory()
        patterns: dict[str, Any] = memory_payload.get("patterns", {})
        if not patterns:
            return

        now = datetime.now(tz=UTC)
        changed = False
        keys_to_remove: list[str] = []

        for key, record in patterns.items():
            last_updated_iso = record.get("last_updated_at")
            if not last_updated_iso:
                # Padrão antigo sem timestamp: adicionar timestamp atual para começar a contar
                record["last_updated_at"] = now.isoformat()
                changed = True
                continue

            try:
                last_updated = datetime.fromisoformat(last_updated_iso)
            except (ValueError, TypeError):
                record["last_updated_at"] = now.isoformat()
                changed = True
                continue

            hours_since_update = (now - last_updated).total_seconds() / 3600.0
            if hours_since_update < MEMORY_DECAY_MIN_AGE_HOURS:
                continue

            decay_intervals = int((hours_since_update - MEMORY_DECAY_MIN_AGE_HOURS) // MEMORY_DECAY_INTERVAL_HOURS)
            if decay_intervals <= 0:
                continue

            old_loss_count = int(record.get("loss_count", 0))
            new_loss_count = max(0, old_loss_count - decay_intervals)
            if new_loss_count != old_loss_count:
                record["loss_count"] = new_loss_count
                record["last_updated_at"] = now.isoformat()
                changed = True

                # Desbloquear se loss_count caiu abaixo do threshold
                if new_loss_count < 3:
                    record["preferred_signal"] = None

                if new_loss_count <= 0:
                    keys_to_remove.append(key)

        for key in keys_to_remove:
            del patterns[key]
            changed = True

        if changed:
            memory_payload["patterns"] = patterns
            self.store.save_loss_memory(memory_payload)

    def generate_report(self) -> dict[str, Any]:
        """Gera um relatório simples da memória adaptativa carregada.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário com perfis e padrões registrados.
        """

        memory_payload = self.store.load_loss_memory()
        return {
            "profiles": {symbol: profile.category for symbol, profile in DEFAULT_ADAPTIVE_PROFILES.items()},
            "patterns": memory_payload.get("patterns", {}),
        }

    @staticmethod
    def _infer_asset_type(symbol: str) -> AssetType:
        if symbol.startswith(("BTC", "ETH", "BNB", "XRP", "ADA")):
            return AssetType.CRYPTO
        return AssetType.FOREX

    @staticmethod
    def _build_pattern_signature(technical_analysis: TechnicalAnalysis) -> str:
        """Constrói uma assinatura granular do contexto de entrada.

        Inclui regime de RSI em bandas (oversold/neutral/overbought), direção EMA200
        e tendência para que o bloqueio adaptativo seja cirúrgio:
        bloqueia SÓ quando esse contexto específico historicamente perdeu,
        não todo sinal BEAR do ativo.
        """
        pattern_names = sorted(pattern.name for pattern in technical_analysis.candle_patterns)
        volume_flag = "volume_spike" if technical_analysis.volume_snapshot and technical_analysis.volume_snapshot.spike_detected else "volume_normal"
        # RSI em bandas: oversold (<30) / neutral (30-70) / overbought (>70)
        rsi = technical_analysis.rsi_value
        rsi_band = "oversold" if rsi < 30.0 else ("overbought" if rsi > 70.0 else "neutral")
        ema200 = technical_analysis.ema200_direction or "unknown"
        return ":".join(
            [
                technical_analysis.symbol,
                technical_analysis.trend,
                rsi_band,
                ema200,
                volume_flag,
                "whale" if technical_analysis.whale_detected else "normal",
                ",".join(pattern_names) or "no_pattern",
            ]
        )

    @staticmethod
    def _invert_signal(signal: Signal) -> Signal:
        mapping = {
            Signal.LONG: Signal.SHORT,
            Signal.SHORT: Signal.LONG,
            Signal.LONG_REVERSAL: Signal.SHORT_REVERSAL,
            Signal.SHORT_REVERSAL: Signal.LONG_REVERSAL,
            Signal.LONG_SUPPORT_BREAK: Signal.SHORT_SUPPORT_BREAK,
            Signal.SHORT_SUPPORT_BREAK: Signal.LONG_SUPPORT_BREAK,
        }
        return mapping.get(signal, signal)
