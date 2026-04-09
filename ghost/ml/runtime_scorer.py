"""Shadow Mode scorer — carrega modelo campeão se disponível, ou retorna fallback.

Fase 1: observacional puro. O resultado NUNCA altera decisões do engine.
Base win rate de referência: 0.4722 (calculada em Fase 0.5, 2026-04-07).

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.ml.baseline_model,
    ghost.persistence.model_registry, ghost.core.models.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from ghost.config.settings import BASE_WIN_RATE
from ghost.core.models import DecisionFeatureSnapshot, ModelFamily
from ghost.ml.baseline_model import WinRateBaselineModel
from ghost.persistence.model_registry import SqliteModelRegistry


@dataclass
class ShadowScorer:
    """Scorer de shadow mode: prediz probabilidade de WIN sem alterar decisões.

    Regra de fallback incondicional: qualquer falha retorna (BASE_WIN_RATE, 0.0).
    O caller nunca precisa tratar exceção desta classe.
    """

    base_path: Path
    model_family: ModelFamily = ModelFamily.SIGNAL_FILTER
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ghost"))

    def predict(
        self, snapshot: DecisionFeatureSnapshot, asset_class: str = "FOREX"
    ) -> tuple[float, float, str]:
        """Retorna (win_probability, latency_ms, model_version). Nunca lança exceção.

        Parâmetros:
            snapshot: vetor de features da decisão atual.
            asset_class: classe de ativo para lookup do modelo.

        Retorno:
            (probability: float em [0, 1], latency_ms: float >= 0, model_version: str).
        """
        try:
            t0 = time.monotonic()
            prob, version = self._score(snapshot, asset_class)
            latency_ms = (time.monotonic() - t0) * 1000.0
            return (prob, round(latency_ms, 3), version)
        except Exception:
            self.logger.warning("shadow scorer falhou — usando fallback", exc_info=True)
            return (BASE_WIN_RATE, 0.0, "fallback")

    def _score(self, snapshot: DecisionFeatureSnapshot, asset_class: str) -> tuple[float, str]:
        registry = SqliteModelRegistry(base_path=self.base_path)
        manifest = registry.get_best_available(
            asset_class=asset_class, model_family=self.model_family
        )
        if manifest is None:
            return BASE_WIN_RATE, "baseline_constant"
        model = WinRateBaselineModel.deserialize(manifest.artifact_payload)
        version = f"{manifest.status.value}:{manifest.model_id[:8]}"
        return model.predict_proba_win(snapshot), version
