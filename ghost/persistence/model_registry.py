"""Registro persistente de experimentos e manifestos de promoção de modelos ML.

Este módulo implementa o guardião de runtime: apenas artefatos com status CHAMPION
e criteria_met=True podem ser carregados em produção. Qualquer tentativa de promover
um artefato a CHAMPION sem criteria_met=True levanta ValueError imediatamente.

Tabelas:
- model_experiments: histórico de experimentos offline por asset_class/model_family.
- model_promotion_manifests: manifestos de promoção com rastreabilidade completa.

Dependências externas: sqlite3 (stdlib), json (stdlib), uuid (stdlib).
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ghost.config.settings import (
    EXPERIMENT_REGISTRY_SCHEMA_VERSION,
    MODEL_REGISTRY_DB_NAME,
    MODEL_REGISTRY_SCHEMA_VERSION,
)
from ghost.core.models import (
    ExperimentRecord,
    ModelArtifactStatus,
    ModelFamily,
    ModelPromotionManifest,
    WalkForwardMetrics,
)


# ---------------------------------------------------------------------------
# Helpers de serialização
# ---------------------------------------------------------------------------


def _wf_to_dict(m: WalkForwardMetrics) -> dict[str, Any]:
    return {
        "window_index": m.window_index,
        "train_start": m.train_start.isoformat(),
        "train_end": m.train_end.isoformat(),
        "test_start": m.test_start.isoformat(),
        "test_end": m.test_end.isoformat(),
        "train_samples": m.train_samples,
        "test_samples": m.test_samples,
        "accuracy": m.accuracy,
        "win_rate_predicted": m.win_rate_predicted,
        "sharpe_ratio": m.sharpe_ratio,
        "max_drawdown_pct": m.max_drawdown_pct,
        "notes": m.notes,
    }


def _dict_to_wf_metrics(d: dict[str, Any]) -> WalkForwardMetrics:
    return WalkForwardMetrics(
        window_index=int(d["window_index"]),
        train_start=datetime.fromisoformat(d["train_start"]),
        train_end=datetime.fromisoformat(d["train_end"]),
        test_start=datetime.fromisoformat(d["test_start"]),
        test_end=datetime.fromisoformat(d["test_end"]),
        train_samples=int(d["train_samples"]),
        test_samples=int(d["test_samples"]),
        accuracy=float(d["accuracy"]),
        win_rate_predicted=float(d["win_rate_predicted"]),
        sharpe_ratio=d.get("sharpe_ratio"),
        max_drawdown_pct=d.get("max_drawdown_pct"),
        notes=d.get("notes", ""),
    )


def _row_to_experiment(row: sqlite3.Row) -> ExperimentRecord:
    wf_raw: list[dict[str, Any]] = json.loads(row["walk_forward_metrics"])
    return ExperimentRecord(
        experiment_id=row["experiment_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
        asset_class=row["asset_class"],
        model_family=ModelFamily(row["model_family"]),
        n_labeled_decisions=row["n_labeled_decisions"],
        n_walk_forward_windows=row["n_walk_forward_windows"],
        walk_forward_metrics=tuple(_dict_to_wf_metrics(w) for w in wf_raw),
        mean_accuracy=row["mean_accuracy"],
        mean_sharpe=row["mean_sharpe"],
        mean_max_drawdown_pct=row["mean_max_drawdown_pct"],
        artifact_payload=json.loads(row["artifact_payload"]),
        notes=row["notes"] or "",
    )


def _row_to_manifest(row: sqlite3.Row) -> ModelPromotionManifest:
    return ModelPromotionManifest(
        manifest_id=row["manifest_id"],
        experiment_id=row["experiment_id"],
        model_id=row["model_id"],
        model_family=ModelFamily(row["model_family"]),
        asset_class=row["asset_class"],
        status=ModelArtifactStatus(row["status"]),
        promoted_at=datetime.fromisoformat(row["promoted_at"]),
        promoted_by=row["promoted_by"],
        n_labeled_decisions=row["n_labeled_decisions"],
        n_walk_forward_windows=row["n_walk_forward_windows"],
        criteria_met=bool(row["criteria_met"]),
        min_sharpe_oos=row["min_sharpe_oos"],
        max_drawdown_oos_pct=row["max_drawdown_oos_pct"],
        champion_sharpe_at_promotion=row["champion_sharpe_at_promotion"],
        criteria_detail=json.loads(row["criteria_detail"]),
        artifact_payload=json.loads(row["artifact_payload"]),
        notes=row["notes"] or "",
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass
class SqliteModelRegistry:
    """Registro persistente de modelos ML com governança por manifesto."""

    base_path: Path

    def __post_init__(self) -> None:
        self._db_path = self.base_path / MODEL_REGISTRY_DB_NAME
        self._ensure_database_schema()

    # ------------------------------------------------------------------
    # Experiments
    # ------------------------------------------------------------------

    def record_experiment(self, experiment: ExperimentRecord) -> None:
        """Persiste um experimento. Idempotente — ignora se experiment_id já existe."""
        wf_json = json.dumps([_wf_to_dict(m) for m in experiment.walk_forward_metrics])
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO model_experiments (
                    experiment_id, created_at, asset_class, model_family,
                    n_labeled_decisions, n_walk_forward_windows,
                    mean_accuracy, mean_sharpe, mean_max_drawdown_pct,
                    walk_forward_metrics, artifact_payload, schema_version, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    experiment.experiment_id,
                    experiment.created_at.isoformat(),
                    experiment.asset_class,
                    experiment.model_family.value,
                    experiment.n_labeled_decisions,
                    experiment.n_walk_forward_windows,
                    experiment.mean_accuracy,
                    experiment.mean_sharpe,
                    experiment.mean_max_drawdown_pct,
                    wf_json,
                    json.dumps(experiment.artifact_payload),
                    EXPERIMENT_REGISTRY_SCHEMA_VERSION,
                    experiment.notes,
                ),
            )

    def get_experiment(self, experiment_id: str) -> ExperimentRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM model_experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
        return _row_to_experiment(row) if row else None

    def list_experiments(
        self,
        asset_class: str | None = None,
        model_family: ModelFamily | None = None,
        limit: int = 50,
    ) -> list[ExperimentRecord]:
        query = "SELECT * FROM model_experiments"
        params: list[Any] = []
        clauses: list[str] = []
        if asset_class is not None:
            clauses.append("asset_class = ?")
            params.append(asset_class)
        if model_family is not None:
            clauses.append("model_family = ?")
            params.append(model_family.value)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_experiment(r) for r in rows]

    # ------------------------------------------------------------------
    # Manifests / Promotion
    # ------------------------------------------------------------------

    def promote_model(self, manifest: ModelPromotionManifest) -> None:
        """Persiste um manifesto de promoção.

        Guardião:
            Se status == CHAMPION, exige criteria_met=True. Qualquer tentativa de
            promover diretamente a CHAMPION sem critérios atendidos levanta ValueError.

        Para elevar CHALLENGER → CHAMPION, use promote_to_champion(model_id).
        """
        if manifest.status == ModelArtifactStatus.CHAMPION and not manifest.criteria_met:
            raise ValueError(
                f"Guardião: model_id={manifest.model_id!r} não pode ser promovido a "
                "CHAMPION sem criteria_met=True. "
                "Verifique os critérios de governança em WalkForwardValidator."
            )

        if manifest.status == ModelArtifactStatus.CHAMPION:
            self._retire_existing_champion(
                asset_class=manifest.asset_class,
                model_family=manifest.model_family,
                conn=None,
            )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO model_promotion_manifests (
                    manifest_id, experiment_id, model_id, model_family, asset_class,
                    status, promoted_at, promoted_by,
                    n_labeled_decisions, n_walk_forward_windows, criteria_met,
                    min_sharpe_oos, max_drawdown_oos_pct, champion_sharpe_at_promotion,
                    criteria_detail, artifact_payload, schema_version, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    manifest.manifest_id,
                    manifest.experiment_id,
                    manifest.model_id,
                    manifest.model_family.value,
                    manifest.asset_class,
                    manifest.status.value,
                    manifest.promoted_at.isoformat(),
                    manifest.promoted_by,
                    manifest.n_labeled_decisions,
                    manifest.n_walk_forward_windows,
                    int(manifest.criteria_met),
                    manifest.min_sharpe_oos,
                    manifest.max_drawdown_oos_pct,
                    manifest.champion_sharpe_at_promotion,
                    json.dumps(manifest.criteria_detail),
                    json.dumps(manifest.artifact_payload),
                    MODEL_REGISTRY_SCHEMA_VERSION,
                    manifest.notes,
                ),
            )

    def get_manifest(self, model_id: str) -> ModelPromotionManifest | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM model_promotion_manifests WHERE model_id = ?",
                (model_id,),
            ).fetchone()
        return _row_to_manifest(row) if row else None

    def get_champion(
        self, asset_class: str, model_family: ModelFamily
    ) -> ModelPromotionManifest | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM model_promotion_manifests
                WHERE asset_class = ? AND model_family = ? AND status = 'champion'
                ORDER BY promoted_at DESC LIMIT 1
                """,
                (asset_class, model_family.value),
            ).fetchone()
        return _row_to_manifest(row) if row else None

    def get_best_available(
        self, asset_class: str, model_family: ModelFamily
    ) -> ModelPromotionManifest | None:
        """Retorna o melhor modelo disponível na ordem: champion > challenger > shadow.

        Usado pelo shadow scorer em Fase 1: se não há campeão, usa o melhor modelo
        já registrado, ainda que em status provisório.

        Parâmetros:
            asset_class: Classe de ativo (ex: "FOREX").
            model_family: Família do modelo (ex: ModelFamily.SIGNAL_FILTER).

        Retorno:
            Manifesto do melhor modelo disponível, ou None quando nenhum existe.
        """
        for status in ("champion", "challenger", "shadow"):
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT * FROM model_promotion_manifests
                    WHERE asset_class = ? AND model_family = ? AND status = ?
                    ORDER BY promoted_at DESC LIMIT 1
                    """,
                    (asset_class, model_family.value, status),
                ).fetchone()
            if row is not None:
                return _row_to_manifest(row)
        return None

    def list_manifests(
        self,
        status: ModelArtifactStatus | None = None,
        asset_class: str | None = None,
        model_family: ModelFamily | None = None,
        limit: int = 50,
    ) -> list[ModelPromotionManifest]:
        query = "SELECT * FROM model_promotion_manifests"
        params: list[Any] = []
        clauses: list[str] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if asset_class is not None:
            clauses.append("asset_class = ?")
            params.append(asset_class)
        if model_family is not None:
            clauses.append("model_family = ?")
            params.append(model_family.value)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY promoted_at DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_manifest(r) for r in rows]

    def can_load_in_runtime(self, model_id: str) -> bool:
        """Retorna True apenas se o modelo é CHAMPION com criteria_met=True."""
        manifest = self.get_manifest(model_id)
        if manifest is None:
            return False
        return manifest.status == ModelArtifactStatus.CHAMPION and manifest.criteria_met

    def retire_model(self, model_id: str) -> None:
        """Marca o modelo como RETIRED."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE model_promotion_manifests SET status = 'retired' WHERE model_id = ?",
                (model_id,),
            )

    def promote_to_champion(self, model_id: str) -> None:
        """Eleva um CHALLENGER para CHAMPION (aprovação humana/explícita).

        Exige criteria_met=True. Retira o campeão anterior da mesma
        (asset_class, model_family) antes de promover o novo.

        Levanta:
            ValueError: Se model_id não for encontrado, já for CHAMPION, ou criteria_met=False.
        """
        manifest = self.get_manifest(model_id)
        if manifest is None:
            raise ValueError(f"Manifesto não encontrado para model_id={model_id!r}.")
        if manifest.status == ModelArtifactStatus.CHAMPION:
            raise ValueError(f"Modelo {model_id!r} já é CHAMPION.")
        if not manifest.criteria_met:
            raise ValueError(
                f"Guardião: model_id={model_id!r} não pode ser elevado a CHAMPION "
                "sem criteria_met=True."
            )
        self._retire_existing_champion(
            asset_class=manifest.asset_class,
            model_family=manifest.model_family,
            conn=None,
        )
        with self._connect() as conn:
            conn.execute(
                "UPDATE model_promotion_manifests SET status = 'champion' WHERE model_id = ?",
                (model_id,),
            )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _retire_existing_champion(
        self,
        asset_class: str,
        model_family: ModelFamily,
        conn: sqlite3.Connection | None,
    ) -> None:
        """Aposenta o campeão atual de (asset_class, model_family), se existir."""
        sql = """
            UPDATE model_promotion_manifests
            SET status = 'retired'
            WHERE asset_class = ? AND model_family = ? AND status = 'champion'
        """
        args = (asset_class, model_family.value)
        if conn is not None:
            conn.execute(sql, args)
        else:
            with self._connect() as c:
                c.execute(sql, args)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_database_schema(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS model_experiments (
                    experiment_id          TEXT PRIMARY KEY,
                    created_at             TEXT NOT NULL,
                    asset_class            TEXT NOT NULL,
                    model_family           TEXT NOT NULL,
                    n_labeled_decisions    INTEGER NOT NULL,
                    n_walk_forward_windows INTEGER NOT NULL,
                    mean_accuracy          REAL NOT NULL,
                    mean_sharpe            REAL,
                    mean_max_drawdown_pct  REAL,
                    walk_forward_metrics   TEXT NOT NULL,
                    artifact_payload       TEXT NOT NULL,
                    schema_version         INTEGER NOT NULL DEFAULT 1,
                    notes                  TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS model_promotion_manifests (
                    manifest_id                  TEXT NOT NULL,
                    experiment_id                TEXT NOT NULL,
                    model_id                     TEXT PRIMARY KEY,
                    model_family                 TEXT NOT NULL,
                    asset_class                  TEXT NOT NULL,
                    status                       TEXT NOT NULL,
                    promoted_at                  TEXT NOT NULL,
                    promoted_by                  TEXT NOT NULL,
                    n_labeled_decisions          INTEGER NOT NULL,
                    n_walk_forward_windows       INTEGER NOT NULL,
                    criteria_met                 INTEGER NOT NULL,
                    min_sharpe_oos               REAL,
                    max_drawdown_oos_pct         REAL,
                    champion_sharpe_at_promotion REAL,
                    criteria_detail              TEXT NOT NULL DEFAULT '{}',
                    artifact_payload             TEXT NOT NULL DEFAULT '{}',
                    schema_version               INTEGER NOT NULL DEFAULT 1,
                    notes                        TEXT NOT NULL DEFAULT ''
                )
                """
            )
