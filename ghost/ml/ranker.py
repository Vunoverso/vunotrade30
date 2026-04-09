"""ML Ranker — Fase 5 do iatrade.md, Ponto 1.

Reordena candidatos por ml_score antes do execution budget ser aplicado.
Trade que seria 3º pode virar 1º com base nos sinais do modelo.
Nenhum trade é bloqueado — apenas a prioridade muda.

Fórmula blend (Ponto 2 do iatrade.md):
    ml_score = (1 - w) * opportunity_score + w * model_probability

Com w=SCORE_BLEND_W (0.3):
  - 70% da heurística + 30% da probabilidade do modelo
  - Se modelo indisponível ou rollback ativo: w=0.0 (heurística pura)

Rollback: campo `enabled=False` desliga o ranker silenciosamente.

Dependências: ghost.config.settings, ghost.persistence.model_registry,
              ghost.ml.baseline_model | ghost.ml.lightgbm_model.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ghost.config.settings import SCORE_BLEND_W, RANKER_MIN_CANDIDATES_FOR_ML
from ghost.core.models import DecisionFeatureSnapshot, ModelFamily
from ghost.persistence.model_registry import SqliteModelRegistry


@dataclass(frozen=True)
class RankerDecision:
    """Resultado do ranker para um candidato."""

    symbol: str
    original_rank: int       # posição pelo opportunity_score
    ml_rank: int             # posição pelo ml_score
    opportunity_score: float
    ml_score: float          # blend ou fallback para opportunity_score
    model_probability: float
    model_version: str
    blend_active: bool       # True se modelo foi usado no blend


@dataclass
class MLRanker:
    """Reordena candidatos por ml_score antes do budget. Fase 5 — Ponto 1.

    Uso:
        ranker = MLRanker(base_path=data_dir)
        ranked, decisions = ranker.rank(candidates, snapshot_loader)

    O snapshot_loader é callable(decision_id) → DecisionFeatureSnapshot | None.
    Se snapshot não disponível ainda (antes de record_decision_event), usa features
    mínimas disponíveis no candidate diretamente.

    Qualquer falha → retorna candidatos na ordem original (heurística pura).
    """

    base_path: Path
    blend_w: float = SCORE_BLEND_W
    model_family: ModelFamily = ModelFamily.SIGNAL_FILTER
    enabled: bool = True
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ghost"))

    def rank(
        self,
        candidates: list[Any],  # list[PreparedSymbolCandidate]
        snapshot_loader: Any = None,  # callable[str, snapshot] | None
    ) -> tuple[list[Any], list[RankerDecision]]:
        """Reordena candidatos por ml_score.

        Parâmetros:
            candidates: Lista de PreparedSymbolCandidate.
            snapshot_loader: Callable(decision_id) → snapshot para lookup de features.
                             Não usado na fase de ordenação pré-decision_id (usa features inline).

        Retorno:
            (reordered_candidates, ranker_decisions) — em caso de falha, retorna
            (candidates, []) sem reordenar.
        """
        if not self.enabled:
            return candidates, []
        if len(candidates) < RANKER_MIN_CANDIDATES_FOR_ML:
            return candidates, []
        try:
            return self._rank(candidates)
        except Exception:
            self.logger.warning("MLRanker falhou — usando ordem heurística", exc_info=True)
            return candidates, []

    def _rank(
        self, candidates: list[Any]
    ) -> tuple[list[Any], list[RankerDecision]]:
        registry = SqliteModelRegistry(base_path=self.base_path)
        # usa primeiro símbolo como asset_class (todos são FOREX neste contexto)
        asset_class = "FOREX"
        if candidates:
            try:
                asset_class = candidates[0].technical_analysis.asset_type.value.upper()
            except AttributeError:
                pass

        manifest = registry.get_best_available(asset_class, self.model_family)

        if manifest is None:
            return candidates, []

        # carrega modelo
        from ghost.core.models import ModelArtifactStatus
        model = _load_model(manifest)
        blend_active = manifest.status in {ModelArtifactStatus.CHALLENGER, ModelArtifactStatus.CHAMPION} and manifest.criteria_met
        w = self.blend_w if blend_active else 0.0
        version = f"{manifest.status.value}:{manifest.model_id[:8]}"

        # scorer: cria snapshot mínimo a partir dos campos disponíveis do candidate
        scored: list[tuple[float, float, Any]] = []  # (ml_score, prob, candidate)
        for c in candidates:
            snapshot = _candidate_to_minimal_snapshot(c)
            prob = model.predict_proba_win(snapshot) if snapshot is not None else 0.5
            ml_score = (1.0 - w) * c.opportunity_score + w * prob
            scored.append((ml_score, prob, c))

        # ordena do maior para o menor ml_score
        scored.sort(key=lambda t: t[0], reverse=True)

        # mapeia rank original por symbol
        original_ranks = {c.symbol: i + 1 for i, c in enumerate(candidates)}

        decisions: list[RankerDecision] = []
        reordered: list[Any] = []
        for ml_rank, (ml_score, prob, c) in enumerate(scored, start=1):
            reordered.append(c)
            decisions.append(
                RankerDecision(
                    symbol=c.symbol,
                    original_rank=original_ranks.get(c.symbol, ml_rank),
                    ml_rank=ml_rank,
                    opportunity_score=c.opportunity_score,
                    ml_score=ml_score,
                    model_probability=prob,
                    model_version=version,
                    blend_active=blend_active,
                )
            )

        return reordered, decisions


# ──────────────────────────────────────────────────────────────────────────────
# helpers internos
# ──────────────────────────────────────────────────────────────────────────────


def _load_model(manifest: Any) -> Any:
    """Carrega o melhor modelo disponível (LightGBM se version=2, baseline se version=1)."""
    payload = manifest.artifact_payload
    model_type = payload.get("type", "")

    if model_type == "LightGBMSignalModel":
        from ghost.ml.lightgbm_model import LightGBMSignalModel, LIGHTGBM_AVAILABLE
        if LIGHTGBM_AVAILABLE:
            return LightGBMSignalModel.deserialize(payload)

    from ghost.ml.baseline_model import WinRateBaselineModel
    return WinRateBaselineModel.deserialize(payload)


def _candidate_to_minimal_snapshot(candidate: Any) -> DecisionFeatureSnapshot | None:
    """Cria snapshot mínimo a partir de PreparedSymbolCandidate para uso no ranker.

    Usa campos disponíveis antes do decision_id ser criado.
    """
    try:
        from datetime import UTC, datetime
        from uuid import uuid4
        ta = candidate.technical_analysis
        return DecisionFeatureSnapshot(
            snapshot_id=f"ranker:{uuid4().hex[:8]}",
            decision_id="pre-decision",
            symbol=candidate.symbol,
            cycle_id="pre-decision",
            schema_version=1,
            captured_at=datetime.now(tz=UTC),
            rsi_value=getattr(ta, "rsi_value", None),
            atr_pct=getattr(ta, "atr_pct", None),
            volume_ratio=getattr(ta, "volume_ratio", None),
            ema_fast_atr_distance=getattr(ta, "ema_fast_atr_distance", None),
            slow_ema_slope=getattr(ta, "slow_ema_slope", None),
            short_momentum_pct=getattr(ta, "short_momentum_pct", None),
            trend=getattr(ta, "market_regime", "unknown") or "unknown",
            market_regime=getattr(ta, "market_regime", None),
            confluence_score=getattr(ta, "confluence_score", None),
            signal=candidate.signal_decision.signal.value,
            confidence=getattr(candidate.signal_decision, "confidence", 0.5),
            asset_class=getattr(ta, "asset_type", None) and ta.asset_type.value,
            strategy_family=candidate.strategy_name,
            near_key_level=getattr(ta, "near_key_level", False),
            rejection_signal=getattr(ta, "rejection_signal", False),
            composite_rank_score=candidate.opportunity_score,
        )
    except Exception:
        return None
