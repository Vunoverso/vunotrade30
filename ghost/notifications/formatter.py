"""Este módulo faz formatação textual de notificações e não envia mensagens nem acessa credenciais.

Dependências externas: nenhuma.
Dependências internas: ghost.core.models.
"""

from __future__ import annotations

from typing import Any

from ghost.core.models import OrderResult, TradeMetric


def format_order_result_message(payload: dict[str, Any]) -> str:
    """Formata uma mensagem textual para resultado de ordem.

    Parâmetros:
        payload: Dicionário contendo order_result, timeframe opcional e trend_timeframe opcional.

    Retorno:
        Uma string pronta para envio em canal de notificação.
        Retorna string vazia para ordens em modo dry-run (SKIPPED).
    """

    order_result: OrderResult = payload["order_result"]
    # Ordens dry-run (SKIPPED) não são enviadas ao Telegram
    if order_result.status.value == "skipped":
        return ""
    tf = payload.get("timeframe", "M1")
    trend_tf = payload.get("trend_timeframe", "H1")
    opened_at = payload.get("opened_at", "--:--")
    is_buy = order_result.side.value == "buy"
    direction = "COMPRA" if is_buy else "VENDA"
    dir_emoji = "🟢" if is_buy else "🔴"
    ticket = order_result.order_id
    ticket_str = f" #{ticket}" if ticket else ""
    status = order_result.status.value.upper()
    if status in ("FILLED", "EXECUTED"):
        status = "✅"
    elif status == "REJECTED":
        status = "❌ REJEITADA"
    elif status == "FAILED":
        status = "❌ FALHA"
    return (
        f"{dir_emoji} ENTRADA {direction}{ticket_str}  {status}\n"
        f"{order_result.symbol}  |  {opened_at}  |  {tf}/{trend_tf}\n"
        f"Preço:  {order_result.price:.5f}\n"
        f"SL:     {order_result.stop_loss_price:.5f}\n"
        f"TP:     {order_result.take_profit_price:.5f}\n"
        f"Lote:   {order_result.lot_size:.2f}\n"
        f"Motivo: {order_result.reason}"
    )


def format_trade_closed_message(payload: dict[str, Any]) -> str:
    """Formata uma mensagem textual para fechamento de trade.

    Parâmetros:
        payload: Estrutura contendo dados do fechamento do trade.

    Retorno:
        Uma string pronta para envio em canal de notificação.
    """

    pnl: float = payload.get("pnl", 0.0) or 0.0
    sinal = "+" if pnl >= 0 else ""
    resultado_emoji = "✅" if pnl > 0 else ("🔴" if pnl < 0 else "➖")
    resultado = "LUCRO" if pnl > 0 else ("PREJUÍZO" if pnl < 0 else "ZERADO")
    ticket = payload.get("ticket")
    ticket_str = f" #{ticket}" if ticket else ""
    symbol = payload.get("symbol", "N/A")
    exit_reason = payload.get("exit_reason", "N/A")
    side = payload.get("side", "")
    direction = "COMPRA" if side == "buy" else ("VENDA" if side == "sell" else "")
    dir_str = f"  |  {direction}" if direction else ""
    entry_price: float | None = payload.get("entry_price")
    exit_price: float | None = payload.get("exit_price")
    lot: float | None = payload.get("lot")
    prices_line = ""
    if entry_price is not None and exit_price is not None:
        prices_line = f"Entrada: {entry_price:.5f}  →  Saída: {exit_price:.5f}\n"
    elif exit_price is not None:
        prices_line = f"Saída:   {exit_price:.5f}\n"
    lot_line = f"Lote:    {lot:.2f}\n" if lot is not None else ""
    return (
        f"{resultado_emoji} FECHAMENTO{ticket_str}  —  {resultado}\n"
        f"{symbol}{dir_str}\n"
        f"{prices_line}"
        f"{lot_line}"
        f"PnL:     {sinal}{pnl:.2f}\n"
        f"Motivo:  {exit_reason}"
    )


