"""Challenger Mode adjuster — Fase 3 do iatrade.md.

Aplica ajuste conservador no opportunity_score com base na probabilidade do modelo.
Só ativa quando existe modelo com status CHALLENGER ou CHAMPION (criteria_met=True).
Em qualquer outro caso, retorna os scores originais inalterados.

Fórmula (centralizada no base_winrate real, conforme iatrade.md):
    adjustment   = model_probability - BASE_WIN_RATE
    adjusted     = opportunity_score * (1 + k * adjustment)

Com k=0.2:
    - model_prob=0.7 → multiplier=1.045 (boost de 4.5%)
    - model_prob=0.2 → multiplier=0.945 (redução de 5.5%)
    - model_prob=BASE_WIN_RATE → multiplier=1.0 (sem efeito)

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.ml.baseline_model,
    ghost.persistence.model_registry, ghost.core.models.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from ghost.config.settings import BASE_WIN_RATE, CHALLENGER_K, CHAMPION_K
from ghost.core.models import DecisionFeatureSnapshot, ModelArtifactStatus, ModelFamily
from ghost.ml.baseline_model import WinRateBaselineModel
from ghost.persistence.model_registry import SqliteModelRegistry

_ELIGIBLE_STATUSES = frozenset({ModelArtifactStatus.CHALLENGER, ModelArtifactStatus.CHAMPION})


@dataclass(frozen=True)
class ChallengerResult:
    """Resultado do ajuste challenger para uma decisão."""

    original_score: float
    adjusted_score: float
    model_probability: float
    model_version: str
    k: float
    adjustment_active: bool
    decision_source: str  # "heuristic" | "model_assisted"


@dataclass
class ChallengerAdjuster:
    """Computa ajuste de score via modelo. Fase 3: logging + ajuste quando CHALLENGER/CHAMPION.

    Em Fase 3:
      - SHADOW    → adjustment_active=False, original_score preservado, apenas logado
      - CHALLENGER → adjustment_active=True,  adjusted_score aplicado nas decisões
      - CHAMPION   → adjustment_active=True,  adjusted_score aplicado nas decisões

    Qualquer falha → resultado com adjustment_active=False (nunca propaga exceção).
    """

    base_path: Path
    k: float = CHALLENGER_K
    model_family: ModelFamily = ModelFamily.SIGNAL_FILTER
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ghost"))

    def adjust(
        self,
        snapshot: DecisionFeatureSnapshot,
        opportunity_score: float,
        asset_class: str = "FOREX",
    ) -> ChallengerResult:
        """Retorna ChallengerResult. Nunca lança exceção.

        Parâmetros:
            snapshot: vetor de features da decisão.
            opportunity_score: score heurístico original.
            asset_class: classe de ativo para lookup do modelo.

        Retorno:
            ChallengerResult com ambos os scores e metadados do ajuste.
        """
        try:
            return self._adjust(snapshot, opportunity_score, asset_class)
        except Exception:
            self.logger.warning("challenger adjuster falhou — usando fallback", exc_info=True)
            return ChallengerResult(
                original_score=opportunity_score,
                adjusted_score=opportunity_score,
                model_probability=BASE_WIN_RATE,
                model_version="fallback",
                k=self.k,
                adjustment_active=False,
                decision_source="heuristic",
            )

    def _adjust(
        self,
        snapshot: DecisionFeatureSnapshot,
        opportunity_score: float,
        asset_class: str,
    ) -> ChallengerResult:
        registry = SqliteModelRegistry(base_path=self.base_path)
        manifest = registry.get_best_available(asset_class, self.model_family)

        if manifest is None:
            return ChallengerResult(
                original_score=opportunity_score,
                adjusted_score=opportunity_score,
                model_probability=BASE_WIN_RATE,
                model_version="none",
                k=self.k,
                adjustment_active=False,
                decision_source="heuristic",
            )

        active = manifest.status in _ELIGIBLE_STATUSES and manifest.criteria_met
        model = WinRateBaselineModel.deserialize(manifest.artifact_payload)
        prob = model.predict_proba_win(snapshot)
        version = f"{manifest.status.value}:{manifest.model_id[:8]}"

        # k escala com a madureza do modelo: CHALLENGER usa k conservador, CHAMPION usa k maior
        k_effective = CHAMPION_K if manifest.status == ModelArtifactStatus.CHAMPION else CHALLENGER_K

        if active:
            adjustment = prob - BASE_WIN_RATE
            adjusted = opportunity_score * (1.0 + k_effective * adjustment)
            adjusted = max(0.0, adjusted)
            decision_source = "model_assisted"
        else:
            k_effective = self.k  # fallback ao k configurado quando não ativo
            adjusted = opportunity_score
            decision_source = "heuristic"

        return ChallengerResult(
            original_score=opportunity_score,
            adjusted_score=adjusted,
            model_probability=prob,
            model_version=version,
            k=k_effective,
            adjustment_active=active,
            decision_source=decision_source,
        )
