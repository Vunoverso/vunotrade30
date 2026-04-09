"""Este módulo implementa o modelo de baseline para classificação supervisionada de decisões.

Responsabilidades: ajuste por win rates históricas segmentadas, predição de probabilidade,
serialização/deserialização sem dependências externas de ML.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ghost.core.models import DecisionFeatureSnapshot, DecisionLabel


_RSI_BINS = [0.0, 20.0, 40.0, 60.0, 80.0, 100.0]


def _rsi_bucket(rsi: float | None) -> str:
    if rsi is None:
        return "rsi_none"
    for i in range(len(_RSI_BINS) - 1):
        if _RSI_BINS[i] <= rsi < _RSI_BINS[i + 1]:
            return f"rsi_{int(_RSI_BINS[i])}_{int(_RSI_BINS[i + 1])}"
    return f"rsi_{int(_RSI_BINS[-1])}"


def _feature_key(snapshot: DecisionFeatureSnapshot) -> str:
    rsi = _rsi_bucket(snapshot.rsi_value)
    signal = snapshot.signal or "unknown"
    trend = snapshot.trend or "unknown"
    nkl = "nkl" if snapshot.near_key_level else "no_nkl"
    return f"{rsi}|{signal}|{trend}|{nkl}"


@dataclass
class WinRateBaselineModel:
    """Modelo de baseline que estima probabilidade de WIN por segmento de feature.

    Usa binning de RSI, sinal, tendência e posição em nível chave como chave de
    segmento. Sem dependências externas de ML — apenas stdlib.
    """

    _win_counts: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _total_counts: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _global_win_rate: float = field(default=0.5, init=False, repr=False)
    _fitted: bool = field(default=False, init=False, repr=False)

    def fit(
        self,
        snapshots: list[DecisionFeatureSnapshot],
        labels: list[DecisionLabel],
    ) -> None:
        """Ajusta o modelo aos dados de treino.

        Parâmetros:
            snapshots: Vetores de features de cada decisão.
            labels: Rótulos supervisionados correspondentes.

        Retorno:
            Nenhum.
        """
        if len(snapshots) != len(labels):
            raise ValueError("snapshots e labels devem ter o mesmo tamanho")

        win_counts: dict[str, int] = {}
        total_counts: dict[str, int] = {}
        global_wins = 0

        for snap, label in zip(snapshots, labels):
            key = _feature_key(snap)
            total_counts[key] = total_counts.get(key, 0) + 1
            if label == DecisionLabel.WIN:
                win_counts[key] = win_counts.get(key, 0) + 1
                global_wins += 1

        self._win_counts = win_counts
        self._total_counts = total_counts
        self._global_win_rate = global_wins / len(labels) if labels else 0.5
        self._fitted = True

    def predict_proba_win(self, snapshot: DecisionFeatureSnapshot) -> float:
        """Retorna a probabilidade estimada de WIN para um snapshot de features.

        Parâmetros:
            snapshot: Vetor de features da decisão a avaliar.

        Retorno:
            Probabilidade entre 0.0 e 1.0.
        """
        if not self._fitted:
            return 0.5
        key = _feature_key(snapshot)
        total = self._total_counts.get(key, 0)
        if total == 0:
            return self._global_win_rate
        wins = self._win_counts.get(key, 0)
        return wins / total

    def serialize(self) -> dict[str, Any]:
        """Serializa o modelo para dicionário JSON-compatível."""
        return {
            "type": "WinRateBaselineModel",
            "version": 1,
            "win_counts": dict(self._win_counts),
            "total_counts": dict(self._total_counts),
            "global_win_rate": self._global_win_rate,
            "fitted": self._fitted,
        }

    @classmethod
    def deserialize(cls, data: dict[str, Any]) -> WinRateBaselineModel:
        """Restaura um modelo a partir de dicionário serializado."""
        model = cls()
        model._win_counts = dict(data.get("win_counts", {}))
        model._total_counts = dict(data.get("total_counts", {}))
        model._global_win_rate = float(data.get("global_win_rate", 0.5))
        model._fitted = bool(data.get("fitted", False))
        return model