def format_trade_metric_message(trade_metric: TradeMetric) -> str:
    """Formata uma mensagem textual detalhada para métrica de trade.

    Parâmetros:
        trade_metric: Métrica completa do trade encerrado.

    Retorno:
        Uma string pronta para envio em canal de notificação.
    """

    return (
        f"TRADE METRIC\n"
        f"Ativo: {trade_metric.symbol}\n"
        f"Direção: {trade_metric.direction}\n"
        f"PnL: {trade_metric.pnl:+.2f} ({trade_metric.pnl_pct:+.2f}%)\n"
        f"Duração: {trade_metric.duration_minutes:.1f} min\n"
        f"Saída: {trade_metric.exit_reason}\n"
        f"Ciclo: {trade_metric.cycle_id}"
    )


def format_session_summary_message(summary: dict[str, Any]) -> str:
    """Formata uma mensagem textual para o resumo diário da sessão.

    Parâmetros:
        summary: Dicionário com os KPIs consolidados do dia.

    Retorno:
        Uma string pronta para envio em canal de notificação.
    """

    return (
        f"RESUMO DA SESSÃO\n"
        f"Data: {summary.get('session_date', 'N/A')}\n"
        f"Trades: {summary.get('total_trades', 0)}\n"
        f"Wins: {summary.get('wins', 0)} | Losses: {summary.get('losses', 0)}\n"
        f"Win rate: {summary.get('win_rate_pct', 0.0):.2f}%\n"
        f"PnL total: {summary.get('total_pnl', 0.0):+.2f}\n"
        f"Ciclos: {summary.get('total_cycles', 0)} | Ordens executadas: {summary.get('executed_orders', 0)}"
    )


def format_market_context_message(payload: dict[str, Any]) -> str:
    """Suprimida — mensagens de monitoramento de ciclo não são enviadas ao Telegram."""

    return ""


_DIAS_PT = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def format_market_closed_message(payload: dict[str, Any]) -> str:
    """Formata o aviso de mercado fechado com hora da próxima abertura Forex."""

    next_open_raw = payload.get("next_forex_open_utc", "")
    try:
        from datetime import datetime, timezone, timedelta
        _BRT = timezone(timedelta(hours=-3))
        dt = datetime.fromisoformat(str(next_open_raw).replace("Z", "+00:00"))
        dt_brt = dt.astimezone(_BRT)
        dia_semana = _DIAS_PT[dt_brt.weekday()]
        proxima = f"{dia_semana} {dt_brt.day:02d}/{dt_brt.month:02d} às {dt_brt.hour:02d}:{dt_brt.minute:02d} (Brasília)"
    except Exception:
        proxima = str(next_open_raw)

    closed = payload.get("closed_count", 0)
    forex_open = payload.get("forex_open", [])
    crypto_open = payload.get("crypto_open", [])
    forex_str = ", ".join(forex_open) if forex_open else "—"
    cripto_str = ", ".join(crypto_open) if crypto_open else "—"

    return (
        f"🔴 Mercado fechado\n"
        f"Próxima abertura: {proxima}\n"
        f"\n"
        f"Posições: {closed} fechadas\n"
        f"Forex: {forex_str}  |  Cripto: {cripto_str}"
    )


def format_market_opening_soon_message(payload: dict[str, Any]) -> str:
    """Formata o aviso de reabertura iminente do mercado Forex."""

    minutes = int(payload.get("minutes_until_open", 0))
    next_open_raw = payload.get("next_forex_open_utc", "")
    try:
        from datetime import datetime, timezone, timedelta
        _BRT = timezone(timedelta(hours=-3))
        dt = datetime.fromisoformat(str(next_open_raw).replace("Z", "+00:00"))
        dt_brt = dt.astimezone(_BRT)
        dia_semana = _DIAS_PT[dt_brt.weekday()]
        abertura = f"{dia_semana} {dt_brt.day:02d}/{dt_brt.month:02d} às {dt_brt.hour:02d}:{dt_brt.minute:02d} (Brasília)"
    except Exception:
        abertura = str(next_open_raw)

    return (
        f"🟡 Mercado abre em {minutes} min\n"
        f"Abertura: {abertura}\n"
        f"Prepare os gráficos — o robô já está monitorando."
    )


