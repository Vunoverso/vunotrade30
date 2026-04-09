"""LightGBM model para classificação de decisões — Fase 5 do iatrade.md.

Substitui WinRateBaselineModel quando há dados suficientes e LightGBM disponível.
Captura interações entre features que a baseline (soma de segmentos) não consegue.

Fallback: se lightgbm não for importável, sinaliza com LIGHTGBM_AVAILABLE=False
e o caller deve usar WinRateBaselineModel.

Serialização: modelo LightGBM salvo como bytes base64 para armazenar em artifact_payload.
"""

from __future__ import annotations

import base64
import io
import logging
from dataclasses import dataclass, field
from typing import Any

from ghost.core.models import DecisionFeatureSnapshot, DecisionLabel

try:
    import lightgbm as lgb
    import numpy as np
    LIGHTGBM_AVAILABLE = True
except ImportError:  # pragma: no cover
    LIGHTGBM_AVAILABLE = False


def _snapshot_to_features(snapshot: DecisionFeatureSnapshot) -> list[float]:
    """Converte snapshot em vetor numérico para LightGBM.

    Ordem fixa de features — nunca alterar sem incrementar version em serialize().
    """
    return [
        snapshot.rsi_value if snapshot.rsi_value is not None else 50.0,
        snapshot.atr_pct if snapshot.atr_pct is not None else 0.0,
        snapshot.volume_ratio if snapshot.volume_ratio is not None else 1.0,
        snapshot.ema_fast_atr_distance if snapshot.ema_fast_atr_distance is not None else 0.0,
        snapshot.slow_ema_slope if snapshot.slow_ema_slope is not None else 0.0,
        snapshot.short_momentum_pct if snapshot.short_momentum_pct is not None else 0.0,
        snapshot.confluence_score if snapshot.confluence_score is not None else 0.0,
        snapshot.confidence,
        1.0 if snapshot.near_key_level else 0.0,
        1.0 if snapshot.rejection_signal else 0.0,
        snapshot.composite_rank_score if snapshot.composite_rank_score is not None else 0.0,
    ]


FEATURE_NAMES = [
    "rsi_value", "atr_pct", "volume_ratio", "ema_fast_atr_distance",
    "slow_ema_slope", "short_momentum_pct", "confluence_score",
    "confidence", "near_key_level", "rejection_signal", "composite_rank_score",
]

_MIN_SAMPLES_PER_CLASS = 5  # mínimo por classe para treino LightGBM


