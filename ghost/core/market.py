"""Este módulo faz acesso ao MT5, candles, ticks e status de mercado e não faz cálculo de indicadores nem envio de ordens.

Dependências externas: pandas.
Dependências internas: ghost.config.secrets, ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import logging
import time
import concurrent.futures
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, Sequence, runtime_checkable

import pandas as pd

from ghost.config.secrets import SecretSettings
from ghost.config.settings import (
    ALL_SYMBOLS,
    FAST_TIMEFRAME,
    FOREX_SUNDAY_OPEN_HOUR_UTC,
    HIGH_LIQUIDITY_END_HOUR_UTC,
    HIGH_LIQUIDITY_START_HOUR_UTC,
    JSON_LOGGER_NAME,
    RECONNECT_BASE_DELAY_SECONDS,
    RECONNECT_MAX_ATTEMPTS,
    RECONNECT_MAX_DELAY_SECONDS,
    get_symbol_settings,
)
from ghost.core.models import (
    AccountSnapshot,
    AssetType,
    MarketStatus,
    OrderSide,
    PositionSnapshot,
    TickSnapshot,
)


TIMEFRAME_MAP = {
    "M1": "TIMEFRAME_M1",
    "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15",
    "M30": "TIMEFRAME_M30",
    "H1": "TIMEFRAME_H1",
    "H4": "TIMEFRAME_H4",
    "D1": "TIMEFRAME_D1",
}

_MT5_CALL_TIMEOUT_SECONDS = 8.0  # MT5 calls bloqueando mais que isso = travamento


def _call_mt5(fn, *args, timeout: float = _MT5_CALL_TIMEOUT_SECONDS):
    """Executa uma chamada MT5 com timeout. Retorna None se ultrapassar o limite."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(fn, *args)
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            return None
        except Exception:
            return None


@runtime_checkable
class Mt5GatewayProtocol(Protocol):
    """Define o contrato mínimo do gateway MT5 usado pelo sistema."""

    def initialize(
        self,
        login: int | None = None,
        password: str | None = None,
        server: str | None = None,
        terminal_path: str | None = None,
    ) -> bool: ...
    def login(self, login: int, password: str, server: str) -> bool: ...
    def shutdown(self) -> None: ...
    def terminal_info(self) -> Any: ...
    def symbol_select(self, symbol: str, enable: bool) -> bool: ...
    def symbol_info_tick(self, symbol: str) -> Any: ...
    def symbol_info(self, symbol: str) -> Any: ...
    def account_info(self) -> Any: ...
    def positions_get(self, symbol: str | None = None, ticket: int | None = None) -> Sequence[Any] | None: ...
    def copy_rates_from_pos(self, symbol: str, timeframe: Any, start_pos: int, count: int) -> Sequence[Any] | None: ...
    def order_send(self, request: dict[str, Any]) -> Any: ...
    def last_error(self) -> Any: ...
    def history_deals_get(self, date_from: Any, date_to: Any) -> Sequence[Any] | None: ...
    def history_orders_get(self, position: int) -> Sequence[Any] | None: ...