def format_ai_advice_message(payload: dict[str, Any]) -> str:
    """Formata uma recomendação de IA externa para envio opcional.

    Parâmetros:
        payload: Estrutura com o retorno da consulta de IA.

    Retorno:
        Uma string textual curta com o resumo da IA.
    """

    return (
        f"IA EXTERNA\n"
        f"Provedor: {payload.get('provider', 'N/A')}\n"
        f"Sucesso: {'sim' if payload.get('success') else 'não'}\n"
        f"Mensagem: {payload.get('message', 'N/A')}\n"
        f"Recomendação: {payload.get('recommendation', 'N/A')}"
    )


def format_session_started_message(payload: dict[str, Any]) -> str:
    """Mensagem de confirmação de que o bot foi ativado com sucesso."""
    from datetime import timezone, timedelta
    _BRT = timezone(timedelta(hours=-3))
    now_brt = __import__("datetime").datetime.now(_BRT)
    hora = now_brt.strftime("%d/%m/%Y às %H:%M (Brasília)")
    symbols = payload.get("symbols", [])
    mode = payload.get("mode", "live")
    balance = payload.get("balance")
    saldo = f"\nSaldo: $ {balance:,.2f}" if balance else ""
    simbolos = ", ".join(symbols) if symbols else "N/A"
    modo_label = "🟢 Demo (dry-run)" if mode in ("demo", "dry_run", "dry-run") else "🔴 Live"
    return (
        f"🤖 *Vuno Trader — ATIVO*\n"
        f"\n"
        f"Modo: {modo_label}\n"
        f"Símbolos: {simbolos}{saldo}\n"
        f"Iniciado: {hora}"
    )


def format_pre_signal_message(payload: dict[str, Any]) -> str:
    """Formata o alerta de pré-sinal enviado antes da entrada real."""

    symbol = payload.get("symbol", "?")
    direction = payload.get("direction", "?").upper()
    tf = payload.get("timeframe", "M1")
    trend_tf = payload.get("trend_timeframe", "H1")
    price = payload.get("price", 0.0)
    sl = payload.get("stop_loss", 0.0)
    tp = payload.get("take_profit", 0.0)
    reason = payload.get("reason", "")
    lot = payload.get("lot", 0.01)
    delay = int(payload.get("delay_seconds", 180)) // 60
    return (
        f"⚡ PRE-SINAL — entrada em ~{delay} min\n"
        f"{symbol} | {tf}/{trend_tf} | {direction}\n"
        f"Preco ref: {price:.5f}\n"
        f"SL: {sl:.5f} | TP: {tp:.5f}\n"
        f"Motivo: {reason}\n"
        f"Lote: {lot:.2f}"
    )


def format_notification(event_type: str, payload: dict[str, Any]) -> str:
    """Seleciona o formatter correto com base no tipo do evento.

    Parâmetros:
        event_type: Identificador textual do evento.
        payload: Estrutura serializável do evento.

    Retorno:
        Uma mensagem textual pronta para envio.
    """

    if event_type == "session_started":
        return format_session_started_message(payload)
    if event_type == "order_result":
        return format_order_result_message(payload)
    if event_type == "trade_closed":
        return format_trade_closed_message(payload)
    if event_type == "session_summary":
        return format_session_summary_message(payload)
    if event_type == "market_context":
        return format_market_context_message(payload)
    if event_type == "market_closed":
        return format_market_closed_message(payload)
    if event_type == "market_opening_soon":
        return format_market_opening_soon_message(payload)
    if event_type == "ai_advice":
        return format_ai_advice_message(payload)
    if event_type == "pre_signal":
        return format_pre_signal_message(payload)
    return f"EVENTO {event_type.upper()}\n{payload}"
