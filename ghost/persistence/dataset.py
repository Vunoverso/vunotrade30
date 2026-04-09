"""Este módulo faz a construção e exportação de datasets reproduzíveis para aprendizado offline.

Responsabilidades: construir snapshots de features, acionar rotulação automática e exportar JSONL.
Não faz acesso ao MT5, não possui estado persistente próprio e não lida com segredos.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models, ghost.persistence.metrics.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ghost.config.settings import DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION
from ghost.core.models import (
    DataSource,
    DecisionFeatureSnapshot,
    SignalDecision,
    TechnicalAnalysis,
)
from ghost.persistence.metrics import SqliteMetricsRepository


def build_feature_snapshot(
    decision_id: str,
    cycle_id: str,
    technical_analysis: TechnicalAnalysis,
    signal_decision: SignalDecision,
) -> DecisionFeatureSnapshot:
    """Constrói um snapshot imutável de features a partir dos objetos de análise.

    Extrai os campos relevantes de TechnicalAnalysis e SignalDecision para compor
    o vetor de features que será persistido e usado em treinamento offline.

    Parâmetros:
        decision_id: Identificador da decisão canônica à qual o snapshot pertence.
        cycle_id: Identificador do ciclo de análise.
        technical_analysis: Análise técnica completa do ativo no momento da decisão.
        signal_decision: Saída do pipeline de sinais com metadados de estratégia.

    Retorno:
        DecisionFeatureSnapshot imutável com todos os campos preenchidos.
    """

    sc = technical_analysis.structural_context
    ranking_ctx = signal_decision.metadata.get("ranking_context") or {}
    composite_rank: float | None = None
    if ranking_ctx and "composite_rank_score" in ranking_ctx:
        try:
            composite_rank = float(ranking_ctx["composite_rank_score"])
        except (TypeError, ValueError):
            composite_rank = None

    market_regime = signal_decision.metadata.get("market_regime") or signal_decision.metadata.get("regime")
    confluence_score = signal_decision.metadata.get("raw_score") or signal_decision.metadata.get("confluence_score")
    asset_class = signal_decision.metadata.get("asset_class")
    strategy_family = signal_decision.metadata.get("strategy_name") or signal_decision.metadata.get("strategy_family")

    return DecisionFeatureSnapshot(
        snapshot_id=f"snap-{uuid4().hex}",
        decision_id=decision_id,
        symbol=technical_analysis.symbol,
        cycle_id=cycle_id,
        schema_version=DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION,
        captured_at=datetime.now(tz=UTC),
        rsi_value=technical_analysis.rsi_value,
        atr_pct=technical_analysis.atr_pct,
        volume_ratio=technical_analysis.volume_ratio,
        ema_fast_atr_distance=technical_analysis.ema_fast_atr_distance,
        slow_ema_slope=technical_analysis.slow_ema_slope,
        short_momentum_pct=technical_analysis.short_momentum_pct,
        trend=technical_analysis.trend,
        market_regime=str(market_regime) if market_regime is not None else None,
        confluence_score=float(confluence_score) if confluence_score is not None else None,
        signal=signal_decision.signal.value,
        confidence=signal_decision.confidence,
        asset_class=str(asset_class) if asset_class is not None else None,
        strategy_family=str(strategy_family) if strategy_family is not None else None,
        near_key_level=sc.near_key_level if sc is not None else False,
        rejection_signal=sc.rejection_signal if sc is not None else False,
        composite_rank_score=composite_rank,
    )


class DatasetExporter:
    """Orquestra captura de features, rotulação e exportação de dataset reproduzível."""

    def __init__(self, repository: SqliteMetricsRepository) -> None:
        self._repository = repository

    def capture_and_persist(
        self,
        decision_id: str,
        cycle_id: str,
        technical_analysis: TechnicalAnalysis,
        signal_decision: SignalDecision,
    ) -> None:
        """Constrói e persiste o snapshot de features para uma decisão.

        Parâmetros:
            decision_id: Identificador da decisão canônica.
            cycle_id: Identificador do ciclo de análise.
            technical_analysis: Análise técnica no momento da decisão.
            signal_decision: Saída do pipeline de sinais.

        Retorno:
            Nenhum.
        """

        snapshot = build_feature_snapshot(
            decision_id=decision_id,
            cycle_id=cycle_id,
            technical_analysis=technical_analysis,
            signal_decision=signal_decision,
        )
        self._repository.record_decision_feature_snapshot(snapshot)

    def label_all_from_trades(self, breakeven_threshold: float = 0.0001) -> int:
        """Rotula automaticamente todas as decisões pendentes com base nos trades.

        Parâmetros:
            breakeven_threshold: Limiar absoluto de PnL para separar WIN de BREAKEVEN.

        Retorno:
            Número de decisões rotuladas.
        """

        return self._repository.auto_label_decisions_from_trades(
            breakeven_threshold=breakeven_threshold,
        )

    def export_jsonl(
        self,
        output_path: Path,
        data_source: DataSource | None = None,
    ) -> int:
        """Exporta o dataset rotulado em JSONL para uso offline.

        Parâmetros:
            output_path: Caminho do arquivo de saída.
            data_source: Filtro opcional por fonte de dados.

        Retorno:
            Número de linhas exportadas.
        """

        return self._repository.export_dataset_jsonl(
            output_path=output_path,
            data_source=data_source,
        )
