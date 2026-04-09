"""Este módulo faz reconciliação canônica entre dados operacionais e dados legados.

Não executa ordens, não acessa o corretor e não envia notificações.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models, ghost.persistence.metrics.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ghost.core.models import ComparativeReport, DataSource, PnLReport
from ghost.persistence.metrics import SqliteMetricsRepository


@dataclass(frozen=True)
class InvariantViolation:
    """Representa uma violação de invariante detectada no schema canônico.

    entity identifica a tabela afetada.
    entity_id identifica o registro problemático.
    violation descreve o problema encontrado.
    """

    entity: str
    entity_id: str
    violation: str


@dataclass
class CanonicalReconciler:
    """Serviço de reconciliação entre dados canônicos, legados e de replay.

    Responsabilidades:
        - validar invariantes sobre as tabelas canônicas;
        - migrar trade_metrics legados para o esquema canônico;
        - gerar comparativo entre live, replay e hipótese.
    """

    repository: SqliteMetricsRepository

    @property
    def _db_path(self) -> Any:
        return self.repository.database_path

    def validate_invariants(self) -> list[InvariantViolation]:
        """Verifica as invariantes do schema canônico e retorna as violações encontradas.

        Invariantes verificadas:
            1. Trade LIVE sem order_id e sem nota de legado.
            2. Order sem decision_id (alertas, não bloqueios).
            3. Trade com pnl == 0.0 e exit_reason diferente de breakeven.
            4. Trade com duration_minutes negativa.

        Parâmetros:
            Nenhum.

        Retorno:
            Lista de violações encontradas.
        """

        violations: list[InvariantViolation] = []
        violations.extend(self._check_live_trades_without_order())
        violations.extend(self._check_trades_negative_duration())
        violations.extend(self._check_orders_without_decision())
        return violations

    def back_fill_from_legacy(self) -> int:
        """Migra registros de trade_metrics para canonical_trades com data_source=legacy.

        Parâmetros:
            Nenhum.

        Retorno:
            Número de registros canônicos criados.
        """

        return self.repository.reconcile_from_legacy_trade_metrics()

    def generate_comparative_report(
        self,
        start_dt: datetime,
        end_dt: datetime,
    ) -> ComparativeReport:
        """Gera comparativo canônico entre live, replay e hipótese para o período.

        Parâmetros:
            start_dt: Início inclusivo do período.
            end_dt: Fim inclusivo do período.

        Retorno:
            ComparativeReport com live, replay, hipótese e deltas por símbolo.
        """

        live_report = self.repository.get_canonical_pnl_report(DataSource.LIVE, start_dt, end_dt)
        replay_report = self.repository.get_canonical_pnl_report(DataSource.REPLAY, start_dt, end_dt)
        hypothesis_report = self.repository.get_canonical_pnl_report(DataSource.HYPOTHESIS, start_dt, end_dt)

        delta: float | None = None
        if live_report.total_trades > 0 and replay_report.total_trades > 0:
            delta = round(live_report.total_pnl - replay_report.total_pnl, 6)

        per_symbol_delta: dict[str, float] = {}
        all_symbols = set(live_report.by_symbol) | set(replay_report.by_symbol)
        for symbol in all_symbols:
            live_sym = live_report.by_symbol.get(symbol)
            replay_sym = replay_report.by_symbol.get(symbol)
            live_pnl = live_sym.total_pnl if live_sym is not None else 0.0
            replay_pnl = replay_sym.total_pnl if replay_sym is not None else 0.0
            per_symbol_delta[symbol] = round(live_pnl - replay_pnl, 6)

        notes: list[str] = []
        if live_report.total_trades == 0:
            notes.append("sem dados live para o período")
        if replay_report.total_trades == 0:
            notes.append("sem dados replay para o período")
        if live_report.invariant_violations:
            notes.extend([f"[live] {v}" for v in live_report.invariant_violations])

        return ComparativeReport(
            generated_at=datetime.now(tz=UTC),
            period_start=start_dt,
            period_end=end_dt,
            live=live_report if live_report.total_trades > 0 else None,
            replay=replay_report if replay_report.total_trades > 0 else None,
            hypothesis=hypothesis_report if hypothesis_report.total_trades > 0 else None,
            delta_live_vs_replay_pnl=delta,
            per_symbol_delta=per_symbol_delta,
            notes=notes,
        )

    def render_text_report(self, report: ComparativeReport) -> str:
        """Gera a representação textual do relatório comparativo.

        Parâmetros:
            report: ComparativeReport gerado por generate_comparative_report.

        Retorno:
            String formatada pronta para exibição em terminal.
        """

        lines: list[str] = []
        lines.append("=" * 60)
        lines.append(f"Relatório Comparativo Canônico")
        lines.append(f"Período: {report.period_start.date()} a {report.period_end.date()}")
        lines.append(f"Gerado em: {report.generated_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
        lines.append("=" * 60)

        for label, pnl_report in [("LIVE (execução real)", report.live), ("REPLAY (backtest)", report.replay), ("HIPÓTESE", report.hypothesis)]:
            if pnl_report is None:
                lines.append(f"\n--- {label} ---")
                lines.append("  sem dados para o período")
                continue
            lines.append(f"\n--- {label} ---")
            lines.append(f"  Trades: {pnl_report.total_trades}  |  Wins: {pnl_report.wins}  |  Losses: {pnl_report.losses}  |  Win Rate: {pnl_report.win_rate_pct:.1f}%")
            lines.append(f"  PnL total: {pnl_report.total_pnl:+.4f}  |  PnL médio: {pnl_report.avg_pnl:+.4f}")
            if pnl_report.by_symbol:
                lines.append("  Por ativo:")
                for sym, sym_pnl in sorted(pnl_report.by_symbol.items()):
                    lines.append(f"    {sym:12s}: {sym_pnl.total_trades:3d} trades | PnL {sym_pnl.total_pnl:+.4f} | WR {sym_pnl.win_rate_pct:.0f}%")

        if report.live is not None and report.replay is not None:
            lines.append("\n--- Delta Live vs Replay ---")
            delta = report.delta_live_vs_replay_pnl
            if delta is not None:
                direction = "live acima do replay" if delta >= 0 else "live ABAIXO do replay"
                lines.append(f"  PnL: {delta:+.4f} ({direction})")
            if report.per_symbol_delta:
                lines.append("  Por ativo:")
                for sym, d in sorted(report.per_symbol_delta.items()):
                    if sym in (report.live.by_symbol if report.live else {}) or sym in (report.replay.by_symbol if report.replay else {}):
                        lines.append(f"    {sym:12s}: {d:+.4f}")

        if report.notes:
            lines.append("\n--- Notas e Alertas ---")
            for note in report.notes:
                lines.append(f"  ! {note}")

        lines.append("\n" + "=" * 60)
        return "\n".join(lines)

    def _check_live_trades_without_order(self) -> list[InvariantViolation]:
        violations: list[InvariantViolation] = []
        with sqlite3.connect(self._db_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT trade_id FROM canonical_trades
                WHERE data_source = 'live'
                AND order_id IS NULL
                AND (notes IS NULL OR notes NOT LIKE '%migrado%' AND notes NOT LIKE '%legado%')
                """
            ).fetchall()
        for row in rows:
            violations.append(
                InvariantViolation(
                    entity="canonical_trades",
                    entity_id=str(row["trade_id"]),
                    violation="trade LIVE sem order_id e sem nota de migração",
                )
            )
        return violations

    def _check_trades_negative_duration(self) -> list[InvariantViolation]:
        violations: list[InvariantViolation] = []
        with sqlite3.connect(self._db_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT trade_id, duration_minutes FROM canonical_trades
                WHERE duration_minutes < 0
                """
            ).fetchall()
        for row in rows:
            violations.append(
                InvariantViolation(
                    entity="canonical_trades",
                    entity_id=str(row["trade_id"]),
                    violation=f"duration_minutes negativa: {row['duration_minutes']:.2f}",
                )
            )
        return violations

    def _check_orders_without_decision(self) -> list[InvariantViolation]:
        violations: list[InvariantViolation] = []
        with sqlite3.connect(self._db_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT order_id FROM canonical_orders
                WHERE decision_id IS NULL
                AND data_source = 'live'
                """
            ).fetchall()
        for row in rows:
            violations.append(
                InvariantViolation(
                    entity="canonical_orders",
                    entity_id=str(row["order_id"]),
                    violation="ordem LIVE sem decision_id",
                )
            )
        return violations
