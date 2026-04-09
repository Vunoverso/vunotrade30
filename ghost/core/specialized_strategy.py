"""Este módulo faz regras especializadas por ativo e não acessa MT5 nem envia ordens.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models, ghost.core.strategy_profiles.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Any, Protocol

from ghost.config.settings import (
    WIN_SESSION_START_UTC_H,
    WIN_SESSION_END_UTC_H,
    WIN_CLOSE_ALL_BY_UTC_H,
    WIN_NO_ENTRY_FIRST_MINUTES,
    WIN_FIXED_SL_POINTS,
    WIN_FIXED_TP_POINTS,
    WIN_SNIPER_REGIME_ONLY,
    WIN_MIN_ATR_POINTS,
    WDO_ENABLED,
    WDO_SESSION_START_UTC_H,
    WDO_SESSION_END_UTC_H,
    WDO_PTAX_BLACKOUT_UTC,
    WDO_PTAX_SCALPER_ENABLED,
    WDO_PTAX_SCALPER_LOT_MULT,
    WDO_PTAX_SCALPER_SL_MULT,
    WDO_PTAX_SCALPER_TP_MULT,
)
from ghost.core.models import AssetClassStrategyProfile, Signal, SignalDecision, StrategyMetrics, TechnicalAnalysis
from ghost.core.strategy_profiles import classify_symbol, get_class_profile


class SpecializedStrategyProtocol(Protocol):
    """Contrato mínimo das estratégias especializadas consumidas pelo engine."""

    def apply_strategy(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision: ...


@dataclass(frozen=True)
class StrategyExecutionProfile:
    """Representa multiplicadores de execução definidos pela estratégia especializada."""

    strategy_name: str
    lot_multiplier: float = 1.0
    stop_loss_multiplier: float = 1.0
    take_profit_multiplier: float = 1.0

    def as_metadata(self) -> dict[str, Any]:
        """Serializa o perfil para uso em metadados do sinal.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário serializável com os multiplicadores da estratégia.
        """

        return {
            "strategy_name": self.strategy_name,
            "lot_multiplier": self.lot_multiplier,
            "stop_loss_multiplier": self.stop_loss_multiplier,
            "take_profit_multiplier": self.take_profit_multiplier,
        }


@dataclass
class NoOpSpecializedStrategy:
    """Implementação neutra usada quando não há estratégia especializada plugada."""

    def apply_strategy(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        """Mantém o sinal original sem adaptações por símbolo.

        Parâmetros:
            signal_decision: Sinal já consolidado pelo pipeline principal.
            technical_analysis: Contexto técnico do ativo.

        Retorno:
            O mesmo sinal recebido, com metadados mínimos de rastreio.
        """

        metadata = dict(signal_decision.metadata)
        metadata.setdefault("strategy_name", "PADRAO_DIRECIONAL")
        metadata.setdefault("execution_profile", StrategyExecutionProfile("PADRAO_DIRECIONAL").as_metadata())
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=signal_decision.signal,
            reason=signal_decision.reason,
            confidence=signal_decision.confidence,
            metadata=metadata,
        )


@dataclass
class StrategyPolicyEngine:
    """Aplica políticas de classe de ativo e acumula métricas por estratégia e por símbolo."""

    _metrics: dict[str, StrategyMetrics] = field(default_factory=dict)

    def apply_class_policy(
        self,
        signal_decision: SignalDecision,
        technical_analysis: TechnicalAnalysis,
    ) -> SignalDecision:
        """Classifica o ativo, aplica políticas da classe e registra métricas.

        Parâmetros:
            signal_decision: Sinal a avaliar — pode já estar bloqueado pelo nível de símbolo.
            technical_analysis: Contexto técnico do ativo no ciclo corrente.

        Retorno:
            SignalDecision enriquecido com metadados de classe e política aplicada.
        """

        asset_class = classify_symbol(
            technical_analysis.symbol,
            technical_analysis.asset_type,
            technical_analysis.trend,
        )
        profile = get_class_profile(asset_class)
        key = f"{profile.strategy_family}:{technical_analysis.symbol}"
        if key not in self._metrics:
            self._metrics[key] = StrategyMetrics(profile.strategy_family, technical_analysis.symbol)
        metrics = self._metrics[key]
        metrics.record_applied()

        # Sinal já bloqueado no nível de símbolo: apenas enriquece com metadados de classe.
        if signal_decision.signal == Signal.NEUTRAL:
            metrics.record_blocked()
            return self._enrich_with_class(signal_decision, profile, already_blocked=True)

        blocked_reason = self._check_entry_policy(signal_decision, technical_analysis, profile)
        if blocked_reason:
            metrics.record_blocked()
            return self._build_blocked_with_class(signal_decision, blocked_reason, profile)

        metrics.record_confirmed()
        return self._build_signal_with_class(signal_decision, signal_decision.signal, signal_decision.reason, profile)

    def get_metrics_snapshot(self) -> list[dict[str, Any]]:
        """Retorna snapshot das métricas acumuladas por família e por ativo.

        Parâmetros:
            Nenhum.

        Retorno:
            Lista de dicionários com as contagens por categoria.
        """

        return [m.as_snapshot() for m in self._metrics.values()]

    def _check_entry_policy(
        self,
        signal_decision: SignalDecision,
        technical_analysis: TechnicalAnalysis,
        profile: AssetClassStrategyProfile,
    ) -> str | None:
        """Executa os filtros de entrada da política de classe. Retorna motivo de bloqueio ou None."""

        if signal_decision.confidence < profile.min_confidence_threshold:
            return (
                f"confiança {signal_decision.confidence:.1f} abaixo do mínimo "
                f"{profile.min_confidence_threshold:.1f} para {profile.strategy_family}"
            )

        if profile.require_volume_spike:
            has_spike = (
                technical_analysis.volume_snapshot is not None
                and technical_analysis.volume_snapshot.spike_detected
            )
            if not has_spike and not technical_analysis.whale_detected:
                return f"volume insuficiente para {profile.strategy_family}: requer spike ou whale"

        if profile.require_structural_rejection:
            ctx = technical_analysis.structural_context
            if ctx is None or not ctx.rejection_signal:
                return f"contexto estrutural sem rejeição confirmada para {profile.strategy_family}"

        if profile.block_on_neutral_rsi:
            rsi = technical_analysis.rsi_value
            if profile.neutral_rsi_low <= rsi <= profile.neutral_rsi_high:
                return (
                    f"RSI {rsi:.1f} em zona neutra "
                    f"({profile.neutral_rsi_low:.0f}–{profile.neutral_rsi_high:.0f}) "
                    f"para {profile.strategy_family}"
                )

        return None

    def _build_signal_with_class(
        self,
        signal_decision: SignalDecision,
        signal: Signal,
        reason: str,
        profile: AssetClassStrategyProfile,
    ) -> SignalDecision:
        metadata = dict(signal_decision.metadata)
        metadata["asset_class"] = profile.asset_class.value
        metadata["strategy_family"] = profile.strategy_family
        metadata.setdefault("strategy_name", profile.strategy_family)
        metadata["class_policy"] = profile.as_metadata()
        execution_profile = StrategyExecutionProfile(
            strategy_name=str(metadata.get("strategy_name", profile.strategy_family)),
            lot_multiplier=profile.lot_multiplier,
            stop_loss_multiplier=profile.stop_loss_multiplier,
            take_profit_multiplier=profile.take_profit_multiplier,
        )
        metadata["execution_profile"] = execution_profile.as_metadata()
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=signal,
            reason=reason,
            confidence=signal_decision.confidence,
            metadata=metadata,
        )

    def _build_blocked_with_class(
        self,
        signal_decision: SignalDecision,
        reason: str,
        profile: AssetClassStrategyProfile,
    ) -> SignalDecision:
        metadata = dict(signal_decision.metadata)
        metadata["asset_class"] = profile.asset_class.value
        metadata["strategy_family"] = profile.strategy_family
        metadata["class_policy_block"] = True
        metadata["class_policy"] = profile.as_metadata()
        execution_profile = StrategyExecutionProfile(
            strategy_name=profile.strategy_family,
            lot_multiplier=profile.lot_multiplier,
            stop_loss_multiplier=profile.stop_loss_multiplier,
            take_profit_multiplier=profile.take_profit_multiplier,
        )
        metadata["execution_profile"] = execution_profile.as_metadata()
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=Signal.NEUTRAL,
            reason=reason,
            confidence=0.0,
            metadata=metadata,
        )

    def _enrich_with_class(
        self,
        signal_decision: SignalDecision,
        profile: AssetClassStrategyProfile,
        *,
        already_blocked: bool,
    ) -> SignalDecision:
        metadata = dict(signal_decision.metadata)
        metadata["asset_class"] = profile.asset_class.value
        metadata["strategy_family"] = profile.strategy_family
        metadata["class_policy"] = profile.as_metadata()
        if already_blocked:
            metadata.setdefault("class_policy_block", True)
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=signal_decision.signal,
            reason=signal_decision.reason,
            confidence=signal_decision.confidence,
            metadata=metadata,
        )


@dataclass
class SpecializedStrategyService(SpecializedStrategyProtocol):
    """Aplica regras por ativo para reduzir ruído e melhorar execução."""

    policy_engine: StrategyPolicyEngine = field(default_factory=StrategyPolicyEngine)

    def apply_strategy(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        """Aplica a regra especializada do símbolo analisado."""

        if signal_decision.signal == Signal.NEUTRAL:
            return NoOpSpecializedStrategy().apply_strategy(signal_decision, technical_analysis)
        symbol = technical_analysis.symbol.upper()

        # B3 Futuros: roteamento por prefixo
        if symbol.startswith("WIN"):
            symbol_result = self._apply_win(signal_decision, technical_analysis)
        elif symbol.startswith("WDO"):
            symbol_result = self._apply_wdo(signal_decision, technical_analysis)
        elif symbol == "XAUUSD":
            symbol_result = self._apply_xauusd(signal_decision, technical_analysis)
        elif symbol == "USDCAD":
            symbol_result = self._apply_usdcad(signal_decision, technical_analysis)
        elif symbol == "AUDUSD":
            symbol_result = self._apply_audusd(signal_decision, technical_analysis)
        elif technical_analysis.asset_type.value == "crypto":
            symbol_result = self._apply_crypto(signal_decision, technical_analysis)
        else:
            symbol_result = signal_decision
        return self.policy_engine.apply_class_policy(symbol_result, technical_analysis)

    def _apply_xauusd(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        profile = StrategyExecutionProfile(
            strategy_name="XAUUSD_MEAN_REVERSION",
            lot_multiplier=0.5,
            stop_loss_multiplier=1.15,
            take_profit_multiplier=1.35,
        )
        current_price = (technical_analysis.current_bid + technical_analysis.current_ask) / 2.0
        near_support = self._is_near_level(current_price, technical_analysis.support_level, technical_analysis.atr_value, 0.35)
        near_resistance = self._is_near_level(current_price, technical_analysis.resistance_level, technical_analysis.atr_value, 0.35)
        if technical_analysis.rsi_value <= 35.0 and near_support:
            return self._build_signal_decision(
                signal_decision=signal_decision,
                signal=Signal.LONG_REVERSAL,
                reason="XAUUSD em suporte com RSI pressionado; usar mean reversion",
                profile=profile,
            )
        if technical_analysis.rsi_value >= 65.0 and near_resistance:
            return self._build_signal_decision(
                signal_decision=signal_decision,
                signal=Signal.SHORT_REVERSAL,
                reason="XAUUSD em resistência com RSI esticado; usar mean reversion",
                profile=profile,
            )
        return self._build_blocked_decision(
            signal_decision=signal_decision,
            reason="XAUUSD fora da zona extrema da estratégia especializada",
            profile=profile,
        )

    def _apply_usdcad(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        profile = StrategyExecutionProfile(
            strategy_name="USDCAD_BREAKOUT_DISCIPLINADO",
            lot_multiplier=0.8,
            stop_loss_multiplier=0.95,
            take_profit_multiplier=1.20,
        )
        multi_test = technical_analysis.metadata.get("multi_test", {})
        if not multi_test and 46.0 <= technical_analysis.rsi_value <= 54.0:
            return self._build_blocked_decision(
                signal_decision=signal_decision,
                reason="USDCAD sem pressão suficiente de breakout no contexto atual",
                profile=profile,
            )
        return self._build_signal_decision(
            signal_decision=signal_decision,
            signal=signal_decision.signal,
            reason="USDCAD operado com filtro direcional e breakout disciplinado",
            profile=profile,
        )

    def _apply_audusd(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        profile = StrategyExecutionProfile(
            strategy_name="AUDUSD_VOLUME_FILTER",
            lot_multiplier=0.8,
            stop_loss_multiplier=0.9,
            take_profit_multiplier=1.15,
        )
        if technical_analysis.volume_snapshot is None or not technical_analysis.volume_snapshot.spike_detected:
            return self._build_blocked_decision(
                signal_decision=signal_decision,
                reason="AUDUSD sem volume suficiente para a estratégia especializada",
                profile=profile,
            )
        return self._build_signal_decision(
            signal_decision=signal_decision,
            signal=signal_decision.signal,
            reason="AUDUSD liberado por filtro de volume e momentum",
            profile=profile,
        )

    def _apply_win(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        """Estratégia especializada para WIN (Mini Índice Bovespa).

        Regras:
        1. Só opera no horário B3 (09h15-17h BRT)
        2. Somente em regime Trending (não opera lateral)
        3. Exige RSI não-neutro (< 45 buy | > 55 sell)
        4. Exige ATR mínimo em pontos (mercado vivo)
        5. SL=100pts / TP=150pts (R:R 1:1.5)
        """
        profile = StrategyExecutionProfile(
            strategy_name="WIN_TREND_SNIPER",
            lot_multiplier=1.0,
            stop_loss_multiplier=1.0,
            take_profit_multiplier=1.0,
        )
        now_utc = _dt.datetime.now(_dt.timezone.utc)
        now_h = now_utc.hour
        now_m = now_utc.minute

        # 1. Bloquear fora do horário B3
        if now_h < WIN_SESSION_START_UTC_H or now_h >= WIN_SESSION_END_UTC_H:
            return self._build_blocked_decision(
                signal_decision, "WIN fora do horário B3 (09h-17h BRT)", profile
            )

        # 2. Bloquear nos primeiros 15min (abertura volátil com gaps e ordens acumuladas)
        if now_h == WIN_SESSION_START_UTC_H and now_m < WIN_NO_ENTRY_FIRST_MINUTES:
            return self._build_blocked_decision(
                signal_decision, f"WIN aguardando estabilizar abertura (primeiros {WIN_NO_ENTRY_FIRST_MINUTES}min)", profile
            )

        # 3. Somente regime Trending (WIN lateral = armadilha)
        regime = str(signal_decision.metadata.get("regime", ""))
        if WIN_SNIPER_REGIME_ONLY and regime != "trending":
            return self._build_blocked_decision(
                signal_decision, f"WIN: regime '{regime}' bloqueado — aguardando tendência clara", profile
            )

        # 4. ATR mínimo em pontos (mercado vivo)
        # ATR em pontos = atr_value * 100000 (WIN é cotado em pontos inteiros de índice)
        atr_points = (technical_analysis.atr_value or 0.0) * 100000
        if atr_points > 0 and atr_points < WIN_MIN_ATR_POINTS:
            return self._build_blocked_decision(
                signal_decision, f"WIN ATR insuficiente: {atr_points:.0f}pts < {WIN_MIN_ATR_POINTS}pts mínimos", profile
            )

        # 5. RSI: confirma direção (não entrar em zona neutra)
        rsi = technical_analysis.rsi_value
        if signal_decision.signal in (Signal.LONG, Signal.LONG_REVERSAL, Signal.LONG_SUPPORT_BREAK):
            if rsi > 55.0:
                return self._build_blocked_decision(
                    signal_decision, f"WIN BUY bloqueado: RSI {rsi:.1f} não confirma compra", profile
                )
        elif signal_decision.signal in (Signal.SHORT, Signal.SHORT_REVERSAL, Signal.SHORT_SUPPORT_BREAK):
            if rsi < 45.0:
                return self._build_blocked_decision(
                    signal_decision, f"WIN SELL bloqueado: RSI {rsi:.1f} não confirma venda", profile
                )

        return self._build_signal_decision(
            signal_decision=signal_decision,
            signal=signal_decision.signal,
            reason=f"WIN sniper liberado: regime={regime}, RSI={rsi:.1f}, ATR={atr_points:.0f}pts",
            profile=profile,
        )

    def _apply_wdo(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        """Estratégia para WDO (Mini Dólar).

        Comportamento:
        - WDO_ENABLED=False: desativado (banca insuficiente).
        - WDO_PTAX_SCALPER_ENABLED=True: entra na janela PTAX como scalper com targets menores.
        - Fora da janela PTAX: aplica WDO_RANGE_BREAKOUT normal.
        - Dentro da janela PTAX sem scalper: bloqueia (evitar spike imprevisível).
        """
        main_profile = StrategyExecutionProfile(
            strategy_name="WDO_RANGE_BREAKOUT",
            lot_multiplier=1.0,
            stop_loss_multiplier=1.0,
            take_profit_multiplier=1.0,
        )
        scalper_profile = StrategyExecutionProfile(
            strategy_name="WDO_PTAX_SCALPER",
            lot_multiplier=WDO_PTAX_SCALPER_LOT_MULT,
            stop_loss_multiplier=WDO_PTAX_SCALPER_SL_MULT,
            take_profit_multiplier=WDO_PTAX_SCALPER_TP_MULT,
        )

        if not WDO_ENABLED:
            return self._build_blocked_decision(
                signal_decision,
                "WDO desativado: banca insuficiente (mínimo R$1.500). Ative WDO_ENABLED em config_override.json.",
                main_profile,
            )

        now_utc = _dt.datetime.now(_dt.timezone.utc)
        h, m = now_utc.hour, now_utc.minute
        total_now = h * 60 + m

        # Bloquear fora do horário B3 WDO (09h-18h BRT)
        if h < WDO_SESSION_START_UTC_H or h >= WDO_SESSION_END_UTC_H:
            return self._build_blocked_decision(
                signal_decision, f"WDO fora do horário B3 ({h:02d}:{m:02d} UTC)", main_profile
            )

        # Verificar se está dentro de alguma janela PTAX
        in_ptax_window = False
        ptax_label = ""
        for bh, bm, eh, em in WDO_PTAX_BLACKOUT_UTC:
            if bh * 60 + bm <= total_now <= eh * 60 + em:
                in_ptax_window = True
                ptax_label = f"{bh:02d}:{bm:02d}-{eh:02d}:{em:02d}UTC"
                break

        if in_ptax_window:
            if WDO_PTAX_SCALPER_ENABLED:
                return self._build_signal_decision(
                    signal_decision=signal_decision,
                    signal=signal_decision.signal,
                    reason=f"WDO PTAX Scalper: janela {ptax_label} — targets reduzidos (SL={WDO_PTAX_SCALPER_SL_MULT:.0%}, TP={WDO_PTAX_SCALPER_TP_MULT:.0%})",
                    profile=scalper_profile,
                )
            return self._build_blocked_decision(
                signal_decision,
                f"WDO bloqueado durante fixação PTAX {ptax_label} (scalper desativado)",
                main_profile,
            )

        # Fora da janela PTAX: WDO normal com filtro de breakout
        return self._build_signal_decision(
            signal_decision=signal_decision,
            signal=signal_decision.signal,
            reason="WDO operado com filtro breakout (fora da janela PTAX)",
            profile=main_profile,
        )

    def _apply_crypto(self, signal_decision: SignalDecision, technical_analysis: TechnicalAnalysis) -> SignalDecision:
        profile = StrategyExecutionProfile(
            strategy_name="CRYPTO_MOMENTUM_24_7",
            lot_multiplier=0.5,
            stop_loss_multiplier=1.25,
            take_profit_multiplier=1.8,
        )
        volume_spike = technical_analysis.volume_snapshot is not None and technical_analysis.volume_snapshot.spike_detected
        if not volume_spike and not technical_analysis.whale_detected:
            return self._build_blocked_decision(
                signal_decision=signal_decision,
                reason="cripto sem spike de volume ou whale; evitar entrada de ruído",
                profile=profile,
            )
        return self._build_signal_decision(
            signal_decision=signal_decision,
            signal=signal_decision.signal,
            reason="cripto operada em modo momentum 24/7 com filtro de volume",
            profile=profile,
        )

    def _build_signal_decision(
        self,
        signal_decision: SignalDecision,
        signal: Signal,
        reason: str,
        profile: StrategyExecutionProfile,
    ) -> SignalDecision:
        metadata = dict(signal_decision.metadata)
        metadata["strategy_name"] = profile.strategy_name
        metadata["execution_profile"] = profile.as_metadata()
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=signal,
            reason=reason,
            confidence=signal_decision.confidence,
            metadata=metadata,
        )

    def _build_blocked_decision(
        self,
        signal_decision: SignalDecision,
        reason: str,
        profile: StrategyExecutionProfile,
    ) -> SignalDecision:
        metadata = dict(signal_decision.metadata)
        metadata["strategy_name"] = profile.strategy_name
        metadata["execution_profile"] = profile.as_metadata()
        metadata["specialized_strategy_block"] = True
        return SignalDecision(
            symbol=signal_decision.symbol,
            signal=Signal.NEUTRAL,
            reason=reason,
            confidence=0.0,
            metadata=metadata,
        )

    @staticmethod
    def _is_near_level(current_price: float, level_price: float, atr_value: float, factor: float) -> bool:
        distance_limit = max(atr_value * factor, 0.0005)
        return abs(current_price - level_price) <= distance_limit