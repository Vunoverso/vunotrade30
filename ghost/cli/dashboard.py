"""Este módulo monta a visão textual da sessão e não acessa MT5 nem envia ordens.

Dependências externas: nenhuma.
Dependências internas: nenhuma.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from ghost.core.models import AssetType
from ghost.config.settings import get_symbol_settings


class SummaryRepositoryProtocol(Protocol):
    """Contrato mínimo para leitura do resumo consolidado da sessão."""

    def get_session_summary(self, session_date: date | None = None) -> dict[str, Any]: ...


class StatusStoreProtocol(Protocol):
    """Contrato mínimo para leitura do último snapshot operacional."""

    def get_last_status_snapshot(self) -> dict[str, Any]: ...


class AdaptiveReportProtocol(Protocol):
    """Contrato mínimo para consulta do relatório adaptativo."""

    def generate_report(self) -> dict[str, Any]: ...


class PsychologySummaryProtocol(Protocol):
    """Contrato mínimo para consulta do resumo psicológico."""

    def get_summary(self) -> dict[str, Any]: ...


def build_dashboard_snapshot(
    state_store: StatusStoreProtocol,
    metrics_repository: SummaryRepositoryProtocol,
    adaptive_service: AdaptiveReportProtocol,
    psychology_service: PsychologySummaryProtocol,
    session_date: date | None = None,
) -> dict[str, Any]:
    """Consolida os dados necessários para o dashboard textual.

    Parâmetros:
        state_store: Fonte do último snapshot operacional.
        metrics_repository: Fonte do resumo agregado da sessão.
        adaptive_service: Serviço de relatório adaptativo.
        psychology_service: Serviço de resumo psicológico.
        session_date: Data opcional da sessão desejada.

    Retorno:
        Um dicionário serializável com os dados do dashboard.
    """

    return {
        "status": state_store.get_last_status_snapshot(),
        "session": metrics_repository.get_session_summary(session_date=session_date),
        "adaptive": adaptive_service.generate_report(),
        "psychology": psychology_service.get_summary(),
    }


def render_dashboard_text(snapshot: dict[str, Any]) -> str:
    """Renderiza um painel textual enxuto para terminal.

    Parâmetros:
        snapshot: Estrutura consolidada do dashboard.

    Retorno:
        Uma string multi-linha pronta para saída em terminal.
    """

    status = snapshot.get("status", {})
    session = snapshot.get("session", {})
    adaptive = snapshot.get("adaptive", {})
    psychology = snapshot.get("psychology", {})
    market_summary = status.get("market_summary", {})
    symbols_by_status = status.get("symbols_by_status", {})
    latest_decisions = status.get("latest_decisions", {})
    opportunity_ranking = status.get("opportunity_ranking", [])
    strategy_summary = status.get("strategy_summary", {})
    execution_budget = status.get("execution_budget", {})
    forex_open = _filter_symbols_by_asset(symbols_by_status.get("open", []), AssetType.FOREX)
    crypto_open = _filter_symbols_by_asset(symbols_by_status.get("open", []), AssetType.CRYPTO)
    patterns = adaptive.get("patterns", {})
    top_patterns = sorted(
        patterns.items(),
        key=lambda item: int(item[1].get("loss_count", 0)),
        reverse=True,
    )[:5]
    emotion_map = psychology.get("emotional_patterns", {})
    lines = [
        "=== GHOST DASHBOARD ===",
        f"Data sessão: {session.get('session_date', 'N/A')}",
        f"Modo: {status.get('session_mode', 'N/A')} | Contexto: {status.get('context_hint', 'N/A')}",
        f"Mercado: abertas={market_summary.get('open', 0)} | baixa_liquidez={market_summary.get('low_liquidity', 0)} | fechadas={market_summary.get('closed', 0)} | desconectadas={market_summary.get('disconnected', 0)}",
        f"Forex ativos: {_format_symbol_list(forex_open)}",
        f"Cripto 24/7: {_format_symbol_list(crypto_open)}",
        f"Próxima abertura Forex: {status.get('next_forex_open_utc', 'N/A')}",
        f"Saldo: {status.get('balance', 0.0):.2f} | Equity: {status.get('equity', 0.0):.2f} | Profit: {status.get('profit', 0.0):+.2f}",
        f"Ciclo: {status.get('cycle_counter', 0)} | Abertas: {status.get('open_positions', 0)} | Execuções: {session.get('executed_orders', 0)}",
        f"Trades: {session.get('total_trades', 0)} | Wins: {session.get('wins', 0)} | Losses: {session.get('losses', 0)} | Win rate: {session.get('win_rate_pct', 0.0):.2f}%",
        f"PnL total: {session.get('total_pnl', 0.0):+.2f} | PnL médio: {session.get('average_pnl', 0.0):+.2f}",
        f"Eventos versionados: {session.get('decision_events', 0)} | Bloqueios por orçamento: {session.get('budget_blocked_events', 0)}",
        f"Símbolos calibrados: {session.get('calibrated_symbols', 0)} | Rodadas de calibração: {session.get('calibration_rounds', 0)}",
        f"Psicologia: score {psychology.get('psychology_score', 0)} | emoção {psychology.get('last_emotion', 'N/A')}",
        f"Padrões emocionais: fear={emotion_map.get('fear', 0)} greed={emotion_map.get('greed', 0)} regret={emotion_map.get('regret', 0)} overconfidence={emotion_map.get('overconfidence', 0)}",
        f"Memória adaptativa: {len(patterns)} padrões registrados",
    ]
    if execution_budget:
        asset_type_limits = execution_budget.get("asset_type_limits", {})
        selected_by_asset_type = execution_budget.get("selected_by_asset_type", {})
        lines.append(
            "Orçamento do ranking: "
            f"total={execution_budget.get('selected_candidates', 0)}/{execution_budget.get('max_total_executions', 0)} | "
            f"forex={selected_by_asset_type.get('forex', 0)}/{asset_type_limits.get('forex', 0)} | "
            f"cripto={selected_by_asset_type.get('crypto', 0)}/{asset_type_limits.get('crypto', 0)} | "
            f"bloqueadas={execution_budget.get('blocked_candidates', 0)}"
        )
    if strategy_summary:
        lines.append("Estratégias especializadas:")
        for strategy_name, usage_count in sorted(strategy_summary.items(), key=lambda item: item[1], reverse=True)[:5]:
            if strategy_name == "PADRAO_DIRECIONAL":
                continue
            lines.append(f"- {strategy_name}: {usage_count}")
    if top_patterns:
        lines.append("Top padrões de perda:")
        for pattern_name, pattern_payload in top_patterns:
            lines.append(
                f"- {pattern_payload.get('symbol', 'N/A')} | losses={int(pattern_payload.get('loss_count', 0))} | assinatura={pattern_name}"
            )
    if opportunity_ranking:
        lines.append("Ranking do ciclo:")
        for payload in opportunity_ranking:
            budget_status = "budget=ok" if payload.get("budget_allowed", False) else f"budget=blocked:{payload.get('budget_reason', 'n/a')}"
            lines.append(
                f"- {payload.get('ranking_position', 'N/A')}. {payload.get('symbol', 'N/A')} | score={float(payload.get('opportunity_score', 0.0)):.2f} | {payload.get('regime', 'N/A')} | {payload.get('signal', 'N/A')} | {budget_status}"
            )
    if latest_decisions:
        lines.append("Últimas decisões:")
        for symbol, payload in list(latest_decisions.items())[:5]:
            lines.append(
                f"- {symbol}: {payload.get('signal', 'N/A')} | {payload.get('strategy', 'N/A')} | {payload.get('reason', 'N/A')}"
            )
    return "\n".join(lines)


def _filter_symbols_by_asset(symbols: list[str], asset_type: AssetType) -> list[str]:
    return [symbol for symbol in symbols if get_symbol_settings(symbol).asset_type == asset_type]


def _format_symbol_list(symbols: list[str]) -> str:
    return ", ".join(symbols) if symbols else "nenhum"
