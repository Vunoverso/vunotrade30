"""Este módulo faz leitura e escrita de estado operacional em JSON e SQLite e não envia notificações nem calcula sinais.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ghost.config.settings import ADAPTIVE_STATE_FILE_NAME, DATABASE_SCHEMA_VERSION, MEMORY_DB_NAME, PSYCHOLOGY_STATE_FILE_NAME, STATE_FILE_NAME, STATUS_FILE_NAME
from ghost.core.models import OrderRequest, OrderResult, PositionSnapshot, TradeMetric


@dataclass
class RuntimeStateStore:
    """Persistência do estado operacional do agente em JSON e SQLite."""

    base_path: Path

    def __post_init__(self) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.state_file_path = self.base_path / STATE_FILE_NAME
        self.status_file_path = self.base_path / STATUS_FILE_NAME
        self.database_path = self.base_path / MEMORY_DB_NAME
        self._ensure_json_state()
        self._ensure_database_schema()

    def get_session_start_balance(self) -> float | None:
        """Retorna o saldo inicial da sessão atual.

        Parâmetros:
            Nenhum.

        Retorno:
            O saldo inicial da sessão ou None quando ainda não existe.
        """

        state_payload = self._read_state_payload()
        value = state_payload.get("session_start_balance")
        return float(value) if value is not None else None

    def set_session_start_balance(self, balance: float) -> None:
        """Define o saldo inicial da sessão atual.

        Parâmetros:
            balance: Saldo de abertura da sessão.

        Retorno:
            Nenhum.
        """

        state_payload = self._read_state_payload()
        state_payload["session_start_balance"] = float(balance)
        self._write_state_payload(state_payload)

    def get_accumulated_profit(self, symbol: str) -> float:
        """Retorna o lucro acumulado persistido para um símbolo.

        Parâmetros:
            symbol: Símbolo consultado.

        Retorno:
            O lucro acumulado do símbolo na sessão.
        """

        state_payload = self._read_state_payload()
        accumulated_profit_by_symbol = state_payload.get("accumulated_profit_by_symbol", {})
        return float(accumulated_profit_by_symbol.get(symbol, 0.0))

    def update_accumulated_profit(self, symbol: str, pnl_delta: float) -> None:
        """Atualiza o lucro acumulado de um símbolo na sessão.

        Parâmetros:
            symbol: Símbolo cujo acumulado será atualizado.
            pnl_delta: Variação de lucro a ser adicionada.

        Retorno:
            Nenhum.
        """

        state_payload = self._read_state_payload()
        accumulated_profit_by_symbol = state_payload.setdefault("accumulated_profit_by_symbol", {})
        accumulated_profit_by_symbol[symbol] = float(accumulated_profit_by_symbol.get(symbol, 0.0)) + pnl_delta
        self._write_state_payload(state_payload)

    def set_status_snapshot(self, payload: dict[str, Any]) -> None:
        """Persiste o snapshot operacional corrente em arquivo JSON.

        Parâmetros:
            payload: Estrutura serializável com o estado do ciclo atual.

        Retorno:
            Nenhum.
        """

        _atomic_json_write(self.status_file_path, payload)
        state_payload = self._read_state_payload()
        state_payload["last_status_snapshot"] = payload
        self._write_state_payload(state_payload)

    def get_open_trade_tickets(self) -> list[int]:
        """Retorna todos os tickets com posição aberta registrada no estado."""
        try:
            with sqlite3.connect(self.database_path) as connection:
                rows = connection.execute("SELECT ticket FROM open_trades").fetchall()
            return [int(r[0]) for r in rows]
        except Exception:
            return []

    def update_open_trade_profit(self, ticket: int, profit: float) -> None:
        """Atualiza o profit flutuante de uma posição aberta no estado."""
        try:
            with sqlite3.connect(self.database_path) as connection:
                connection.execute(
                    "UPDATE open_trades SET current_profit = ? WHERE ticket = ?",
                    (float(profit), ticket),
                )
        except Exception:
            logging.getLogger("ghost").warning("falha ao atualizar profit de posição aberta", extra={"context": {"ticket": ticket, "profit": profit}}, exc_info=True)

    def register_mt5_position(self, position: PositionSnapshot) -> None:
        """Registra uma posição aberta encontrada no MT5 que não possui registro em open_trades.

        Usa INSERT OR IGNORE para não sobrescrever registros já existentes.
        """
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO open_trades (
                    ticket, symbol, direction, lot_size, entry_price, stop_loss_price,
                    take_profit_price, cycle_id, opened_at, current_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    position.ticket,
                    position.symbol,
                    position.side.value,
                    position.volume,
                    position.entry_price,
                    position.stop_loss_price or 0.0,
                    position.take_profit_price or 0.0,
                    "mt5_reconcile",
                    position.open_time.isoformat(),
                    position.profit,
                ),
            )

    def register_open_order(self, order_request: OrderRequest, order_result: OrderResult, opened_at: datetime | None = None) -> None:
        """Registra o contexto de abertura de uma ordem executada.

        Parâmetros:
            order_request: Ordem enviada ao terminal.
            order_result: Resultado final da execução da ordem.
            opened_at: Horário de abertura opcional.

        Retorno:
            Nenhum.
        """

        if order_result.order_id is None:
            return
        opened_timestamp = (opened_at or datetime.now(tz=UTC)).isoformat()
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO open_trades (
                    ticket, symbol, direction, lot_size, entry_price, stop_loss_price,
                    take_profit_price, cycle_id, opened_at, current_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0)
                """,
                (
                    order_result.order_id,
                    order_request.symbol,
                    order_request.side.value,
                    order_result.lot_size,
                    order_result.price,
                    order_result.stop_loss_price,
                    order_result.take_profit_price,
                    order_result.cycle_id,
                    opened_timestamp,
                ),
            )

    def close_trade_context(
        self,
        ticket: int,
        exit_price: float,
        exit_reason: str,
        closed_at: datetime | None,
        pnl: float,
    ) -> TradeMetric | None:
        """Fecha o contexto de um trade aberto e devolve a métrica completa do trade.

        Parâmetros:
            ticket: Ticket da posição encerrada.
            exit_price: Preço efetivo de saída.
            exit_reason: Motivo estruturado do fechamento.
            closed_at: Horário de fechamento opcional.
            pnl: Resultado financeiro do trade.

        Retorno:
            A métrica do trade fechada ou None quando o ticket não está registrado.
        """

        closed_timestamp = closed_at or datetime.now(tz=UTC)
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute("SELECT * FROM open_trades WHERE ticket = ?", (ticket,)).fetchone()
            if row is None:
                return None
            connection.execute("DELETE FROM open_trades WHERE ticket = ?", (ticket,))
        opened_timestamp = datetime.fromisoformat(str(row["opened_at"]))
        duration_minutes = max((closed_timestamp - opened_timestamp).total_seconds() / 60.0, 0.0)
        entry_price = float(row["entry_price"])
        lot_size = float(row["lot_size"])
        pnl_pct = ((pnl / max(abs(entry_price * max(lot_size, 0.0001)), 1e-8)) * 100.0)
        self.update_accumulated_profit(str(row["symbol"]), pnl)
        return TradeMetric(
            symbol=str(row["symbol"]),
            direction=str(row["direction"]),
            lot_size=lot_size,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            pnl_pct=pnl_pct,
            duration_minutes=duration_minutes,
            exit_reason=exit_reason,
            cycle_id=str(row["cycle_id"]),
            timestamp=closed_timestamp,
            opened_at=opened_timestamp,
        )

    def get_last_status_snapshot(self) -> dict[str, Any]:
        """Retorna o último snapshot operacional persistido.

        Parâmetros:
            Nenhum.

        Retorno:
            O último snapshot salvo no estado atual.
        """

        return self._read_state_payload().get("last_status_snapshot", {})

    def _ensure_json_state(self) -> None:
        if self.state_file_path.exists():
            return
        self._write_state_payload(
            {
                "schema_version": DATABASE_SCHEMA_VERSION,
                "session_start_balance": None,
                "accumulated_profit_by_symbol": {},
                "last_status_snapshot": {},
            }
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
                CREATE TABLE IF NOT EXISTS open_trades (
                    ticket INTEGER PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    lot_size REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    cycle_id TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    current_profit REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            # Migração: adicionar coluna caso tabela exista sem ela
            try:
                connection.execute("ALTER TABLE open_trades ADD COLUMN current_profit REAL NOT NULL DEFAULT 0.0")
            except sqlite3.OperationalError:
                pass  # coluna já existe
            connection.execute(
                "INSERT OR REPLACE INTO schema_version (schema_name, version) VALUES (?, ?)",
                ("runtime_state", DATABASE_SCHEMA_VERSION),
            )

    def _read_state_payload(self) -> dict[str, Any]:
        with self.state_file_path.open("r", encoding="utf-8-sig") as state_file:
            return json.load(state_file)

    def _write_state_payload(self, payload: dict[str, Any]) -> None:
        _atomic_json_write(self.state_file_path, payload)


@dataclass
class JsonAdaptiveStore:
    """Persistência JSON da memória adaptativa usada por learning/adaptive."""

    base_path: Path

    def __post_init__(self) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.file_path = self.base_path / ADAPTIVE_STATE_FILE_NAME
        if not self.file_path.exists():
            self.save_loss_memory({"patterns": {}, "stats": {}})

    def load_loss_memory(self) -> dict[str, Any]:
        """Carrega a memória adaptativa persistida.

        Parâmetros:
            Nenhum.

        Retorno:
            O payload JSON da memória adaptativa.
        """

        with self.file_path.open("r", encoding="utf-8-sig") as adaptive_file:
            return json.load(adaptive_file)

    def save_loss_memory(self, payload: dict[str, Any]) -> None:
        """Salva a memória adaptativa persistida.

        Parâmetros:
            payload: Estrutura serializável da memória adaptativa.

        Retorno:
            Nenhum.
        """

        _atomic_json_write(self.file_path, payload)


@dataclass
class JsonPsychologyStore:
    """Persistência JSON do estado psicológico usada por learning/psychology."""

    base_path: Path

    def __post_init__(self) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.file_path = self.base_path / PSYCHOLOGY_STATE_FILE_NAME
        if not self.file_path.exists():
            self.save_psychology_state(
                {
                    "psychology_score": 75,
                    "last_emotion": "NEUTRAL",
                    "consecutive_wins": 0,
                    "consecutive_losses": 0,
                    "discipline_violations": 0,
                    "hesitation_count": 0,
                    "emotional_patterns": {"fear": 0, "greed": 0, "regret": 0, "overconfidence": 0},
                }
            )

    def load_psychology_state(self) -> dict[str, Any]:
        """Carrega o estado psicológico persistido.

        Parâmetros:
            Nenhum.

        Retorno:
            O payload JSON do estado psicológico.
        """

        with self.file_path.open("r", encoding="utf-8-sig") as psychology_file:
            return json.load(psychology_file)

    def save_psychology_state(self, payload: dict[str, Any]) -> None:
        """Salva o estado psicológico persistido.

        Parâmetros:
            payload: Estrutura serializável do estado psicológico.

        Retorno:
            Nenhum.
        """

        _atomic_json_write(self.file_path, payload)


def _atomic_json_write(file_path: Path, payload: dict[str, Any]) -> None:
    """Escreve JSON de forma atômica usando tempfile + os.replace.

    Garante que crash mid-write não corrompe o arquivo original.
    """
    parent = file_path.parent
    fd, tmp_path = tempfile.mkstemp(dir=parent, suffix=".tmp", prefix=file_path.stem)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            json.dump(payload, tmp_file, indent=2, ensure_ascii=False)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, file_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
