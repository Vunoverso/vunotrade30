"""Calibração de probabilidade — Fase 5 do iatrade.md.

Dois métodos disponíveis:
  1. Platt scaling (sigmoid): rápido, funciona bem com modelos que têm saídas extremas
  2. Isotônica: mais flexível, sem assumir forma funcional; requer mais dados (~50+)

Uso:
    cal = PlattCalibrator()   # ou IsotonicCalibrator()
    cal.fit(raw_probs, binary_labels)
    calibrated_prob = cal.calibrate(raw_prob)

Qualquer falha → retorna prob original (nunca bloqueia).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

try:
    import numpy as np
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression
    SKLEARN_AVAILABLE = True
except ImportError:  # pragma: no cover
    SKLEARN_AVAILABLE = False

_MIN_SAMPLES_PLATT = 10
_MIN_SAMPLES_ISOTONIC = 30


@dataclass
class PlattCalibrator:
    """Calibração Platt (regressão logística 1-D sobre probabilidades brutas).

    Mínimo de amostras: 10. Fallback: identidade.
    """

    _lr: Any = field(default=None, init=False, repr=False)
    _fitted: bool = field(default=False, init=False, repr=False)

    def fit(self, probs: list[float], labels: list[int]) -> None:
        """Ajusta calibrador.

        Parâmetros:
            probs: Probabilidades brutas do modelo (floats 0-1).
            labels: Rótulos binários (1=WIN, 0=LOSS).
        """
        if not SKLEARN_AVAILABLE:
            return
        if len(probs) < _MIN_SAMPLES_PLATT:
            return
        import numpy as np  # noqa: PLC0415 — import local para evitar erro no module level
        X = np.array(probs, dtype=np.float64).reshape(-1, 1)
        y = np.array(labels, dtype=np.int32)
        lr = LogisticRegression(C=1.0, max_iter=300)
        lr.fit(X, y)
        self._lr = lr
        self._fitted = True

    def calibrate(self, prob: float) -> float:
        """Retorna probabilidade calibrada. Se não ajustado, retorna prob original."""
        if not self._fitted or self._lr is None:
            return prob
        import numpy as np  # noqa: PLC0415
        return float(self._lr.predict_proba(np.array([[prob]]))[0, 1])

    def serialize(self) -> dict[str, Any]:
        if not self._fitted or self._lr is None:
            return {"type": "PlattCalibrator", "fitted": False}
        return {
            "type": "PlattCalibrator",
            "fitted": True,
            "coef": self._lr.coef_.tolist(),
            "intercept": self._lr.intercept_.tolist(),
        }

    @classmethod
    def deserialize(cls, data: dict[str, Any]) -> PlattCalibrator:
        cal = cls()
        if not data.get("fitted") or not SKLEARN_AVAILABLE:
            return cal
        import numpy as np  # noqa: PLC0415
        lr = LogisticRegression()
        lr.coef_ = np.array(data["coef"], dtype=np.float64)
        lr.intercept_ = np.array(data["intercept"], dtype=np.float64)
        lr.classes_ = np.array([0, 1])
        cal._lr = lr
        cal._fitted = True
        return cal


@dataclass
class IsotonicCalibrator:
    """Calibração isotônica (monótona não-paramétrica).

    Mais flexível que Platt — funciona bem quando a relação prob→winrate não é sigmoidal.
    Requer ≥ 30 amostras para ser confiável. Fallback: identidade.
    """

    _iso: Any = field(default=None, init=False, repr=False)
    _fitted: bool = field(default=False, init=False, repr=False)

    def fit(self, probs: list[float], labels: list[int]) -> None:
        """Ajusta calibrador isotônico."""
        if not SKLEARN_AVAILABLE:
            return
        if len(probs) < _MIN_SAMPLES_ISOTONIC:
            return
        import numpy as np  # noqa: PLC0415
        X = np.array(probs, dtype=np.float64)
        y = np.array(labels, dtype=np.float64)
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.fit(X, y)
        self._iso = iso
        self._fitted = True

    def calibrate(self, prob: float) -> float:
        """Retorna probabilidade calibrada."""
        if not self._fitted or self._iso is None:
            return prob
        import numpy as np  # noqa: PLC0415
        return float(self._iso.predict(np.array([prob]))[0])

    def serialize(self) -> dict[str, Any]:
        if not self._fitted or self._iso is None:
            return {"type": "IsotonicCalibrator", "fitted": False}
        return {
            "type": "IsotonicCalibrator",
            "fitted": True,
            "X_thresholds": self._iso.X_thresholds_.tolist(),
            "y_thresholds": self._iso.y_thresholds_.tolist(),
        }

    @classmethod
    def deserialize(cls, data: dict[str, Any]) -> IsotonicCalibrator:
        cal = cls()
        if not data.get("fitted") or not SKLEARN_AVAILABLE:
            return cal
        import numpy as np  # noqa: PLC0415
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.X_thresholds_ = np.array(data["X_thresholds"], dtype=np.float64)
        iso.y_thresholds_ = np.array(data["y_thresholds"], dtype=np.float64)
        iso.f_ = iso._build_f(iso.X_thresholds_, iso.y_thresholds_)
        cal._iso = iso
        cal._fitted = True
        return cal
