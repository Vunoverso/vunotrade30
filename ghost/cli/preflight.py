"""Este módulo faz validação de ambiente para execução real e não envia ordens ao mercado.

Dependências externas: nenhuma.
Dependências internas: ghost.config, ghost.core, ghost.notifications.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Sequence

from ghost.config.secrets import SecretSettings, has_mt5_credentials
from ghost.core.market import MarketDataService
from ghost.notifications.telegram import TelegramNotifier


def run_live_preflight(
    market_data_service: MarketDataService,
    notifier: TelegramNotifier,
    secret_settings: SecretSettings,
    symbols: Sequence[str],
    allow_real_account: bool = False,
    telegram_test: bool = False,
    require_credentials: bool = True,
) -> dict[str, Any]:
    """Executa checks de segurança antes de permitir qualquer fluxo real.

    Parâmetros:
        market_data_service: Serviço de mercado configurado com gateway real ou mock.
        notifier: Notificador Telegram já configurado.
        secret_settings: Segredos carregados do ambiente.
        symbols: Símbolos mínimos para validação de feed.
        allow_real_account: Permite seguir mesmo quando a conta parece real.
        telegram_test: Indica se uma mensagem de teste deve ser enviada ao Telegram.
        require_credentials: Indica se o preflight deve exigir credenciais MT5 reais.

    Retorno:
        Um dicionário serializável com o resultado completo do preflight.
    """

    reasons: list[str] = []
    credentials_present = has_mt5_credentials(secret_settings)

    connection_ok = market_data_service.connect(symbols=symbols)
    mt5_last_error = None
    if not connection_ok:
        raw_mt5_error = getattr(market_data_service.gateway, "last_error", lambda: None)()
        if raw_mt5_error is None or raw_mt5_error == "" or raw_mt5_error == () or raw_mt5_error == []:
            mt5_last_error = None
        else:
            mt5_last_error = str(raw_mt5_error)
        reasons.append("falha ao conectar no MT5")
        if mt5_last_error:
            reasons.append(f"erro MT5: {mt5_last_error}")

    account_info = market_data_service.gateway.account_info() if connection_ok else None
    terminal_info = market_data_service.gateway.terminal_info() if connection_ok else None
    account_snapshot = market_data_service.fetch_account_snapshot() if connection_ok else None
    session_authenticated = connection_ok and account_info is not None
    if require_credentials and not credentials_present and not session_authenticated:
        reasons.append("credenciais MT5 ausentes e nenhuma sessão autenticada foi detectada")
    account_mode = _resolve_account_mode(account_info, getattr(market_data_service.gateway, "module", None))
    real_account_detected = account_mode == "real"
    if real_account_detected and not allow_real_account:
        reasons.append("conta real detectada sem permissão explícita")

    trade_allowed = bool(getattr(account_info, "trade_allowed", False)) if account_info is not None else False
    symbol_checks = []
    for symbol in symbols:
        tick_snapshot = market_data_service.fetch_tick(symbol) if connection_ok else None
        candle_data = market_data_service.fetch_candles(symbol, count=10) if connection_ok else None
        spread = None
        if tick_snapshot is not None:
            spread = round(abs(tick_snapshot.ask - tick_snapshot.bid), 8)
        symbol_ok = tick_snapshot is not None and candle_data is not None and not candle_data.empty
        if not symbol_ok:
            reasons.append(f"feed incompleto para {symbol}")
        symbol_checks.append(
            {
                "symbol": symbol,
                "ok": symbol_ok,
                "spread": spread,
                "tick_available": tick_snapshot is not None,
                "candle_count": 0 if candle_data is None else int(len(candle_data)),
                "market_status": market_data_service.get_market_status(symbol).value if connection_ok else "disconnected",
            }
        )

    telegram_configured = notifier.is_enabled
    telegram_test_sent = False
    telegram_gate_ok = not telegram_test
    if telegram_test and telegram_configured:
        telegram_test_sent = notifier.notify_sync(
            "preflight",
            {
                "timestamp": datetime.now(tz=UTC).isoformat(),
                "environment": secret_settings.environment,
                "message": "preflight telegram executado com sucesso",
            },
        )
        telegram_gate_ok = telegram_test_sent
        if not telegram_test_sent:
            telegram_error = getattr(notifier, "last_error", None)
            if isinstance(telegram_error, str) and telegram_error.strip():
                reasons.append(f"falha no envio do teste do Telegram: {telegram_error.strip()}")
            else:
                reasons.append("falha no envio do teste do Telegram")
    elif telegram_test and not telegram_configured:
        telegram_gate_ok = False
        reasons.append("telegram não configurado para teste")

    credentials_gate_ok = credentials_present or session_authenticated or not require_credentials
    passed = (
        credentials_gate_ok
        and connection_ok
        and all(check["ok"] for check in symbol_checks)
        and (allow_real_account or not real_account_detected)
        and telegram_gate_ok
    )
    return {
        "passed": passed,
        "credentials_present": credentials_present,
        "credentials_required": require_credentials,
        "session_authenticated": session_authenticated,
        "connection_ok": connection_ok,
        "mt5_last_error": mt5_last_error,
        "account_mode": account_mode,
        "real_account_detected": real_account_detected,
        "trade_allowed": trade_allowed,
        "telegram_configured": telegram_configured,
        "telegram_test_sent": telegram_test_sent,
        "terminal": _serialize_runtime_object(terminal_info),
        "account": {
            "login": getattr(account_info, "login", None) if account_info is not None else None,
            "server": getattr(account_info, "server", None) if account_info is not None else None,
            "company": getattr(account_info, "company", None) if account_info is not None else None,
            "balance": None if account_snapshot is None else account_snapshot.balance,
            "equity": None if account_snapshot is None else account_snapshot.equity,
            "profit": None if account_snapshot is None else account_snapshot.profit,
            "open_positions": len(market_data_service.fetch_positions()) if connection_ok else 0,
        },
        "symbols": symbol_checks,
        "reasons": reasons,
    }


def _resolve_account_mode(account_info: Any, gateway_module: Any | None) -> str:
    if account_info is None:
        return "unavailable"
    raw_trade_mode = getattr(account_info, "trade_mode", None)
    if gateway_module is not None and raw_trade_mode is not None:
        mapping = {
            getattr(gateway_module, "ACCOUNT_TRADE_MODE_DEMO", object()): "demo",
            getattr(gateway_module, "ACCOUNT_TRADE_MODE_CONTEST", object()): "contest",
            getattr(gateway_module, "ACCOUNT_TRADE_MODE_REAL", object()): "real",
        }
        if raw_trade_mode in mapping:
            return mapping[raw_trade_mode]
    server_name = str(getattr(account_info, "server", "")).lower()
    if "demo" in server_name:
        return "demo"
    if "contest" in server_name:
        return "contest"
    if server_name:
        return "real"
    return "unknown"


def _serialize_runtime_object(runtime_object: Any) -> dict[str, Any] | None:
    if runtime_object is None:
        return None
    if hasattr(runtime_object, "_asdict"):
        return dict(runtime_object._asdict())
    payload: dict[str, Any] = {}
    for attribute_name in dir(runtime_object):
        if attribute_name.startswith("_"):
            continue
        attribute_value = getattr(runtime_object, attribute_name)
        if callable(attribute_value):
            continue
        if isinstance(attribute_value, (str, int, float, bool)) or attribute_value is None:
            payload[attribute_name] = attribute_value
    return payload
