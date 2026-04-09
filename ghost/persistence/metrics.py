"""Este módulo faz persistência e consulta de métricas em SQLite e não manipula estado operacional transitório do agente.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from ghost.config.settings import (
    BREAKEVEN_PNL_THRESHOLD,
    CALIBRATION_RUNS_SCHEMA_VERSION,
    CANONICAL_DECISIONS_SCHEMA_VERSION,
    CANONICAL_ORDERS_SCHEMA_VERSION,
    CANONICAL_TRADES_SCHEMA_VERSION,
    CONFLUENCE_PROFILE_SCHEMA_VERSION,
    DATABASE_SCHEMA_VERSION,
    DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION,
    LABELED_DECISIONS_SCHEMA_VERSION,
    METRICS_DB_NAME,
    RUNTIME_EVENTS_SCHEMA_VERSION,
    CHALLENGER_LOG_SCHEMA_VERSION,
    ROLLBACK_LOG_SCHEMA_VERSION,
    SHADOW_PREDICTIONS_SCHEMA_VERSION,
    RANKER_LOG_SCHEMA_VERSION,
)
from ghost.core.models import (
    CalibrationRunComparison,
    CalibrationRunRecord,
    CanonicalDecision,
    CanonicalOrder,
    CanonicalTrade,
    ComparativeReport,
    CycleMetric,
    DataSource,
    DecisionFeatureSnapshot,
    DecisionLabel,
    LabeledDecision,
    PnLReport,
    RuntimeEvent,
    SymbolConfluenceProfile,
    SymbolPnL,
    TradeMetric,
)


@dataclass
class SqliteMetricsRepository:
    """Repositório SQLite para métricas de ciclo e trade."""

    base_path: Path

    def __post_init__(self) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base_path / METRICS_DB_NAME
        self._ensure_database_schema()
        # WAL mode: permite leituras simultâneas sem bloquear writers e reduz overhead por conexão
        with sqlite3.connect(self.database_path) as _conn:
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA synchronous=NORMAL")

    def record_trade_metric(self, trade_metric: TradeMetric) -> None:
        """Persiste uma métrica consolidada de trade encerrado.

        Parâmetros:
            trade_metric: Métrica completa do trade encerrado.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO trade_metrics (
                    symbol, direction, lot_size, entry_price, exit_price, pnl,
                    pnl_pct, duration_minutes, exit_reason, cycle_id, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade_metric.symbol,
                    trade_metric.direction,
                    trade_metric.lot_size,
                    trade_metric.entry_price,
                    trade_metric.exit_price,
                    trade_metric.pnl,
                    trade_metric.pnl_pct,
                    trade_metric.duration_minutes,
                    trade_metric.exit_reason,
                    trade_metric.cycle_id,
                    trade_metric.timestamp.astimezone(UTC).isoformat(),
                ),
            )

    def has_trade_near_timestamp(self, symbol: str, direction: str, timestamp: datetime, tolerance_sec: int = 90) -> bool:
        """Verifica se já existe um trade registrado próximo ao timestamp informado.

        Usado para deduplicação no sync do histórico MT5, evitando duplicatas
        a cada restart do bot. Usa tolerância de ±tolerance_sec segundos.
        """
        ts = timestamp.astimezone(UTC)
        from_ts = (ts.timestamp() - tolerance_sec)
        to_ts = (ts.timestamp() + tolerance_sec)
        with sqlite3.connect(self.database_path) as conn:
            # Compara via UNIXEPOCH(timestamp) para aceitar qualquer formato ISO
            row = conn.execute(
                """
                SELECT 1 FROM trade_metrics
                WHERE symbol = ? AND direction = ?
                AND CAST(UNIXEPOCH(timestamp) AS REAL) BETWEEN ? AND ?
                LIMIT 1
                """,
                (symbol, direction, from_ts, to_ts),
            ).fetchone()
        return row is not None

    def list_trade_metrics(
        self,
        start_dt: datetime | None = None,
        end_dt: datetime | None = None,
        limit: int = 2000,
    ) -> list[TradeMetric]:
        """Lista trade_metrics com filtro opcional de período.

        Parâmetros:
            start_dt: Início inclusivo do período (UTC).
            end_dt: Fim inclusivo do período (UTC).
            limit: Máximo de registros retornados.

        Retorno:
            Lista de TradeMetric do mais recente para o mais antigo.
        """
        conditions: list[str] = []
        parameters: list[Any] = []
        if start_dt is not None:
            conditions.append("timestamp >= ?")
            parameters.append(start_dt.astimezone(UTC).isoformat())
        if end_dt is not None:
            conditions.append("timestamp <= ?")
            parameters.append(end_dt.astimezone(UTC).isoformat())
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        parameters.append(limit)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT symbol, direction, lot_size, entry_price, exit_price,
                       pnl, pnl_pct, duration_minutes, exit_reason, cycle_id, timestamp
                FROM trade_metrics
                {where_clause}
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        result = []
        for row in rows:
            try:
                ts = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=UTC)
            except Exception:
                ts = datetime.now(tz=UTC)
            result.append(TradeMetric(
                symbol=row["symbol"],
                direction=row["direction"],
                lot_size=float(row["lot_size"]),
                entry_price=float(row["entry_price"]),
                exit_price=float(row["exit_price"]),
                pnl=float(row["pnl"]),
                pnl_pct=float(row["pnl_pct"]),
                duration_minutes=float(row["duration_minutes"]),
                exit_reason=row["exit_reason"],
                cycle_id=row["cycle_id"],
                timestamp=ts,
            ))
        return result

    def record_cycle_metric(self, cycle_metric: CycleMetric) -> None:
        """Persiste a métrica resumida de um ciclo do agente.

        Parâmetros:
            cycle_metric: Métrica consolidada do ciclo.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO cycle_metrics (
                    cycle_id, timestamp, analyzed_symbols, attempted_orders,
                    executed_orders, active_filters, module_errors
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_metric.cycle_id,
                    cycle_metric.timestamp.astimezone(UTC).isoformat(),
                    cycle_metric.analyzed_symbols,
                    cycle_metric.attempted_orders,
                    cycle_metric.executed_orders,
                    json.dumps(cycle_metric.active_filters, ensure_ascii=False),
                    json.dumps(cycle_metric.module_errors, ensure_ascii=False),
                ),
            )

    def record_runtime_event(self, runtime_event: RuntimeEvent) -> None:
        """Persiste um evento versionado da trilha de dados operacional.

        Parâmetros:
            runtime_event: Evento consolidado do runtime.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO runtime_events (
                    event_type, event_version, timestamp, cycle_id, symbol, payload
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    runtime_event.event_type,
                    runtime_event.event_version,
                    runtime_event.timestamp.astimezone(UTC).isoformat(),
                    runtime_event.cycle_id,
                    runtime_event.symbol,
                    json.dumps(runtime_event.payload, ensure_ascii=False),
                ),
            )

    def record_canonical_decision(self, decision: CanonicalDecision) -> None:
        """Persiste uma decisão canônica do pipeline.

        Parâmetros:
            decision: Entidade canônica da decisão tomada no ciclo.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO canonical_decisions (
                    decision_id, cycle_id, symbol, data_source,
                    signal, reason, opportunity_score, market_status,
                    strategy_name, decided_at, confluence_score,
                    market_regime, ranking_position, rationale
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.decision_id,
                    decision.cycle_id,
                    decision.symbol,
                    decision.data_source.value,
                    decision.signal,
                    decision.reason,
                    decision.opportunity_score,
                    decision.market_status,
                    decision.strategy_name,
                    decision.decided_at.astimezone(UTC).isoformat(),
                    decision.confluence_score,
                    decision.market_regime,
                    decision.ranking_position,
                    json.dumps(decision.rationale, ensure_ascii=False),
                ),
            )

    def record_canonical_order(self, order: CanonicalOrder) -> None:
        """Persiste uma ordem canônica enviada ao corretor.

        Parâmetros:
            order: Entidade canônica da ordem enviada.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO canonical_orders (
                    order_id, decision_id, ticket, symbol, side,
                    lot_size, requested_price, stop_loss_price, take_profit_price,
                    status, data_source, cycle_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order.order_id,
                    order.decision_id,
                    order.ticket,
                    order.symbol,
                    order.side,
                    order.lot_size,
                    order.requested_price,
                    order.stop_loss_price,
                    order.take_profit_price,
                    order.status,
                    order.data_source.value,
                    order.cycle_id,
                    order.created_at.astimezone(UTC).isoformat(),
                ),
            )

    def record_canonical_trade(self, trade: CanonicalTrade) -> None:
        """Persiste um trade canônico fechado.

        Parâmetros:
            trade: Entidade canônica do trade encerrado.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO canonical_trades (
                    trade_id, order_id, decision_id, ticket, symbol, side,
                    lot_size, entry_price, exit_price, pnl, pnl_pct,
                    duration_minutes, exit_reason, data_source, cycle_id,
                    opened_at, closed_at, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade.trade_id,
                    trade.order_id,
                    trade.decision_id,
                    trade.ticket,
                    trade.symbol,
                    trade.side,
                    trade.lot_size,
                    trade.entry_price,
                    trade.exit_price,
                    trade.pnl,
                    trade.pnl_pct,
                    trade.duration_minutes,
                    trade.exit_reason,
                    trade.data_source.value,
                    trade.cycle_id,
                    trade.opened_at.astimezone(UTC).isoformat(),
                    trade.closed_at.astimezone(UTC).isoformat(),
                    trade.notes,
                ),
            )

    def get_canonical_order_by_ticket(self, ticket: int) -> CanonicalOrder | None:
        """Retorna a ordem canônica associada a um ticket MT5.

        Parâmetros:
            ticket: Ticket MT5 da ordem.

        Retorno:
            A ordem canônica correspondente ou None quando inexistente.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT order_id, decision_id, ticket, symbol, side,
                       lot_size, requested_price, stop_loss_price, take_profit_price,
                       status, data_source, cycle_id, created_at
                FROM canonical_orders
                WHERE ticket = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (ticket,),
            ).fetchone()
        if row is None:
            return None
        return CanonicalOrder(
            order_id=str(row["order_id"]),
            decision_id=None if row["decision_id"] is None else str(row["decision_id"]),
            ticket=None if row["ticket"] is None else int(row["ticket"]),
            symbol=str(row["symbol"]),
            side=str(row["side"]),
            lot_size=float(row["lot_size"]),
            requested_price=float(row["requested_price"]),
            stop_loss_price=float(row["stop_loss_price"]),
            take_profit_price=float(row["take_profit_price"]),
            status=str(row["status"]),
            data_source=DataSource(str(row["data_source"])),
            cycle_id=str(row["cycle_id"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
        )

    def list_canonical_trades(
        self,
        data_source: DataSource | None = None,
        start_dt: datetime | None = None,
        end_dt: datetime | None = None,
        limit: int = 200,
    ) -> list[CanonicalTrade]:
        """Lista trades canônicos com filtros opcionais por fonte, período e quantidade.

        Parâmetros:
            data_source: Filtro opcional de origem dos dados.
            start_dt: Início inclusivo do período.
            end_dt: Fim inclusivo do período.
            limit: Máximo de registros retornados.

        Retorno:
            Lista de CanonicalTrade do mais recente para o mais antigo.
        """

        conditions: list[str] = []
        parameters: list[Any] = []
        if data_source is not None:
            conditions.append("data_source = ?")
            parameters.append(data_source.value)
        if start_dt is not None:
            conditions.append("closed_at >= ?")
            parameters.append(start_dt.astimezone(UTC).isoformat())
        if end_dt is not None:
            conditions.append("closed_at <= ?")
            parameters.append(end_dt.astimezone(UTC).isoformat())
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        parameters.append(limit)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT trade_id, order_id, decision_id, ticket, symbol, side,
                       lot_size, entry_price, exit_price, pnl, pnl_pct,
                       duration_minutes, exit_reason, data_source, cycle_id,
                       opened_at, closed_at, notes
                FROM canonical_trades
                {where_clause}
                ORDER BY closed_at DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [_row_to_canonical_trade(row) for row in rows]

    def get_canonical_pnl_report(
        self,
        data_source: DataSource,
        start_dt: datetime,
        end_dt: datetime,
    ) -> PnLReport:
        """Gera relatório de PnL a partir de trades canônicos de uma única fonte.

        Parâmetros:
            data_source: Origem dos dados que será incluída no relatório.
            start_dt: Início inclusivo do período.
            end_dt: Fim inclusivo do período.

        Retorno:
            PnLReport consolidado para a fonte e período especificados.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT symbol, pnl
                FROM canonical_trades
                WHERE data_source = ?
                AND closed_at >= ?
                AND closed_at <= ?
                ORDER BY closed_at ASC
                """,
                (
                    data_source.value,
                    start_dt.astimezone(UTC).isoformat(),
                    end_dt.astimezone(UTC).isoformat(),
                ),
            ).fetchall()

        total_pnl = 0.0
        wins = 0
        losses = 0
        by_symbol_pnl: dict[str, list[float]] = {}

        for row in rows:
            pnl = float(row["pnl"])
            symbol = str(row["symbol"])
            total_pnl += pnl
            if pnl > 0:
                wins += 1
            else:
                losses += 1
            by_symbol_pnl.setdefault(symbol, []).append(pnl)

        total_trades = wins + losses
        win_rate = round((wins / total_trades * 100.0) if total_trades > 0 else 0.0, 2)
        avg_pnl = round((total_pnl / total_trades) if total_trades > 0 else 0.0, 6)

        symbol_pnl: dict[str, SymbolPnL] = {}
        for symbol, pnls in by_symbol_pnl.items():
            sym_wins = sum(1 for p in pnls if p > 0)
            sym_losses = len(pnls) - sym_wins
            sym_total = sum(pnls)
            sym_count = len(pnls)
            symbol_pnl[symbol] = SymbolPnL(
                symbol=symbol,
                total_trades=sym_count,
                wins=sym_wins,
                losses=sym_losses,
                win_rate_pct=round((sym_wins / sym_count * 100.0) if sym_count > 0 else 0.0, 2),
                total_pnl=round(sym_total, 6),
                avg_pnl=round(sym_total / sym_count if sym_count > 0 else 0.0, 6),
            )

        return PnLReport(
            generated_at=datetime.now(tz=UTC),
            data_source=data_source,
            period_start=start_dt,
            period_end=end_dt,
            total_trades=total_trades,
            wins=wins,
            losses=losses,
            win_rate_pct=win_rate,
            total_pnl=round(total_pnl, 6),
            avg_pnl=avg_pnl,
            by_symbol=symbol_pnl,
        )

    def reconcile_from_legacy_trade_metrics(self) -> int:
        """Migra registros de trade_metrics para canonical_trades com data_source=legacy.

        Cria uma entrada canônica para cada trade ainda não representado na tabela
        canonical_trades. O critério de deduplicação é cycle_id + symbol + timestamp.

        Parâmetros:
            Nenhum.

        Retorno:
            Número de registros canônicos criados.
        """

        with sqlite3.connect(self.database_path) as connection:
            rows = connection.execute(
                """
                SELECT tm.symbol, tm.direction, tm.lot_size, tm.entry_price,
                       tm.exit_price, tm.pnl, tm.pnl_pct, tm.duration_minutes,
                       tm.exit_reason, tm.cycle_id, tm.timestamp
                FROM trade_metrics tm
                WHERE NOT EXISTS (
                    SELECT 1 FROM canonical_trades ct
                    WHERE ct.cycle_id = tm.cycle_id
                    AND ct.symbol = tm.symbol
                    AND ct.closed_at = tm.timestamp
                )
                """
            ).fetchall()

        created = 0
        for row in rows:
            closed_at = datetime.fromisoformat(str(row[10]))
            duration_minutes = float(row[7])
            opened_at = closed_at - timedelta(minutes=duration_minutes)
            trade_id = f"trd-leg-{uuid4().hex}"
            try:
                with sqlite3.connect(self.database_path) as connection:
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO canonical_trades (
                            trade_id, order_id, decision_id, ticket, symbol, side,
                            lot_size, entry_price, exit_price, pnl, pnl_pct,
                            duration_minutes, exit_reason, data_source, cycle_id,
                            opened_at, closed_at, notes
                        ) VALUES (?, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            trade_id,
                            str(row[0]),
                            str(row[1]),
                            float(row[2]),
                            float(row[3]),
                            float(row[4]),
                            float(row[5]),
                            float(row[6]),
                            duration_minutes,
                            str(row[8]),
                            DataSource.LEGACY.value,
                            str(row[9]),
                            opened_at.astimezone(UTC).isoformat(),
                            closed_at.astimezone(UTC).isoformat(),
                            "migrado_de_trade_metrics",
                        ),
                    )
                created += 1
            except Exception:
                pass

        return created

    def list_runtime_events(self, event_type: str | None = None, limit: int = 50) -> list[RuntimeEvent]:
        """Lista eventos versionados recentes da trilha de dados operacional.

        Parâmetros:
            event_type: Tipo opcional de evento para filtrar a consulta.
            limit: Quantidade máxima de eventos retornados.

        Retorno:
            Uma lista de RuntimeEvent ordenada do mais recente para o mais antigo.
        """

        query = "SELECT event_type, event_version, timestamp, cycle_id, symbol, payload FROM runtime_events"
        parameters: tuple[Any, ...] = ()
        if event_type is not None:
            query += " WHERE event_type = ?"
            parameters = (event_type,)
        query += " ORDER BY timestamp DESC LIMIT ?"
        parameters = (*parameters, limit)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(query, parameters).fetchall()
        return [
            RuntimeEvent(
                event_type=str(row["event_type"]),
                event_version=int(row["event_version"]),
                timestamp=datetime.fromisoformat(str(row["timestamp"])),
                cycle_id=None if row["cycle_id"] is None else str(row["cycle_id"]),
                symbol=None if row["symbol"] is None else str(row["symbol"]),
                payload=json.loads(str(row["payload"])),
            )
            for row in rows
        ]

    def upsert_confluence_profile(self, profile: SymbolConfluenceProfile) -> None:
        """Cria ou atualiza um perfil calibrado de confluência por símbolo.

        Parâmetros:
            profile: Perfil calibrado a ser persistido.

        Retorno:
            Nenhum.
        """

        updated_at = (profile.updated_at or datetime.now(tz=UTC)).astimezone(UTC).isoformat()
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO confluence_profiles (
                    symbol, profile_version, updated_at, source,
                    threshold_trending, threshold_ranging, threshold_volatile,
                    weights_trending, weights_ranging, weights_volatile,
                    calibration_score, metrics
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile.symbol,
                    CONFLUENCE_PROFILE_SCHEMA_VERSION,
                    updated_at,
                    profile.source,
                    profile.threshold_trending,
                    profile.threshold_ranging,
                    profile.threshold_volatile,
                    json.dumps(profile.weights_trending, ensure_ascii=False),
                    json.dumps(profile.weights_ranging, ensure_ascii=False),
                    json.dumps(profile.weights_volatile, ensure_ascii=False),
                    profile.calibration_score,
                    json.dumps(profile.metrics, ensure_ascii=False),
                ),
            )

    def record_calibration_run(self, calibration_run: CalibrationRunRecord) -> None:
        """Persiste uma rodada completa de calibração para auditoria futura.

        Parâmetros:
            calibration_run: Rodada consolidada de calibração a ser persistida.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO calibration_runs (
                    run_id, generated_at, days, initial_balance, symbols, candidate_count, payload
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    calibration_run.run_id,
                    calibration_run.generated_at.astimezone(UTC).isoformat(),
                    calibration_run.days,
                    calibration_run.initial_balance,
                    json.dumps(calibration_run.symbols, ensure_ascii=False),
                    calibration_run.candidate_count,
                    json.dumps(calibration_run.payload, ensure_ascii=False),
                ),
            )

    def list_calibration_runs(self, limit: int = 20) -> list[CalibrationRunRecord]:
        """Lista as rodadas de calibração persistidas mais recentes.

        Parâmetros:
            limit: Quantidade máxima de rodadas retornadas.

        Retorno:
            Uma lista de CalibrationRunRecord do mais recente para o mais antigo.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT run_id, generated_at, days, initial_balance, symbols, candidate_count, payload
                FROM calibration_runs
                ORDER BY generated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            CalibrationRunRecord(
                run_id=str(row["run_id"]),
                generated_at=datetime.fromisoformat(str(row["generated_at"])),
                days=int(row["days"]),
                initial_balance=float(row["initial_balance"]),
                symbols=tuple(json.loads(str(row["symbols"]))),
                candidate_count=int(row["candidate_count"]),
                payload=json.loads(str(row["payload"])),
            )
            for row in rows
        ]

    def get_symbol_confluence_profile(self, symbol: str) -> SymbolConfluenceProfile | None:
        """Retorna o perfil calibrado persistido para um símbolo.

        Parâmetros:
            symbol: Símbolo consultado.

        Retorno:
            O perfil calibrado persistido ou None quando inexistente.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT symbol, source, threshold_trending, threshold_ranging, threshold_volatile,
                       weights_trending, weights_ranging, weights_volatile, calibration_score, metrics, updated_at
                FROM confluence_profiles
                WHERE symbol = ?
                """,
                (symbol,),
            ).fetchone()
        if row is None:
            return None
        return SymbolConfluenceProfile(
            symbol=str(row["symbol"]),
            source=str(row["source"]),
            threshold_trending=float(row["threshold_trending"]),
            threshold_ranging=float(row["threshold_ranging"]),
            threshold_volatile=float(row["threshold_volatile"]),
            weights_trending=json.loads(str(row["weights_trending"])),
            weights_ranging=json.loads(str(row["weights_ranging"])),
            weights_volatile=json.loads(str(row["weights_volatile"])),
            calibration_score=float(row["calibration_score"]),
            metrics=json.loads(str(row["metrics"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    def get_all_confluence_profiles(self) -> dict[str, SymbolConfluenceProfile]:
        """Retorna todos os perfis calibrados persistidos.

        Parâmetros:
            Nenhum.

        Retorno:
            Um dicionário indexado por símbolo com todos os perfis calibrados.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT symbol, source, threshold_trending, threshold_ranging, threshold_volatile,
                       weights_trending, weights_ranging, weights_volatile, calibration_score, metrics, updated_at
                FROM confluence_profiles
                ORDER BY symbol ASC
                """
            ).fetchall()
        return {
            str(row["symbol"]): SymbolConfluenceProfile(
                symbol=str(row["symbol"]),
                source=str(row["source"]),
                threshold_trending=float(row["threshold_trending"]),
                threshold_ranging=float(row["threshold_ranging"]),
                threshold_volatile=float(row["threshold_volatile"]),
                weights_trending=json.loads(str(row["weights_trending"])),
                weights_ranging=json.loads(str(row["weights_ranging"])),
                weights_volatile=json.loads(str(row["weights_volatile"])),
                calibration_score=float(row["calibration_score"]),
                metrics=json.loads(str(row["metrics"])),
                updated_at=datetime.fromisoformat(str(row["updated_at"])),
            )
            for row in rows
        }

    def get_session_summary(self, session_date: date | None = None) -> dict[str, Any]:
        """Retorna um resumo consolidado dos KPIs do dia.

        Parâmetros:
            session_date: Data de referência opcional. Quando omitida, usa a data UTC atual.

        Retorno:
            Um dicionário com KPIs de trades e ciclos da sessão.
        """

        session_date = session_date or datetime.now(tz=UTC).date()
        date_prefix = session_date.isoformat()
        with sqlite3.connect(self.database_path) as connection:
            trade_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total_trades,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                    COALESCE(SUM(pnl), 0.0) AS total_pnl,
                    COALESCE(AVG(pnl), 0.0) AS average_pnl,
                    COALESCE(AVG(duration_minutes), 0.0) AS average_duration_minutes
                FROM trade_metrics
                WHERE timestamp LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
            cycle_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total_cycles,
                    COALESCE(SUM(analyzed_symbols), 0) AS analyzed_symbols,
                    COALESCE(SUM(attempted_orders), 0) AS attempted_orders,
                    COALESCE(SUM(executed_orders), 0) AS executed_orders
                FROM cycle_metrics
                WHERE timestamp LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
            event_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total_events,
                    SUM(CASE WHEN event_type = 'ranking_budget_blocked' THEN 1 ELSE 0 END) AS budget_blocked_events
                FROM runtime_events
                WHERE timestamp LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
            calibration_row = connection.execute(
                """
                SELECT COUNT(*) AS total_runs
                FROM calibration_runs
                WHERE generated_at LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
            profile_row = connection.execute("SELECT COUNT(*) AS total_profiles FROM confluence_profiles").fetchone()
        total_trades = int(trade_row[0] or 0)
        wins = int(trade_row[1] or 0)
        losses = int(trade_row[2] or 0)
        win_rate = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
        return {
            "session_date": date_prefix,
            "total_trades": total_trades,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": round(win_rate, 2),
            "total_pnl": float(trade_row[3] or 0.0),
            "average_pnl": float(trade_row[4] or 0.0),
            "average_duration_minutes": float(trade_row[5] or 0.0),
            "total_cycles": int(cycle_row[0] or 0),
            "analyzed_symbols": int(cycle_row[1] or 0),
            "attempted_orders": int(cycle_row[2] or 0),
            "executed_orders": int(cycle_row[3] or 0),
            "decision_events": int(event_row[0] or 0),
            "budget_blocked_events": int(event_row[1] or 0),
            "calibrated_symbols": int(profile_row[0] or 0),
            "calibration_rounds": int(calibration_row[0] or 0),
        }

    def record_decision_feature_snapshot(self, snapshot: DecisionFeatureSnapshot) -> None:
        """Persiste o vetor de features capturado no momento de uma decisão.

        Parâmetros:
            snapshot: Snapshot de features a ser persistido.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO decision_feature_snapshots (
                    snapshot_id, decision_id, symbol, cycle_id, schema_version, captured_at,
                    rsi_value, atr_pct, volume_ratio, ema_fast_atr_distance, slow_ema_slope,
                    short_momentum_pct, trend, market_regime, confluence_score, signal, confidence,
                    asset_class, strategy_family, near_key_level, rejection_signal,
                    composite_rank_score, extra_features
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.snapshot_id,
                    snapshot.decision_id,
                    snapshot.symbol,
                    snapshot.cycle_id,
                    snapshot.schema_version,
                    snapshot.captured_at.astimezone(UTC).isoformat(),
                    snapshot.rsi_value,
                    snapshot.atr_pct,
                    snapshot.volume_ratio,
                    snapshot.ema_fast_atr_distance,
                    snapshot.slow_ema_slope,
                    snapshot.short_momentum_pct,
                    snapshot.trend,
                    snapshot.market_regime,
                    snapshot.confluence_score,
                    snapshot.signal,
                    snapshot.confidence,
                    snapshot.asset_class,
                    snapshot.strategy_family,
                    1 if snapshot.near_key_level else 0,
                    1 if snapshot.rejection_signal else 0,
                    snapshot.composite_rank_score,
                    json.dumps(snapshot.extra_features, ensure_ascii=False),
                ),
            )

    def get_decision_feature_snapshot(self, decision_id: str) -> DecisionFeatureSnapshot | None:
        """Retorna o snapshot de features associado a uma decisão.

        Parâmetros:
            decision_id: Identificador da decisão canônica.

        Retorno:
            O snapshot persistido ou None quando inexistente.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT snapshot_id, decision_id, symbol, cycle_id, schema_version, captured_at,
                       rsi_value, atr_pct, volume_ratio, ema_fast_atr_distance, slow_ema_slope,
                       short_momentum_pct, trend, market_regime, confluence_score, signal, confidence,
                       asset_class, strategy_family, near_key_level, rejection_signal,
                       composite_rank_score, extra_features
                FROM decision_feature_snapshots
                WHERE decision_id = ?
                LIMIT 1
                """,
                (decision_id,),
            ).fetchone()
        if row is None:
            return None
        return _row_to_feature_snapshot(row)

    def label_decision(
        self,
        decision_id: str,
        label: DecisionLabel,
        reason: str = "",
    ) -> None:
        """Aplica ou substitui o rótulo de uma decisão canônica.

        Parâmetros:
            decision_id: Identificador da decisão a rotular.
            label: Rótulo supervisionado a aplicar.
            reason: Texto descritivo do motivo do rótulo.

        Retorno:
            Nenhum.
        """

        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO labeled_decisions (decision_id, label, label_reason, labeled_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    decision_id,
                    label.value,
                    reason,
                    datetime.now(tz=UTC).isoformat(),
                ),
            )

    def list_labeled_decisions(
        self,
        label: DecisionLabel | None = None,
        symbol: str | None = None,
        limit: int = 200,
    ) -> list[LabeledDecision]:
        """Lista decisões rotuladas com snapshot de features anexado quando disponível.

        Parâmetros:
            label: Filtro opcional por rótulo.
            symbol: Filtro opcional por símbolo (requer snapshot vinculado).
            limit: Quantidade máxima de registros retornados.

        Retorno:
            Lista de LabeledDecision do mais recente para o mais antigo.
        """

        conditions: list[str] = []
        parameters: list[Any] = []
        if label is not None:
            conditions.append("ld.label = ?")
            parameters.append(label.value)
        if symbol is not None:
            conditions.append("dfs.symbol = ?")
            parameters.append(symbol)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        parameters.append(limit)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT ld.decision_id, ld.label, ld.label_reason, ld.labeled_at,
                       dfs.snapshot_id, dfs.symbol, dfs.cycle_id, dfs.schema_version, dfs.captured_at,
                       dfs.rsi_value, dfs.atr_pct, dfs.volume_ratio, dfs.ema_fast_atr_distance,
                       dfs.slow_ema_slope, dfs.short_momentum_pct, dfs.trend, dfs.market_regime,
                       dfs.confluence_score, dfs.signal, dfs.confidence, dfs.asset_class,
                       dfs.strategy_family, dfs.near_key_level, dfs.rejection_signal,
                       dfs.composite_rank_score, dfs.extra_features
                FROM labeled_decisions ld
                LEFT JOIN decision_feature_snapshots dfs ON dfs.decision_id = ld.decision_id
                {where_clause}
                ORDER BY ld.labeled_at DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        result: list[LabeledDecision] = []
        for row in rows:
            snapshot: DecisionFeatureSnapshot | None = None
            if row["snapshot_id"] is not None:
                snapshot = _row_to_feature_snapshot(row)
            result.append(
                LabeledDecision(
                    decision_id=str(row["decision_id"]),
                    label=DecisionLabel(str(row["label"])),
                    label_reason=str(row["label_reason"]),
                    labeled_at=datetime.fromisoformat(str(row["labeled_at"])),
                    snapshot=snapshot,
                )
            )
        return result

    def record_shadow_prediction(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_family: str,
        model_probability: float,
        latency_ms: float,
        opportunity_score: float,
        signal: str,
    ) -> None:
        """Persiste uma predição do shadow scorer para análise futura.

        Parâmetros:
            decision_id: Identificador da decisão canônica avaliada.
            cycle_id: Ciclo em que a predição foi gerada.
            symbol: Par de moedas (ex: EURUSD).
            asset_class: Classe de ativo (ex: FOREX).
            model_version: Versão do modelo usado (ex: "baseline" ou model_id).
            model_family: Família do modelo (ex: "signal_filter").
            model_probability: Probabilidade de WIN predita (0 a 1).
            latency_ms: Tempo de inferência em milissegundos.
            opportunity_score: Score heurístico original da decisão.
            signal: Sinal da decisão (ex: "buy", "neutral").

        Retorno:
            Nenhum.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO shadow_predictions (
                    decision_id, cycle_id, symbol, asset_class,
                    model_version, model_family, model_probability,
                    latency_ms, opportunity_score, signal, predicted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    cycle_id,
                    symbol,
                    asset_class,
                    model_version,
                    model_family,
                    model_probability,
                    latency_ms,
                    opportunity_score,
                    signal,
                    datetime.now(tz=UTC).isoformat(),
                ),
            )

    def get_shadow_predictions_for_analysis(
        self,
        symbol: str | None = None,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """Retorna predições shadow com rótulo real quando disponível.

        Parâmetros:
            symbol: Filtro opcional por símbolo.
            limit: Quantidade máxima de linhas retornadas.

        Retorno:
            Lista de dicionários com campos de shadow_predictions + label (nullable).
        """
        where = "WHERE sp.symbol = ?" if symbol else ""
        params: list[Any] = ([symbol] if symbol else []) + [limit]
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT sp.*, ld.label AS actual_label
                FROM shadow_predictions sp
                LEFT JOIN labeled_decisions ld ON ld.decision_id = sp.decision_id
                {where}
                ORDER BY sp.predicted_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def record_challenger_log(
        self,
        decision_id: str,
        cycle_id: str,
        symbol: str,
        asset_class: str,
        model_version: str,
        model_probability: float,
        original_score: float,
        adjusted_score: float,
        k_value: float,
        adjustment_active: bool,
        decision_source: str,
    ) -> None:
        """Persiste entrada do challenger log para análise de contrafactual.

        Parâmetros:
            decision_id: Decisão avaliada.
            cycle_id: Ciclo de origem.
            symbol: Par de moedas.
            asset_class: Classe de ativo (ex: FOREX).
            model_version: Versão do modelo (ex: "shadow:79bfc34f").
            model_probability: Probabilidade de WIN predita.
            original_score: Score heurístico original (opportunity_score).
            adjusted_score: Score após ajuste challenger (= original quando inactive).
            k_value: Peso k usado na fórmula.
            adjustment_active: True quando modelo é CHALLENGER/CHAMPION ativo.
            decision_source: "heuristic" ou "model_assisted".

        Retorno:
            Nenhum.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO challenger_log (
                    decision_id, cycle_id, symbol, asset_class,
                    model_version, model_probability, original_score,
                    adjusted_score, k_value, adjustment_active,
                    decision_source, logged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    cycle_id,
                    symbol,
                    asset_class,
                    model_version,
                    model_probability,
                    original_score,
                    adjusted_score,
                    k_value,
                    1 if adjustment_active else 0,
                    decision_source,
                    datetime.now(tz=UTC).isoformat(),
                ),
            )

    def get_challenger_log_for_analysis(
        self,
        symbol: str | None = None,
        adjustment_active_only: bool = False,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """Retorna entradas do challenger log com rótulo real quando disponível.

        Parâmetros:
            symbol: Filtro opcional por símbolo.
            adjustment_active_only: Retorna apenas registros com adjustment_active=1.
            limit: Quantidade máxima de linhas retornadas.

        Retorno:
            Lista de dicionários com campos de challenger_log + actual_label (nullable).
        """
        clauses: list[str] = []
        params: list[Any] = []
        if symbol is not None:
            clauses.append("cl.symbol = ?")
            params.append(symbol)
        if adjustment_active_only:
            clauses.append("cl.adjustment_active = 1")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT cl.*, ld.label AS actual_label
                FROM challenger_log cl
                LEFT JOIN labeled_decisions ld ON ld.decision_id = cl.decision_id
                {where}
                ORDER BY cl.logged_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def record_rollback_event(
        self,
        trigger: str,
        detail: str,
        should_rollback: bool,
        checked_at: datetime,
    ) -> None:
        """Registra o resultado de uma verificação de rollback.

        Parâmetros:
            trigger: Nome do trigger (RollbackTrigger.value).
            detail: Mensagem de diagnóstico do gatilho.
            should_rollback: True quando rollback foi ativado.
            checked_at: Momento da verificação.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO rollback_log (trigger, detail, should_rollback, checked_at)
                VALUES (?, ?, ?, ?)
                """,
                (trigger, detail, int(should_rollback), checked_at.isoformat()),
            )

    def get_rollback_events(self, limit: int = 200) -> list[dict[str, Any]]:
        """Retorna os eventos de rollback mais recentes.

        Parâmetros:
            limit: Quantidade máxima de linhas retornadas.

        Retorno:
            Lista de dicionários com campos de rollback_log.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM rollback_log ORDER BY checked_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_ranker_log(
        self,
        cycle_id: str,
        symbol: str,
        original_rank: int,
        ml_rank: int,
        opportunity_score: float,
        ml_score: float,
        model_probability: float,
        model_version: str,
        blend_active: bool,
        logged_at: datetime,
    ) -> None:
        """Registra uma decisão do ranker para rastreabilidade.

        Parâmetros:
            cycle_id: Identificador do ciclo de execução.
            symbol: Símbolo analisado.
            original_rank: Posição original pelo opportunity_score.
            ml_rank: Nova posição após reordenação por ml_score.
            opportunity_score: Score heurístico original.
            ml_score: Score blend final (heurística + ml).
            model_probability: Probabilidade bruta retornada pelo modelo.
            model_version: Identificador da versão do modelo usado.
            blend_active: True se o blend foi ativado (modelo válido disponível).
            logged_at: Momento do registro.

        Retorno:
            None.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO ranker_log
                    (cycle_id, symbol, original_rank, ml_rank, opportunity_score,
                     ml_score, model_probability, model_version, blend_active, logged_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    symbol,
                    original_rank,
                    ml_rank,
                    opportunity_score,
                    ml_score,
                    model_probability,
                    model_version,
                    int(blend_active),
                    logged_at.isoformat(),
                ),
            )

    def get_ranker_log_for_analysis(self, limit: int = 500) -> list[dict[str, Any]]:
        """Retorna os registros do ranker para análise de eficácia da reordenação.

        Parâmetros:
            limit: Quantidade máxima de linhas retornadas.

        Retorno:
            Lista de dicionários com campos de ranker_log.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM ranker_log ORDER BY logged_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def auto_label_decisions_from_trades(
        self,
        breakeven_threshold: float = BREAKEVEN_PNL_THRESHOLD,
    ) -> int:
        """Rotula automaticamente decisões canônicas com base nos trades encerrados.

        Lógica de rotulação:
        - Decisão com trade cujo pnl > threshold → WIN
        - Decisão com trade cujo pnl < -threshold → LOSS
        - Decisão com trade cujo pnl está no intervalo → BREAKEVEN
        - Decisão sem trade e signal == 'neutral' → BLOQUEIO
        - Decisão sem trade e signal != 'neutral' → OPORTUNIDADE_REJEITADA

        Parâmetros:
            breakeven_threshold: Limiar absoluto de PnL para separar win de breakeven.

        Retorno:
            Número de decisões rotuladas nesta execução.
        """

        labeled_count = 0
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            # Decisões com trade vinculado
            trade_rows = connection.execute(
                """
                SELECT cd.decision_id, cd.signal, ct.pnl
                FROM canonical_decisions cd
                INNER JOIN canonical_trades ct ON ct.decision_id = cd.decision_id
                WHERE NOT EXISTS (
                    SELECT 1 FROM labeled_decisions ld WHERE ld.decision_id = cd.decision_id
                )
                """
            ).fetchall()
            for row in trade_rows:
                pnl = float(row["pnl"])
                if pnl > breakeven_threshold:
                    lbl = DecisionLabel.WIN
                    reason = f"trade_pnl={pnl:.6f}"
                elif pnl < -breakeven_threshold:
                    lbl = DecisionLabel.LOSS
                    reason = f"trade_pnl={pnl:.6f}"
                else:
                    lbl = DecisionLabel.BREAKEVEN
                    reason = f"trade_pnl={pnl:.6f}_within_threshold={breakeven_threshold}"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO labeled_decisions (decision_id, label, label_reason, labeled_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (str(row["decision_id"]), lbl.value, reason, datetime.now(tz=UTC).isoformat()),
                )
                labeled_count += 1
            # Decisões sem trade
            no_trade_rows = connection.execute(
                """
                SELECT cd.decision_id, cd.signal
                FROM canonical_decisions cd
                WHERE NOT EXISTS (
                    SELECT 1 FROM canonical_trades ct WHERE ct.decision_id = cd.decision_id
                )
                AND NOT EXISTS (
                    SELECT 1 FROM labeled_decisions ld WHERE ld.decision_id = cd.decision_id
                )
                """
            ).fetchall()
            for row in no_trade_rows:
                if str(row["signal"]) == "neutral":
                    lbl = DecisionLabel.BLOQUEIO
                    reason = "signal_neutral_no_trade"
                else:
                    lbl = DecisionLabel.OPORTUNIDADE_REJEITADA
                    reason = f"signal_{row['signal']}_no_trade_executed"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO labeled_decisions (decision_id, label, label_reason, labeled_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (str(row["decision_id"]), lbl.value, reason, datetime.now(tz=UTC).isoformat()),
                )
                labeled_count += 1
        return labeled_count

    def export_dataset_jsonl(
        self,
        output_path: Path,
        data_source: DataSource | None = None,
    ) -> int:
        """Exporta dataset rotulado em formato JSONL para uso offline.

        Cada linha é um objeto JSON com campos da decisão, rótulo e snapshot de features.
        Somente decisões com rótulo são exportadas. O snapshot de features é incluído
        quando disponível.

        Parâmetros:
            output_path: Caminho do arquivo de saída.
            data_source: Filtro opcional por fonte de dados.

        Retorno:
            Número de linhas exportadas.
        """

        conditions: list[str] = []
        parameters: list[Any] = []
        if data_source is not None:
            conditions.append("cd.data_source = ?")
            parameters.append(data_source.value)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""
                SELECT cd.decision_id, cd.cycle_id, cd.symbol, cd.data_source, cd.signal,
                       cd.reason, cd.opportunity_score, cd.market_status, cd.strategy_name,
                       cd.decided_at, cd.confluence_score, cd.market_regime, cd.ranking_position,
                       cd.rationale,
                       ld.label, ld.label_reason, ld.labeled_at,
                       dfs.snapshot_id, dfs.schema_version, dfs.captured_at,
                       dfs.rsi_value, dfs.atr_pct, dfs.volume_ratio, dfs.ema_fast_atr_distance,
                       dfs.slow_ema_slope, dfs.short_momentum_pct, dfs.trend, dfs.market_regime AS snap_market_regime,
                       dfs.confluence_score AS snap_confluence_score, dfs.confidence, dfs.asset_class,
                       dfs.strategy_family, dfs.near_key_level, dfs.rejection_signal,
                       dfs.composite_rank_score, dfs.extra_features
                FROM canonical_decisions cd
                INNER JOIN labeled_decisions ld ON ld.decision_id = cd.decision_id
                LEFT JOIN decision_feature_snapshots dfs ON dfs.decision_id = cd.decision_id
                {where_clause}
                ORDER BY cd.decided_at ASC
                """,
                parameters,
            ).fetchall()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with output_path.open("w", encoding="utf-8") as fh:
            for row in rows:
                snapshot_dict: dict[str, Any] | None = None
                if row["snapshot_id"] is not None:
                    snapshot_dict = {
                        "snapshot_id": str(row["snapshot_id"]),
                        "schema_version": int(row["schema_version"]),
                        "captured_at": str(row["captured_at"]),
                        "rsi_value": row["rsi_value"],
                        "atr_pct": row["atr_pct"],
                        "volume_ratio": row["volume_ratio"],
                        "ema_fast_atr_distance": row["ema_fast_atr_distance"],
                        "slow_ema_slope": row["slow_ema_slope"],
                        "short_momentum_pct": row["short_momentum_pct"],
                        "trend": str(row["trend"]),
                        "market_regime": row["snap_market_regime"],
                        "confluence_score": row["snap_confluence_score"],
                        "confidence": float(row["confidence"]),
                        "asset_class": row["asset_class"],
                        "strategy_family": row["strategy_family"],
                        "near_key_level": bool(row["near_key_level"]),
                        "rejection_signal": bool(row["rejection_signal"]),
                        "composite_rank_score": row["composite_rank_score"],
                        "extra_features": json.loads(str(row["extra_features"] or "{}")),
                    }
                record = {
                    "decision_id": str(row["decision_id"]),
                    "cycle_id": str(row["cycle_id"]),
                    "symbol": str(row["symbol"]),
                    "data_source": str(row["data_source"]),
                    "signal": str(row["signal"]),
                    "reason": str(row["reason"]),
                    "opportunity_score": float(row["opportunity_score"]),
                    "market_status": str(row["market_status"]),
                    "strategy_name": str(row["strategy_name"]),
                    "decided_at": str(row["decided_at"]),
                    "confluence_score": row["confluence_score"],
                    "market_regime": row["market_regime"],
                    "ranking_position": row["ranking_position"],
                    "rationale": json.loads(str(row["rationale"] or "{}")),
                    "label": str(row["label"]),
                    "label_reason": str(row["label_reason"]),
                    "labeled_at": str(row["labeled_at"]),
                    "snapshot": snapshot_dict,
                }
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
        return count

    def compare_calibration_runs(
        self,
        run_id_a: str,
        run_id_b: str,
    ) -> CalibrationRunComparison | None:
        """Compara duas rodadas de calibração históricas.

        Parâmetros:
            run_id_a: Identificador da rodada de referência.
            run_id_b: Identificador da rodada mais recente.

        Retorno:
            CalibrationRunComparison com deltas e interseção de símbolos, ou None
            quando uma das rodadas não for encontrada.
        """

        index = {r.run_id: r for r in self.list_calibration_runs(limit=200)}
        run_a = index.get(run_id_a)
        run_b = index.get(run_id_b)
        if run_a is None or run_b is None:
            return None
        symbols_a = set(run_a.symbols)
        symbols_b = set(run_b.symbols)
        return CalibrationRunComparison(
            run_a=run_a,
            run_b=run_b,
            delta_candidate_count=run_b.candidate_count - run_a.candidate_count,
            delta_days=run_b.days - run_a.days,
            common_symbols=tuple(sorted(symbols_a & symbols_b)),
            only_in_a=tuple(sorted(symbols_a - symbols_b)),
            only_in_b=tuple(sorted(symbols_b - symbols_a)),
            generated_at=datetime.now(tz=UTC),
        )

    def _ensure_database_schema(self) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_version (
                    schema_name TEXT PRIMARY KEY,
                    version INTEGER NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    lot_size REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    pnl REAL NOT NULL,
                    pnl_pct REAL NOT NULL,
                    duration_minutes REAL NOT NULL,
                    exit_reason TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS cycle_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    analyzed_symbols INTEGER NOT NULL,
                    attempted_orders INTEGER NOT NULL,
                    executed_orders INTEGER NOT NULL,
                    active_filters TEXT NOT NULL,
                    module_errors TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    event_version INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    cycle_id TEXT NULL,
                    symbol TEXT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS confluence_profiles (
                    symbol TEXT PRIMARY KEY,
                    profile_version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    threshold_trending REAL NOT NULL,
                    threshold_ranging REAL NOT NULL,
                    threshold_volatile REAL NOT NULL,
                    weights_trending TEXT NOT NULL,
                    weights_ranging TEXT NOT NULL,
                    weights_volatile TEXT NOT NULL,
                    calibration_score REAL NOT NULL,
                    metrics TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS calibration_runs (
                    run_id TEXT PRIMARY KEY,
                    generated_at TEXT NOT NULL,
                    days INTEGER NOT NULL,
                    initial_balance REAL NOT NULL,
                    symbols TEXT NOT NULL,
                    candidate_count INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("metrics", DATABASE_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("runtime_events", RUNTIME_EVENTS_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("confluence_profiles", CONFLUENCE_PROFILE_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("calibration_runs", CALIBRATION_RUNS_SCHEMA_VERSION),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS canonical_decisions (
                    decision_id TEXT PRIMARY KEY,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    data_source TEXT NOT NULL,
                    signal TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    opportunity_score REAL NOT NULL,
                    market_status TEXT NOT NULL,
                    strategy_name TEXT NOT NULL,
                    decided_at TEXT NOT NULL,
                    confluence_score REAL NULL,
                    market_regime TEXT NULL,
                    ranking_position INTEGER NULL,
                    rationale TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_decisions_cycle_symbol ON canonical_decisions (cycle_id, symbol)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS canonical_orders (
                    order_id TEXT PRIMARY KEY,
                    decision_id TEXT NULL,
                    ticket INTEGER NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    lot_size REAL NOT NULL,
                    requested_price REAL NOT NULL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    status TEXT NOT NULL,
                    data_source TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_orders_ticket ON canonical_orders (ticket)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_orders_decision ON canonical_orders (decision_id)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS canonical_trades (
                    trade_id TEXT PRIMARY KEY,
                    order_id TEXT NULL,
                    decision_id TEXT NULL,
                    ticket INTEGER NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    lot_size REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    pnl REAL NOT NULL,
                    pnl_pct REAL NOT NULL,
                    duration_minutes REAL NOT NULL,
                    exit_reason TEXT NOT NULL,
                    data_source TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_trades_ticket ON canonical_trades (ticket)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_trades_order ON canonical_trades (order_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_trades_closed_at ON canonical_trades (closed_at)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("canonical_decisions", CANONICAL_DECISIONS_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("canonical_orders", CANONICAL_ORDERS_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("canonical_trades", CANONICAL_TRADES_SCHEMA_VERSION),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS decision_feature_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    decision_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    captured_at TEXT NOT NULL,
                    rsi_value REAL NULL,
                    atr_pct REAL NULL,
                    volume_ratio REAL NULL,
                    ema_fast_atr_distance REAL NULL,
                    slow_ema_slope REAL NULL,
                    short_momentum_pct REAL NULL,
                    trend TEXT NOT NULL,
                    market_regime TEXT NULL,
                    confluence_score REAL NULL,
                    signal TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    asset_class TEXT NULL,
                    strategy_family TEXT NULL,
                    near_key_level INTEGER NOT NULL DEFAULT 0,
                    rejection_signal INTEGER NOT NULL DEFAULT 0,
                    composite_rank_score REAL NULL,
                    extra_features TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_feature_snapshots_decision ON decision_feature_snapshots (decision_id)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS labeled_decisions (
                    decision_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    label_reason TEXT NOT NULL,
                    labeled_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("decision_feature_snapshots", DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("labeled_decisions", LABELED_DECISIONS_SCHEMA_VERSION),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS shadow_predictions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    decision_id TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    asset_class TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    model_family TEXT NOT NULL,
                    model_probability REAL NOT NULL,
                    latency_ms REAL NOT NULL,
                    opportunity_score REAL NOT NULL,
                    signal TEXT NOT NULL,
                    predicted_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_shadow_predictions_decision ON shadow_predictions (decision_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_shadow_predictions_symbol ON shadow_predictions (symbol, predicted_at)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("shadow_predictions", SHADOW_PREDICTIONS_SCHEMA_VERSION),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS challenger_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    decision_id TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    asset_class TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    model_probability REAL NOT NULL,
                    original_score REAL NOT NULL,
                    adjusted_score REAL NOT NULL,
                    k_value REAL NOT NULL,
                    adjustment_active INTEGER NOT NULL DEFAULT 0,
                    decision_source TEXT NOT NULL,
                    logged_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_challenger_log_decision ON challenger_log (decision_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_challenger_log_symbol ON challenger_log (symbol, logged_at)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("challenger_log", CHALLENGER_LOG_SCHEMA_VERSION),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS rollback_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    should_rollback INTEGER NOT NULL DEFAULT 0,
                    checked_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_rollback_log_checked ON rollback_log (checked_at)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("rollback_log", ROLLBACK_LOG_SCHEMA_VERSION),
            )
            # Fase 5 — ranker_log: rastreia reordenação por ml_score antes do budget
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ranker_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    original_rank INTEGER NOT NULL,
                    ml_rank INTEGER NOT NULL,
                    opportunity_score REAL NOT NULL,
                    ml_score REAL NOT NULL,
                    model_probability REAL NOT NULL,
                    model_version TEXT NOT NULL,
                    blend_active INTEGER NOT NULL DEFAULT 0,
                    logged_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ranker_log_cycle ON ranker_log (cycle_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ranker_log_symbol ON ranker_log (symbol, logged_at)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("ranker_log", RANKER_LOG_SCHEMA_VERSION),
            )
            # Fase 5 — migração: adiciona pnl_atr e horizon_candles a labeled_decisions (idempotente)
            for col_def in [
                "ALTER TABLE labeled_decisions ADD COLUMN pnl_atr REAL NULL",
                "ALTER TABLE labeled_decisions ADD COLUMN horizon_candles INTEGER NULL",
            ]:
                try:
                    connection.execute(col_def)
                except Exception:
                    pass  # coluna já existe


def _row_to_canonical_trade(row: sqlite3.Row) -> CanonicalTrade:
    return CanonicalTrade(
        trade_id=str(row["trade_id"]),
        order_id=None if row["order_id"] is None else str(row["order_id"]),
        decision_id=None if row["decision_id"] is None else str(row["decision_id"]),
        ticket=None if row["ticket"] is None else int(row["ticket"]),
        symbol=str(row["symbol"]),
        side=str(row["side"]),
        lot_size=float(row["lot_size"]),
        entry_price=float(row["entry_price"]),
        exit_price=float(row["exit_price"]),
        pnl=float(row["pnl"]),
        pnl_pct=float(row["pnl_pct"]),
        duration_minutes=float(row["duration_minutes"]),
        exit_reason=str(row["exit_reason"]),
        data_source=DataSource(str(row["data_source"])),
        cycle_id=str(row["cycle_id"]),
        opened_at=datetime.fromisoformat(str(row["opened_at"])),
        closed_at=datetime.fromisoformat(str(row["closed_at"])),
        notes=str(row["notes"]),
    )


def _row_to_feature_snapshot(row: sqlite3.Row) -> DecisionFeatureSnapshot:
    return DecisionFeatureSnapshot(
        snapshot_id=str(row["snapshot_id"]),
        decision_id=str(row["decision_id"]),
        symbol=str(row["symbol"]),
        cycle_id=str(row["cycle_id"]),
        schema_version=int(row["schema_version"]),
        captured_at=datetime.fromisoformat(str(row["captured_at"])),
        rsi_value=None if row["rsi_value"] is None else float(row["rsi_value"]),
        atr_pct=None if row["atr_pct"] is None else float(row["atr_pct"]),
        volume_ratio=None if row["volume_ratio"] is None else float(row["volume_ratio"]),
        ema_fast_atr_distance=None if row["ema_fast_atr_distance"] is None else float(row["ema_fast_atr_distance"]),
        slow_ema_slope=None if row["slow_ema_slope"] is None else float(row["slow_ema_slope"]),
        short_momentum_pct=None if row["short_momentum_pct"] is None else float(row["short_momentum_pct"]),
        trend=str(row["trend"]),
        market_regime=None if row["market_regime"] is None else str(row["market_regime"]),
        confluence_score=None if row["confluence_score"] is None else float(row["confluence_score"]),
        signal=str(row["signal"]),
        confidence=float(row["confidence"]),
        asset_class=None if row["asset_class"] is None else str(row["asset_class"]),
        strategy_family=None if row["strategy_family"] is None else str(row["strategy_family"]),
        near_key_level=bool(row["near_key_level"]),
        rejection_signal=bool(row["rejection_signal"]),
        composite_rank_score=None if row["composite_rank_score"] is None else float(row["composite_rank_score"]),
        extra_features=json.loads(str(row["extra_features"] or "{}")),
    )