@dataclass
class LightGBMSignalModel:
    """Classificador LightGBM para predição de probabilidade de WIN.

    Captura interações não-lineares entre features do DecisionFeatureSnapshot.
    Requer lightgbm instalado; use LIGHTGBM_AVAILABLE para verificar antes de instanciar.

    Parâmetros:
        n_estimators: Número de árvores.
        learning_rate: Taxa de aprendizado.
        max_depth: Profundidade máxima das árvores.
        min_child_samples: Mínimo de amostras por folha (evita overfit em datasets pequenos).
    """

    n_estimators: int = 100
    learning_rate: float = 0.05
    max_depth: int = 4
    min_child_samples: int = 10
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("ghost"))

    _booster: Any = field(default=None, init=False, repr=False)
    _fitted: bool = field(default=False, init=False, repr=False)
    _global_win_rate: float = field(default=0.5, init=False, repr=False)

    def fit(
        self,
        snapshots: list[DecisionFeatureSnapshot],
        labels: list[DecisionLabel],
    ) -> None:
        """Treina o modelo LightGBM.

        Parâmetros:
            snapshots: Vetores de features.
            labels: Rótulos WIN/LOSS.

        Erros:
            RuntimeError: Se lightgbm não estiver disponível.
            ValueError: Se dados insuficientes por classe.
        """
        if not LIGHTGBM_AVAILABLE:
            raise RuntimeError("lightgbm não está instalado — use WinRateBaselineModel como fallback")

        if len(snapshots) != len(labels):
            raise ValueError("snapshots e labels devem ter o mesmo tamanho")

        binary_labels = [1 if lbl == DecisionLabel.WIN else 0 for lbl in labels]
        n_wins = sum(binary_labels)
        n_losses = len(binary_labels) - n_wins

        if n_wins < _MIN_SAMPLES_PER_CLASS or n_losses < _MIN_SAMPLES_PER_CLASS:
            raise ValueError(
                f"Amostras insuficientes: {n_wins} WIN / {n_losses} LOSS "
                f"(mínimo {_MIN_SAMPLES_PER_CLASS} por classe)"
            )

        self._global_win_rate = n_wins / len(binary_labels)

        X = np.array([_snapshot_to_features(s) for s in snapshots], dtype=np.float32)
        y = np.array(binary_labels, dtype=np.int32)

        params = {
            "objective": "binary",
            "metric": "binary_logloss",
            "n_estimators": self.n_estimators,
            "learning_rate": self.learning_rate,
            "max_depth": self.max_depth,
            "min_child_samples": self.min_child_samples,
            "num_leaves": 15,  # conservador — evita overfit
            "verbose": -1,
        }

        dtrain = lgb.Dataset(X, label=y, feature_name=FEATURE_NAMES, free_raw_data=False)
        self._booster = lgb.train(
            params,
            dtrain,
            valid_sets=[dtrain],
            callbacks=[lgb.early_stopping(20, verbose=False), lgb.log_evaluation(-1)],
        )
        self._fitted = True
        self.logger.info(
            "LightGBM treinado",
            extra={"context": {"n_samples": len(snapshots), "n_wins": n_wins, "n_losses": n_losses}},
        )

    def predict_proba_win(self, snapshot: DecisionFeatureSnapshot) -> float:
        """Retorna probabilidade de WIN entre 0.0 e 1.0."""
        if not self._fitted or self._booster is None:
            return 0.5
        if not LIGHTGBM_AVAILABLE:
            return 0.5
        X = np.array([_snapshot_to_features(snapshot)], dtype=np.float32)
        prob = float(self._booster.predict(X)[0])
        return max(0.0, min(1.0, prob))

    def feature_importance(self) -> dict[str, float]:
        """Retorna importância de cada feature (gain normalizado)."""
        if not self._fitted or self._booster is None:
            return {}
        gains = self._booster.feature_importance(importance_type="gain")
        total = sum(gains) or 1.0
        return {name: float(g / total) for name, g in zip(FEATURE_NAMES, gains)}

    def serialize(self) -> dict[str, Any]:
        """Serializa modelo para JSON-compat (base64 do booster LightGBM)."""
        if not self._fitted or self._booster is None:
            raise RuntimeError("Modelo não treinado — não pode serializar")
        buf = io.BytesIO()
        self._booster.save_model(buf)
        payload_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "type": "LightGBMSignalModel",
            "version": 2,
            "booster_b64": payload_b64,
            "global_win_rate": self._global_win_rate,
            "n_estimators": self.n_estimators,
            "learning_rate": self.learning_rate,
            "max_depth": self.max_depth,
            "min_child_samples": self.min_child_samples,
        }

    @classmethod
    def deserialize(cls, data: dict[str, Any]) -> LightGBMSignalModel:
        """Restaura modelo a partir de dicionário serializado."""
        if not LIGHTGBM_AVAILABLE:
            raise RuntimeError("lightgbm não disponível — não pode deserializar LightGBMSignalModel")
        model = cls(
            n_estimators=int(data.get("n_estimators", 100)),
            learning_rate=float(data.get("learning_rate", 0.05)),
            max_depth=int(data.get("max_depth", 4)),
            min_child_samples=int(data.get("min_child_samples", 10)),
        )
        booster_bytes = base64.b64decode(data["booster_b64"])
        model._booster = lgb.Booster(model_str=booster_bytes.decode("utf-8"))
        model._global_win_rate = float(data.get("global_win_rate", 0.5))
        model._fitted = True
        return model