class MetaTrader5Gateway:
    """Encapsula o módulo MetaTrader5 real atrás de um contrato estável."""

    def __init__(self, mt5_module: Any | None = None):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # type: ignore
            except Exception as exc:  # pragma: no cover - depende de ambiente externo
                raise RuntimeError("MetaTrader5 indisponível no ambiente atual") from exc
        self._mt5 = mt5_module

    def initialize(
        self,
        login: int | None = None,
        password: str | None = None,
        server: str | None = None,
        terminal_path: str | None = None,
    ) -> bool:
        if terminal_path:
            terminal_path = str(terminal_path)
        if login is not None and password and server:
            if terminal_path:
                return bool(self._mt5.initialize(terminal_path, login=login, password=password, server=server))
            return bool(self._mt5.initialize(login=login, password=password, server=server))
        if terminal_path:
            return bool(self._mt5.initialize(terminal_path))
        return bool(self._mt5.initialize())

    def login(self, login: int, password: str, server: str) -> bool:
        return bool(self._mt5.login(login, password=password, server=server))

    def shutdown(self) -> None:
        self._mt5.shutdown()

    def terminal_info(self) -> Any:
        return self._mt5.terminal_info()

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return bool(self._mt5.symbol_select(symbol, enable))

    def symbol_info_tick(self, symbol: str) -> Any:
        return _call_mt5(self._mt5.symbol_info_tick, symbol)

    def symbol_info(self, symbol: str) -> Any:
        return _call_mt5(self._mt5.symbol_info, symbol)

    def account_info(self) -> Any:
        return _call_mt5(self._mt5.account_info)

    def positions_get(self, symbol: str | None = None, ticket: int | None = None) -> Sequence[Any] | None:
        if ticket is not None:
            return _call_mt5(lambda: self._mt5.positions_get(ticket=ticket))
        if symbol is not None:
            return _call_mt5(lambda: self._mt5.positions_get(symbol=symbol))
        return _call_mt5(self._mt5.positions_get)

    def copy_rates_from_pos(self, symbol: str, timeframe: Any, start_pos: int, count: int) -> Sequence[Any] | None:
        return _call_mt5(self._mt5.copy_rates_from_pos, symbol, timeframe, start_pos, count)

    def order_send(self, request: dict[str, Any]) -> Any:
        return _call_mt5(self._mt5.order_send, request, timeout=15.0)

    def last_error(self) -> Any:
        return self._mt5.last_error()

    def history_deals_get(self, date_from: Any, date_to: Any) -> Sequence[Any] | None:
        return _call_mt5(self._mt5.history_deals_get, date_from, date_to)

    def history_orders_get(self, position: int) -> Sequence[Any] | None:
        return _call_mt5(lambda: self._mt5.history_orders_get(position=position))

    @property
    def module(self) -> Any:
        """Retorna o módulo bruto do MetaTrader5 para casos específicos de integração."""

        return self._mt5


class MockMt5Gateway:
    """Mock em memória do contrato MT5 para testes e execução desacoplada."""

    def __init__(self):
        self.initialized = False
        self.logged_in = False
        self.symbol_ticks: dict[str, Any] = {}
        self.symbol_info_map: dict[str, Any] = {}
        self.account = None
        self.positions: list[Any] = []
        self.rates: dict[tuple[str, str, int], Sequence[Any]] = {}
        self.last_error_value: tuple[int, str] = (0, "")

    def initialize(
        self,
        login: int | None = None,
        password: str | None = None,
        server: str | None = None,
        terminal_path: str | None = None,
    ) -> bool:
        self.initialized = True
        return True

    def login(self, login: int, password: str, server: str) -> bool:
        self.logged_in = True
        return True

    def shutdown(self) -> None:
        self.initialized = False

    def terminal_info(self) -> Any:
        return object() if self.initialized else None

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return True

    def symbol_info_tick(self, symbol: str) -> Any:
        return self.symbol_ticks.get(symbol)

    def symbol_info(self, symbol: str) -> Any:
        return self.symbol_info_map.get(symbol)

    def account_info(self) -> Any:
        return self.account

    def positions_get(self, symbol: str | None = None, ticket: int | None = None) -> Sequence[Any] | None:
        if ticket is not None:
            return [position for position in self.positions if getattr(position, "ticket", None) == ticket]
        if symbol is not None:
            return [position for position in self.positions if getattr(position, "symbol", None) == symbol]
        return list(self.positions)

    def copy_rates_from_pos(self, symbol: str, timeframe: Any, start_pos: int, count: int) -> Sequence[Any] | None:
        return self.rates.get((symbol, str(timeframe), start_pos))

    def order_send(self, request: dict[str, Any]) -> Any:
        response = type("MockOrderResponse", (), {"retcode": 10009, "order": 1, "comment": "mock"})
        return response()

    def last_error(self) -> Any:
        return self.last_error_value

    def history_deals_get(self, date_from: Any, date_to: Any) -> Sequence[Any] | None:
        return []

    def history_orders_get(self, position: int) -> Sequence[Any] | None:
        return []


@dataclass
class MarketDataService:
    """Orquestra o acesso resiliente a dados de mercado e conta no MT5."""

    gateway: Mt5GatewayProtocol
    secret_settings: SecretSettings
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))

    def connect(self, symbols: Sequence[str] = ALL_SYMBOLS) -> bool:
        """Inicializa o terminal MT5 com reconexão e seleção de símbolos.

        Parâmetros:
            symbols: Lista de símbolos que devem ser preparados no terminal.

        Retorno:
            True quando a conexão é estabelecida e os símbolos são selecionados; False caso contrário.
        """

        for attempt in range(1, RECONNECT_MAX_ATTEMPTS + 1):
            try:
                initialized_with_credentials = False
                initialization_result, initialized_with_credentials = self._initialize_gateway()
                if not initialization_result:
                    self.logger.warning(
                        "falha ao inicializar terminal MT5",
                        extra={"context": {"attempt": attempt, "error": str(self.gateway.last_error())}},
                    )
                    self._sleep_with_backoff(attempt)
                    continue
                if not initialized_with_credentials and not self._login_if_available():
                    self._sleep_with_backoff(attempt)
                    continue
                self._select_symbols(symbols=symbols)
                self.logger.info("conexão MT5 estabelecida", extra={"context": {"symbols": len(symbols)}})
                return True
            except Exception:
                self.logger.error(
                    "erro inesperado ao conectar no MT5",
                    extra={"context": {"attempt": attempt}},
                    exc_info=True,
                )
                self._sleep_with_backoff(attempt)
        self.logger.critical("conexão MT5 indisponível após tentativas", extra={"context": {"attempts": RECONNECT_MAX_ATTEMPTS}})
        return False

    def disconnect(self) -> None:
        """Desconecta do terminal MT5 sem lançar exceções ao chamador.

        Parâmetros:
            Nenhum.

        Retorno:
            Nenhum.
        """

        try:
            self.gateway.shutdown()
            self.logger.info("terminal MT5 desconectado", extra={"context": {}})
        except Exception:
            self.logger.error("erro ao desconectar terminal MT5", extra={"context": {}}, exc_info=True)

    def is_connected(self) -> bool:
        """Informa se o terminal MT5 está conectado.

        Parâmetros:
            Nenhum.

        Retorno:
            True quando o terminal responde; False caso contrário.
        """

        return bool(self.gateway.terminal_info())

    def fetch_account_snapshot(self) -> AccountSnapshot | None:
        """Lê o estado atual da conta no terminal.

        Parâmetros:
            Nenhum.

        Retorno:
            Um snapshot normalizado da conta ou None quando indisponível.
        """

        try:
            account_info = self.gateway.account_info()
            if account_info is None:
                self.logger.warning("snapshot da conta indisponível", extra={"context": {}})
                return None
            return AccountSnapshot(
                balance=float(getattr(account_info, "balance", 0.0)),
                equity=float(getattr(account_info, "equity", 0.0)),
                profit=float(getattr(account_info, "profit", 0.0)),
                margin=float(getattr(account_info, "margin", 0.0)),
                free_margin=float(getattr(account_info, "margin_free", getattr(account_info, "margin_free", 0.0))),
                margin_level=float(getattr(account_info, "margin_level", 0.0) or 0.0),
                timestamp=datetime.now(tz=UTC),
            )
        except Exception:
            self.logger.error("erro ao ler snapshot da conta", extra={"context": {}}, exc_info=True)
            return None

    def fetch_tick(self, symbol: str) -> TickSnapshot | None:
        """Lê o tick atual de um símbolo.

        Parâmetros:
            symbol: Símbolo consultado no terminal.

        Retorno:
            Um tick normalizado ou None quando o símbolo não está disponível.
        """

        try:
            tick = self.gateway.symbol_info_tick(symbol)
            if tick is None:
                self.logger.warning("tick indisponível", extra={"context": {"symbol": symbol}})
                return None
            timestamp_value = getattr(tick, "time", time.time())
            return TickSnapshot(
                symbol=symbol,
                bid=float(getattr(tick, "bid", 0.0)),
                ask=float(getattr(tick, "ask", 0.0)),
                timestamp=datetime.fromtimestamp(float(timestamp_value), tz=UTC),
            )
        except Exception:
            self.logger.error("erro ao ler tick", extra={"context": {"symbol": symbol}}, exc_info=True)
            return None

    def fetch_candles(self, symbol: str, timeframe: str = FAST_TIMEFRAME, count: int = 100, start_position: int = 0) -> pd.DataFrame:
        """Lê candles do terminal e devolve um DataFrame padronizado.

        Parâmetros:
            symbol: Símbolo consultado.
            timeframe: Timeframe textual configurado em settings.
            count: Quantidade de candles desejada.
            start_position: Deslocamento inicial no histórico.

        Retorno:
            Um DataFrame com colunas OHLCV. Pode retornar DataFrame vazio.
        """

        timeframe_value = self.resolve_timeframe(timeframe)
        try:
            rates = self.gateway.copy_rates_from_pos(symbol, timeframe_value, start_position, count)
            if rates is None or len(rates) == 0:
                self.logger.warning(
                    "sem candles retornados pelo terminal",
                    extra={"context": {"symbol": symbol, "timeframe": timeframe, "count": count}},
                )
                return pd.DataFrame(columns=["time", "open", "high", "low", "close", "tick_volume"])
            candle_data = pd.DataFrame(rates)
            candle_data["time"] = pd.to_datetime(candle_data["time"], unit="s", utc=True)
            if "tick_volume" not in candle_data.columns and "volume" in candle_data.columns:
                candle_data["tick_volume"] = candle_data["volume"]
            return candle_data
        except Exception:
            self.logger.error(
                "erro ao ler candles do terminal",
                extra={"context": {"symbol": symbol, "timeframe": timeframe, "count": count}},
                exc_info=True,
            )
            return pd.DataFrame(columns=["time", "open", "high", "low", "close", "tick_volume"])

    def fetch_positions(self, symbol: str | None = None) -> list[PositionSnapshot]:
        """Lê as posições abertas e normaliza o retorno do terminal.

        Parâmetros:
            symbol: Símbolo opcional para filtrar as posições.

        Retorno:
            Uma lista de posições normalizadas.
        """

        try:
            positions = self.gateway.positions_get(symbol=symbol)
            if not positions:
                return []
            normalized_positions: list[PositionSnapshot] = []
            for position in positions:
                raw_side = int(getattr(position, "type", 0))
                side = OrderSide.BUY if raw_side == 0 else OrderSide.SELL
                open_timestamp = getattr(position, "time", time.time())
                normalized_positions.append(
                    PositionSnapshot(
                        ticket=int(getattr(position, "ticket", 0)),
                        symbol=str(getattr(position, "symbol", symbol or "")),
                        side=side,
                        volume=float(getattr(position, "volume", 0.0)),
                        entry_price=float(getattr(position, "price_open", 0.0)),
                        current_price=float(getattr(position, "price_current", getattr(position, "price_open", 0.0))),
                        stop_loss_price=self._optional_float(getattr(position, "sl", None)),
                        take_profit_price=self._optional_float(getattr(position, "tp", None)),
                        profit=float(getattr(position, "profit", 0.0)),
                        open_time=datetime.fromtimestamp(float(open_timestamp), tz=UTC),
                        comment=str(getattr(position, "comment", "")),
                        magic_number=self._optional_int(getattr(position, "magic", None)),
                    )
                )
            return normalized_positions
        except Exception:
            self.logger.error("erro ao ler posições abertas", extra={"context": {"symbol": symbol}}, exc_info=True)
            return []

    def fetch_closed_trades_today(self) -> list[dict[str, Any]]:
        """Retorna as trades fechadas no dia atual direto do histórico MT5.

        Usa history_deals_get com intervalo do início do dia UTC até agora.
        Retorna lista de dicts normalizados compatíveis com trade_metrics.
        Retorna [] quando MT5 não está disponível ou não há deals.
        """
        try:
            from datetime import date as _date
            import time as _time

            now = datetime.now(tz=UTC)
            start_of_day = datetime(now.year, now.month, now.day, tzinfo=UTC)
            deals = self.gateway.history_deals_get(start_of_day, now)
            if not deals:
                return []
            result = []
            # Agrupa deals por position_id para montar entrada+saída
            positions_map: dict[int, dict[str, Any]] = {}
            for deal in deals:
                entry_type = int(getattr(deal, "entry", -1))
                pos_id = int(getattr(deal, "position_id", 0))
                symbol_name = str(getattr(deal, "symbol", ""))
                # entry 0 = IN (abertura), entry 1 = OUT (fechamento)
                if entry_type == 0:
                    positions_map[pos_id] = {
                        "symbol": symbol_name,
                        "direction": "buy" if int(getattr(deal, "type", 0)) == 0 else "sell",
                        "lot_size": float(getattr(deal, "volume", 0.0)),
                        "entry_price": float(getattr(deal, "price", 0.0)),
                        "entry_time": float(getattr(deal, "time", 0)),
                    }
                elif entry_type == 1 and pos_id in positions_map:
                    entry = positions_map[pos_id]
                    closed_at = datetime.fromtimestamp(float(getattr(deal, "time", 0)), tz=UTC)
                    opened_at = datetime.fromtimestamp(entry["entry_time"], tz=UTC)
                    duration = (closed_at - opened_at).total_seconds() / 60.0
                    pnl = float(getattr(deal, "profit", 0.0))
                    result.append({
                        "symbol": entry["symbol"],
                        "direction": entry["direction"],
                        "lot_size": entry["lot_size"],
                        "entry_price": entry["entry_price"],
                        "exit_price": float(getattr(deal, "price", 0.0)),
                        "pnl": pnl,
                        "duration_minutes": round(duration, 1),
                        "exit_reason": str(getattr(deal, "comment", "mt5_history")),
                        "timestamp": closed_at.isoformat(),
                        "_from_mt5": True,
                    })
            return result
        except Exception:
            self.logger.warning("erro ao ler histórico MT5", extra={"context": {}}, exc_info=True)
            return []

    def fetch_last_closed_deal(self, ticket: int) -> dict[str, Any] | None:
        """Busca o deal de fechamento de uma posição pelo ticket no histórico MT5.

        Tenta primeiro via history_deals_get (deal com profit direto).
        Fallback: history_orders_get(position=ticket) para encontrar a ordem de
        saída quando o deal ainda não está no histórico ou não é acessível.
        Retorna dict com exit_price, profit e reason, ou None se não encontrar.
        """
        try:
            from datetime import timedelta
            now = datetime.now(tz=UTC)
            from_dt = now - timedelta(days=7)
            deals = self.gateway.history_deals_get(from_dt, now)
            if deals:
                # Procura deal de saída (entry=1) com position_id == ticket
                for deal in deals:
                    if int(getattr(deal, "position_id", -1)) == ticket and int(getattr(deal, "entry", -1)) == 1:
                        profit = (
                            float(getattr(deal, "profit", 0.0))
                            + float(getattr(deal, "swap", 0.0))
                            + float(getattr(deal, "commission", 0.0))
                        )
                        return {
                            "exit_price": float(getattr(deal, "price", 0.0)),
                            "profit": profit,
                            "reason": str(getattr(deal, "comment", "sl_tp_ou_manual")) or "sl_tp_ou_manual",
                        }
            # Fallback: busca por orders da posição (mais confiável em contas hedge
            # e casos onde o deal não está acessível via history_deals_get)
            if hasattr(self.gateway, "history_orders_get"):
                orders = self.gateway.history_orders_get(ticket)
                if orders:
                    # Encontra a ordem de fechamento: type impar (sell/buy_close) e state=4 (filled)
                    close_order = next(
                        (o for o in orders
                         if int(getattr(o, "ticket", 0)) != ticket  # não é a ordem de abertura
                         and int(getattr(o, "state", -1)) == 4),    # ORDER_STATE_FILLED
                        None,
                    )
                    if close_order is not None:
                        exit_price = float(getattr(close_order, "price_current", 0.0))
                        comment = str(getattr(close_order, "comment", "sl_tp_ou_manual")) or "sl_tp_ou_manual"
                        # profit não disponível na order — calcula via MT5 se disponível
                        profit = 0.0
                        try:
                            open_order = next(
                                (o for o in orders if int(getattr(o, "ticket", 0)) == ticket), None
                            )
                            if open_order is not None:
                                symbol = str(getattr(open_order, "symbol", ""))
                                order_type = int(getattr(open_order, "type", 0))  # 0=buy,1=sell
                                volume = float(getattr(open_order, "volume_initial", 0.0))
                                entry_price = float(getattr(open_order, "price_current", 0.0))
                                mt5_action = 0 if order_type == 0 else 1  # ORDER_TYPE_BUY=0
                                calc = getattr(self.gateway, "module", None)
                                if calc is not None and hasattr(calc, "order_calc_profit"):
                                    result = calc.order_calc_profit(mt5_action, symbol, volume, entry_price, exit_price)
                                    if result is not None:
                                        profit = float(result)
                        except Exception:
                            pass
                        return {
                            "exit_price": exit_price,
                            "profit": profit,
                            "reason": comment,
                        }
            return None
        except Exception:
            return None

    def get_market_status(self, symbol: str, now: datetime | None = None) -> MarketStatus:
        """Determina o status operacional do mercado para um símbolo.

        Parâmetros:
            symbol: Símbolo avaliado.
            now: Instante de referência opcional em UTC.

        Retorno:
            O status do mercado para o símbolo informado.
        """

        if not self.is_connected():
            return MarketStatus.DISCONNECTED
        reference_time = now or datetime.now(tz=UTC)
        symbol_settings = get_symbol_settings(symbol)
        if symbol_settings.asset_type == AssetType.CRYPTO:
            return MarketStatus.OPEN
        # Sábado inteiro: fechado
        if reference_time.weekday() == 5:
            return MarketStatus.CLOSED
        # Domingo antes da abertura do Forex (~21:00 UTC): fechado
        if reference_time.weekday() == 6 and reference_time.hour < FOREX_SUNDAY_OPEN_HOUR_UTC:
            return MarketStatus.CLOSED
        if reference_time.hour < HIGH_LIQUIDITY_START_HOUR_UTC or reference_time.hour > HIGH_LIQUIDITY_END_HOUR_UTC:
            return MarketStatus.LOW_LIQUIDITY
        return MarketStatus.OPEN

    def resolve_timeframe(self, timeframe: str) -> Any:
        """Resolve o timeframe textual para a constante do terminal.

        Parâmetros:
            timeframe: Valor textual configurado em settings.

        Retorno:
            A constante equivalente do módulo MT5 ou o próprio valor quando não encontrado.
        """

        timeframe_name = TIMEFRAME_MAP.get(timeframe, timeframe)
        gateway_module = getattr(self.gateway, "module", None)
        if gateway_module is None:
            return timeframe
        return getattr(gateway_module, timeframe_name, timeframe)

    def _login_if_available(self) -> bool:
        credentials = self.secret_settings.mt5_credentials
        if not all([credentials.login, credentials.password, credentials.server]):
            return True
        try:
            logged_in = self.gateway.login(
                login=int(credentials.login),
                password=str(credentials.password),
                server=str(credentials.server),
            )
            if not logged_in:
                self.logger.warning("falha no login MT5", extra={"context": {"error": str(self.gateway.last_error())}})
            return logged_in
        except Exception:
            self.logger.error("erro ao autenticar no MT5", extra={"context": {}}, exc_info=True)
            return False

    def _initialize_gateway(self) -> tuple[bool, bool]:
        credentials = self.secret_settings.mt5_credentials
        terminal_path = self.secret_settings.mt5_terminal_path
        if all([credentials.login, credentials.password, credentials.server]):
            initialized = self.gateway.initialize(
                login=int(credentials.login),
                password=str(credentials.password),
                server=str(credentials.server),
                terminal_path=terminal_path,
            )
            return initialized, True
        return self.gateway.initialize(terminal_path=terminal_path), False

    def _select_symbols(self, symbols: Sequence[str]) -> None:
        for symbol in symbols:
            try:
                self.gateway.symbol_select(symbol, True)
            except Exception:
                self.logger.warning("falha ao selecionar símbolo", extra={"context": {"symbol": symbol}}, exc_info=True)

    def _sleep_with_backoff(self, attempt: int) -> None:
        delay_seconds = min(RECONNECT_BASE_DELAY_SECONDS * (2 ** (attempt - 1)), RECONNECT_MAX_DELAY_SECONDS)
        time.sleep(delay_seconds)

    @staticmethod
    def _optional_float(value: Any) -> float | None:
        if value in {None, 0.0, 0}:
            return None
        return float(value)

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        if value is None:
            return None
        return int(value)
