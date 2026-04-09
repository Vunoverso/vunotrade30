"""Este módulo faz parsing de comandos da CLI e não monta o runtime nem valida ambiente real sozinho.

Dependências externas: nenhuma.
Dependências internas: ghost.backtest, ghost.cli, ghost.config.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from ghost.ai.advisory import ExternalAIAdvisor
from ghost.backtest.calibration import ConfluenceCalibrator
from ghost.backtest.engine import BacktestEngine, BacktestExecutionConfig
from ghost.backtest.report import BacktestReportBuilder
from ghost.cli.dashboard import build_dashboard_snapshot, render_dashboard_text
from ghost.cli.preflight import run_live_preflight
from ghost.cli.runtime import RuntimeComponents, build_runtime_components, resolve_env_file
from ghost.config.secrets import load_secret_settings
from ghost.config.settings import ALL_SYMBOLS, BACKTEST_DEFAULT_COMMISSION_PER_LOT, BACKTEST_DEFAULT_DAYS, BACKTEST_DEFAULT_INITIAL_BALANCE, BACKTEST_DEFAULT_SLIPPAGE_BPS, BACKTEST_DEFAULT_SPREAD_BPS, BACKTEST_DEFAULT_SYMBOLS, CONFLUENCE_CALIBRATION_REPORT_FILE_NAME, FAST_TIMEFRAME, LIVE_PREFLIGHT_DEFAULT_SYMBOLS, PIVOT_TIMEFRAME, REENTRY_MAX_COUNT, SLOW_TIMEFRAME, TREND_FAST_CANDLES, TREND_SLOW_CANDLES, configure_logging, get_symbol_settings, load_config_override
from ghost.core.analysis import build_technical_analysis
from ghost.core.models import CalibrationRunRecord, SymbolConfluenceProfile
from ghost.learning.trade_report import TradeReportService, _trade_metric_to_canonical
from ghost.notifications.telegram import TelegramNotifier
from ghost.persistence.metrics import SqliteMetricsRepository
from ghost.persistence.state import JsonPsychologyStore


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada principal da CLI do projeto.

    Parâmetros:
        argv: Lista opcional de argumentos para testes e invocação programática.

    Retorno:
        Código de saída do processo.
    """

    parser = _build_parser()
    args = parser.parse_args(argv)
    configure_logging(log_level=args.log_level)
    # Aplica overrides do dashboard antes de qualquer componente ser criado
    _data_dir = Path(getattr(args, "data_dir", DEFAULT_DATA_DIR) or DEFAULT_DATA_DIR)
    load_config_override(_data_dir / "config_override.json")
    return args.handler(args)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ghost", description="CLI do robô trader GHOST 3.0")
    parser.add_argument("--log-level", default="INFO", help="Nível mínimo de log estruturado")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Executa o engine em loop contínuo")
    _add_runtime_arguments(run_parser)
    run_parser.set_defaults(handler=_handle_run)

    run_once_parser = subparsers.add_parser("run-once", help="Executa um único ciclo do engine")
    _add_runtime_arguments(run_once_parser)
    run_once_parser.set_defaults(handler=_handle_run_once)

    backtest_parser = subparsers.add_parser("backtest", help="Executa backtest simplificado")
    backtest_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e relatórios")
    backtest_parser.add_argument("--days", type=int, default=BACKTEST_DEFAULT_DAYS, help="Dias históricos aproximados do replay")
    backtest_parser.add_argument("--initial-balance", type=float, default=BACKTEST_DEFAULT_INITIAL_BALANCE, help="Banca inicial do backtest")
    backtest_parser.add_argument("--symbols", nargs="+", default=list(BACKTEST_DEFAULT_SYMBOLS), help="Símbolos incluídos no backtest")
    backtest_parser.add_argument("--output", type=Path, default=None, help="Arquivo JSON de saída do relatório")
    backtest_parser.add_argument("--mock", action="store_true", help="Usa ambiente mock ao invés de MT5 real")
    backtest_parser.add_argument("--spread-bps", type=float, default=BACKTEST_DEFAULT_SPREAD_BPS, help="Spread sintético aplicado no replay em basis points")
    backtest_parser.add_argument("--slippage-bps", type=float, default=BACKTEST_DEFAULT_SLIPPAGE_BPS, help="Slippage sintético aplicado no replay em basis points")
    backtest_parser.add_argument("--commission-per-lot", type=float, default=BACKTEST_DEFAULT_COMMISSION_PER_LOT, help="Comissão round-turn por lote no replay")
    backtest_parser.add_argument("--max-reentries", type=int, default=REENTRY_MAX_COUNT, help="Quantidade máxima de reentradas por setup após stop")
    backtest_parser.set_defaults(handler=_handle_backtest)

    calibration_parser = subparsers.add_parser("calibrate-confluence", help="Executa calibração controlada de pesos e thresholds por símbolo")
    calibration_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado, métricas e relatórios")
    calibration_parser.add_argument("--days", type=int, default=BACKTEST_DEFAULT_DAYS, help="Dias históricos aproximados usados na calibração")
    calibration_parser.add_argument("--initial-balance", type=float, default=BACKTEST_DEFAULT_INITIAL_BALANCE, help="Banca inicial do replay controlado")
    calibration_parser.add_argument("--symbols", nargs="+", default=list(BACKTEST_DEFAULT_SYMBOLS), help="Símbolos incluídos na calibração")
    calibration_parser.add_argument("--output", type=Path, default=None, help="Arquivo JSON de saída do relatório de calibração")
    calibration_parser.add_argument("--mock", action="store_true", help="Usa ambiente mock ao invés de MT5 real")
    calibration_parser.add_argument("--persist", action="store_true", help="Persiste o perfil recomendado por símbolo no SQLite local")
    calibration_parser.set_defaults(handler=_handle_calibrate_confluence)

    preflight_parser = subparsers.add_parser("preflight-live", help="Valida MT5 e Telegram sem enviar ordens")
    preflight_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e métricas")
    preflight_parser.add_argument("--symbols", nargs="+", default=list(LIVE_PREFLIGHT_DEFAULT_SYMBOLS), help="Símbolos mínimos usados na validação do feed")
    preflight_parser.add_argument("--mock", action="store_true", help="Usa gateway mock para validar o caminho de execução local")
    preflight_parser.add_argument("--allow-real-account", action="store_true", help="Não bloqueia o preflight quando a conta detectada parece real")
    preflight_parser.add_argument("--telegram-test", action="store_true", help="Envia mensagem de teste ao Telegram quando configurado")
    preflight_parser.set_defaults(handler=_handle_preflight_live)

    summary_parser = subparsers.add_parser("summary", help="Mostra o resumo consolidado da sessão")
    summary_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de métricas")
    summary_parser.add_argument("--date", dest="session_date", default=None, help="Data UTC da sessão no formato AAAA-MM-DD")
    summary_parser.add_argument("--notify", action="store_true", help="Envia o resumo ao Telegram quando configurado")
    summary_parser.set_defaults(handler=_handle_summary)

    dashboard_parser = subparsers.add_parser("dashboard", help="Renderiza um dashboard textual da sessão")
    dashboard_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e métricas")
    dashboard_parser.add_argument("--date", dest="session_date", default=None, help="Data UTC da sessão no formato AAAA-MM-DD")
    dashboard_parser.set_defaults(handler=_handle_dashboard)

    ai_parser = subparsers.add_parser("ai-advice", help="Consulta IA externa opcional fora do loop principal")
    ai_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e métricas")
    ai_parser.add_argument("--symbol", default="EURUSD", help="Símbolo usado para montar o contexto da IA")
    ai_parser.add_argument("--provider", choices=["auto", "openai", "kimi", "swe15"], default="auto", help="Provedor desejado para a consulta opcional")
    ai_parser.add_argument("--mock", action="store_true", help="Usa ambiente mock para montar o contexto sem MT5 real")
    ai_parser.set_defaults(handler=_handle_ai_advice)

    compare_parser = subparsers.add_parser("compare-sessions", help="Gera comparativo canônico entre live, replay e hipótese")
    compare_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de métricas")
    compare_parser.add_argument("--start", dest="start_date", default=None, help="Início do período no formato AAAA-MM-DD (padrão: 30 dias atrás)")
    compare_parser.add_argument("--end", dest="end_date", default=None, help="Fim do período no formato AAAA-MM-DD (padrão: hoje)")
    compare_parser.add_argument("--json", dest="output_json", action="store_true", help="Emite saída em JSON ao invés de texto")
    compare_parser.add_argument("--backfill-legacy", action="store_true", help="Migra trade_metrics legados para canonical_trades antes do comparativo")
    compare_parser.set_defaults(handler=_handle_compare_sessions)

    dash_web_parser = subparsers.add_parser("dashboard-web", help="Inicia o dashboard web em http://localhost:8080")
    dash_web_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e métricas")
    dash_web_parser.add_argument("--host", default="127.0.0.1", help="Interface de escuta do servidor web")
    dash_web_parser.add_argument("--port", type=int, default=8080, help="Porta de escuta do servidor web")
    dash_web_parser.set_defaults(handler=_handle_dashboard_web)

    report_parser = subparsers.add_parser("trade-report", help="Gera relatório de análise de trades em linguagem simples")
    report_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de métricas")
    report_parser.add_argument("--days", type=int, default=30, help="Quantos dias de histórico analisar (padrão: 30)")
    report_parser.add_argument("--save", action="store_true", help="Salva o relatório em arquivo .txt no data/reports")
    report_parser.set_defaults(handler=_handle_trade_report)

    psy_reset_parser = subparsers.add_parser("psychology-reset", help="Reseta o estado psicológico do robô (remove bloqueio por perdas consecutivas)")
    psy_reset_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado")
    psy_reset_parser.set_defaults(handler=_handle_psychology_reset)

    return parser


def _add_runtime_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Diretório base de estado e métricas")
    parser.add_argument("--dry-run", action="store_true", help="Força modo sem envio real de ordens")
    parser.add_argument("--live-orders", action="store_true", help="Permite envio real de ordens após preflight bem-sucedido")
    parser.add_argument("--mock", action="store_true", help="Usa um ambiente sintético sem MT5 real")
    parser.add_argument("--symbols", nargs="+", default=list(ALL_SYMBOLS), help="Limita os símbolos operados pelo engine neste comando")
    parser.add_argument("--allow-real-account", action="store_true", help="Permite seguir mesmo se o preflight detectar conta real")
    parser.add_argument("--telegram-test", action="store_true", help="Envia mensagem de teste ao Telegram durante o preflight")


def _handle_run(args: argparse.Namespace) -> int:
    dry_run = _resolve_dry_run(args)
    components = build_runtime_components(project_root=PROJECT_ROOT, data_dir=args.data_dir, use_mock=args.mock, dry_run=dry_run, engine_symbols=tuple(args.symbols))
    try:
        preflight_report = _maybe_run_preflight(args, components, dry_run=dry_run)
        if preflight_report is not None and not preflight_report["passed"]:
            sys.stdout.write(json.dumps(preflight_report, ensure_ascii=False, indent=2) + "\n")
            return 2
        components.engine.run_forever()
        return 0
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _handle_run_once(args: argparse.Namespace) -> int:
    dry_run = _resolve_dry_run(args)
    components = build_runtime_components(project_root=PROJECT_ROOT, data_dir=args.data_dir, use_mock=args.mock, dry_run=dry_run, engine_symbols=tuple(args.symbols))
    try:
        preflight_report = _maybe_run_preflight(args, components, dry_run=dry_run)
        if preflight_report is not None and not preflight_report["passed"]:
            sys.stdout.write(json.dumps(preflight_report, ensure_ascii=False, indent=2) + "\n")
            return 2
        cycle_metric = components.engine.run_cycle()
        sys.stdout.write(
            json.dumps(
                {
                    "cycle_id": cycle_metric.cycle_id,
                    "timestamp": cycle_metric.timestamp.astimezone(UTC).isoformat(),
                    "analyzed_symbols": cycle_metric.analyzed_symbols,
                    "attempted_orders": cycle_metric.attempted_orders,
                    "executed_orders": cycle_metric.executed_orders,
                    "active_filters": cycle_metric.active_filters,
                    "module_errors": cycle_metric.module_errors,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        return 0
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _handle_backtest(args: argparse.Namespace) -> int:
    symbols = tuple(args.symbols)
    components = build_runtime_components(
        project_root=PROJECT_ROOT,
        data_dir=args.data_dir,
        use_mock=args.mock,
        dry_run=True,
        mock_symbols=symbols,
        mock_bars=max(args.days * 24 * 60, 600),
    )
    try:
        if not components.market_data_service.is_connected() and not components.market_data_service.connect(symbols=symbols):
            return 1
        backtest_engine = BacktestEngine(
            data_provider=components.market_data_service.fetch_candles,
            config=BacktestExecutionConfig(
                spread_bps=args.spread_bps,
                slippage_bps=args.slippage_bps,
                commission_per_lot=args.commission_per_lot,
                max_reentries=args.max_reentries,
            ),
        )
        results = backtest_engine.run(days=args.days, symbols=symbols, initial_balance=args.initial_balance)
        report_builder = BacktestReportBuilder()
        report = report_builder.build_summary(results)
        output_path = args.output or (args.data_dir / "reports" / "backtest_report.json")
        report_builder.save_json_report(report, output_path)
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return 0
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _handle_calibrate_confluence(args: argparse.Namespace) -> int:
    symbols = tuple(args.symbols)
    components = build_runtime_components(
        project_root=PROJECT_ROOT,
        data_dir=args.data_dir,
        use_mock=args.mock,
        dry_run=True,
        mock_symbols=symbols,
        mock_bars=max(args.days * 24 * 60, 1200),
    )
    try:
        if not components.market_data_service.is_connected() and not components.market_data_service.connect(symbols=symbols):
            return 1
        calibrator = ConfluenceCalibrator(
            data_provider=components.market_data_service.fetch_candles,
            execution_config=BacktestExecutionConfig(
                spread_bps=BACKTEST_DEFAULT_SPREAD_BPS,
                slippage_bps=BACKTEST_DEFAULT_SLIPPAGE_BPS,
                commission_per_lot=BACKTEST_DEFAULT_COMMISSION_PER_LOT,
                max_reentries=REENTRY_MAX_COUNT,
            ),
        )
        report = calibrator.run(days=args.days, symbols=symbols, initial_balance=args.initial_balance)
        components.metrics_repository.record_calibration_run(
            CalibrationRunRecord(
                run_id=str(report.get("run_id", datetime.now(tz=UTC).strftime("%Y%m%d%H%M%S"))),
                generated_at=datetime.fromisoformat(str(report.get("generated_at_utc", datetime.now(tz=UTC).isoformat()))),
                days=args.days,
                initial_balance=args.initial_balance,
                symbols=symbols,
                candidate_count=int(report.get("candidates_evaluated", 0)),
                payload=report,
            )
        )
        if args.persist:
            for symbol, payload in report.get("symbols", {}).items():
                recommended_profile = payload.get("recommended_profile")
                if not recommended_profile:
                    continue
                components.metrics_repository.upsert_confluence_profile(
                    SymbolConfluenceProfile(
                        symbol=symbol,
                        source=str(recommended_profile.get("source", "backtest:unknown")),
                        threshold_trending=float(recommended_profile.get("threshold_trending", 0.60)),
                        threshold_ranging=float(recommended_profile.get("threshold_ranging", 0.70)),
                        threshold_volatile=float(recommended_profile.get("threshold_volatile", 0.80)),
                        weights_trending=dict(recommended_profile.get("weights_trending", {})),
                        weights_ranging=dict(recommended_profile.get("weights_ranging", {})),
                        weights_volatile=dict(recommended_profile.get("weights_volatile", {})),
                        calibration_score=float(recommended_profile.get("calibration_score", 0.0)),
                        metrics=dict(recommended_profile.get("metrics", {})),
                        updated_at=datetime.now(tz=UTC),
                    )
                )
        output_path = args.output or (args.data_dir / "reports" / CONFLUENCE_CALIBRATION_REPORT_FILE_NAME)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return 0
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _handle_summary(args: argparse.Namespace) -> int:
    data_dir = args.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    metrics_repository = SqliteMetricsRepository(data_dir)
    summary = metrics_repository.get_session_summary(session_date=_parse_session_date(args.session_date))
    if args.notify:
        secret_settings = load_secret_settings(env_file=resolve_env_file(PROJECT_ROOT))
        notifier = TelegramNotifier(secret_settings)
        try:
            notifier.notify("session_summary", summary)
        finally:
            notifier.stop()
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return 0


def _handle_dashboard(args: argparse.Namespace) -> int:
    components = build_runtime_components(project_root=PROJECT_ROOT, data_dir=args.data_dir, use_mock=True, dry_run=True)
    try:
        dashboard_snapshot = build_dashboard_snapshot(
            state_store=components.state_store,
            metrics_repository=components.metrics_repository,
            adaptive_service=components.adaptive_service,
            psychology_service=components.psychology_service,
            session_date=_parse_session_date(args.session_date),
        )
        sys.stdout.write(render_dashboard_text(dashboard_snapshot) + "\n")
        return 0
    finally:
        components.notifier.stop()


def _handle_dashboard_web(args: argparse.Namespace) -> int:
    """Inicia o servidor web do dashboard e abre o navegador."""
    import webbrowser

    import uvicorn

    from ghost.dashboard.server import app, configure

    data_dir = args.data_dir.resolve() if not args.data_dir.is_absolute() else args.data_dir
    configure(data_dir)
    url = f"http://{args.host}:{args.port}"
    sys.stdout.write(f"[dashboard-web] Abrindo em {url}\n")
    sys.stdout.flush()
    webbrowser.open(url)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _handle_psychology_reset(args: argparse.Namespace) -> int:
    """Reseta o estado psicológico do robô, removendo bloqueio por perdas consecutivas."""
    data_dir = Path(args.data_dir)
    store = JsonPsychologyStore(base_path=data_dir)
    current = store.load_psychology_state()
    old_emotion = current.get("last_emotion", "NEUTRAL")
    old_losses = current.get("consecutive_losses", 0)
    old_score = current.get("psychology_score", 75)

    store.save_psychology_state({
        **current,
        "last_emotion": "NEUTRAL",
        "consecutive_losses": 0,
        "consecutive_wins": 0,
        "losses_by_symbol": {},
        "psychology_score": max(int(old_score), 60),
    })

    sys.stdout.write(
        f"[psychology-reset] Estado anterior: emoção={old_emotion}, perdas seguidas={old_losses}, score={old_score}\n"
        f"[psychology-reset] Resetado para: emoção=NEUTRAL, perdas seguidas=0, score={max(int(old_score), 60)}\n"
        "[psychology-reset] Robô liberado para novas entradas.\n"
    )
    return 0


def _handle_trade_report(args: argparse.Namespace) -> int:
    """Lê trades fechados do banco e imprime relatório em linguagem simples."""
    data_dir = Path(args.data_dir)
    repo = SqliteMetricsRepository(base_path=data_dir)
    end_dt = datetime.now(tz=UTC)
    start_dt = end_dt - timedelta(days=args.days)

    # Lê canonical_trades (formato novo) e trade_metrics (formato legado)
    canonical = repo.list_canonical_trades(start_dt=start_dt, end_dt=end_dt, limit=2000)
    raw_metrics = repo.list_trade_metrics(start_dt=start_dt, end_dt=end_dt, limit=2000)

    # Merge: canonical tem prioridade; trade_metrics completa o que falta
    canonical_cycle_ids = {t.cycle_id for t in canonical}
    legacy = [_trade_metric_to_canonical(tm) for tm in raw_metrics if tm.cycle_id not in canonical_cycle_ids]
    all_trades = canonical + legacy

    report_text = TradeReportService().analyse(all_trades)
    sys.stdout.write(report_text + "\n")
    if args.save:
        reports_dir = data_dir / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M")
        out_path = reports_dir / f"trade_report_{stamp}.txt"
        out_path.write_text(report_text, encoding="utf-8")
        sys.stdout.write(f"[trade-report] Salvo em {out_path}\n")
    return 0


def _handle_preflight_live(args: argparse.Namespace) -> int:
    components = build_runtime_components(project_root=PROJECT_ROOT, data_dir=args.data_dir, use_mock=args.mock, dry_run=True)
    try:
        report = run_live_preflight(
            market_data_service=components.market_data_service,
            notifier=components.notifier,
            secret_settings=components.secret_settings,
            symbols=tuple(args.symbols),
            allow_real_account=args.allow_real_account,
            telegram_test=args.telegram_test,
            require_credentials=not args.mock,
        )
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return 0 if report["passed"] else 2
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _handle_ai_advice(args: argparse.Namespace) -> int:
    components = build_runtime_components(
        project_root=PROJECT_ROOT,
        data_dir=args.data_dir,
        use_mock=args.mock,
        dry_run=True,
        engine_symbols=(args.symbol,),
        mock_symbols=(args.symbol,),
    )
    try:
        if not components.market_data_service.is_connected() and not components.market_data_service.connect(symbols=(args.symbol,)):
            payload = {
                "provider": args.provider,
                "configured": False,
                "success": False,
                "message": "não foi possível conectar ao mercado para montar o contexto da IA",
            }
            sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            return 1
        tick_snapshot = components.market_data_service.fetch_tick(args.symbol)
        fast_candle_data = components.market_data_service.fetch_candles(args.symbol, timeframe=FAST_TIMEFRAME, count=TREND_FAST_CANDLES)
        slow_candle_data = components.market_data_service.fetch_candles(args.symbol, timeframe=SLOW_TIMEFRAME, count=TREND_SLOW_CANDLES)
        daily_candle_data = components.market_data_service.fetch_candles(args.symbol, timeframe=PIVOT_TIMEFRAME, count=1, start_position=1)
        if tick_snapshot is None or fast_candle_data.empty or slow_candle_data.empty:
            payload = {
                "provider": args.provider,
                "configured": False,
                "success": False,
                "message": "dados insuficientes para montar o contexto da IA",
            }
            sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            return 1
        symbol_settings = get_symbol_settings(args.symbol)
        technical_analysis = build_technical_analysis(
            symbol=args.symbol,
            asset_type=symbol_settings.asset_type,
            market_status=components.market_data_service.get_market_status(args.symbol),
            bid_price=tick_snapshot.bid,
            ask_price=tick_snapshot.ask,
            fast_candle_data=fast_candle_data,
            slow_candle_data=slow_candle_data,
            daily_candle_data=daily_candle_data,
        )
        ai_advisor = ExternalAIAdvisor(secret_settings=components.secret_settings)
        payload = ai_advisor.advise_for_symbol(
            symbol=args.symbol,
            technical_analysis=technical_analysis,
            session_summary=components.metrics_repository.get_session_summary(),
            last_status_snapshot=components.state_store.get_last_status_snapshot(),
            provider=args.provider,
        )
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0 if payload.get("success") else 2
    finally:
        components.market_data_service.disconnect()
        components.notifier.stop()


def _resolve_dry_run(args: argparse.Namespace) -> bool:
    if args.dry_run and args.live_orders:
        raise SystemExit("use apenas um entre --dry-run e --live-orders")
    if args.live_orders:
        return False
    return True


def _maybe_run_preflight(args: argparse.Namespace, components: RuntimeComponents, dry_run: bool) -> dict[str, Any] | None:
    if args.mock:
        return None
    if dry_run or args.live_orders:
        return run_live_preflight(
            market_data_service=components.market_data_service,
            notifier=components.notifier,
            secret_settings=components.secret_settings,
            symbols=LIVE_PREFLIGHT_DEFAULT_SYMBOLS,
            allow_real_account=args.allow_real_account,
            telegram_test=args.telegram_test and args.live_orders,
            require_credentials=True,
        )
    return None


def _parse_session_date(raw_value: str | None) -> date | None:
    if raw_value in {None, ""}:
        return None
    return date.fromisoformat(raw_value)


def _handle_compare_sessions(args: argparse.Namespace) -> int:
    """Gera comparativo canônico entre live, replay e hipótese para um período."""

    from ghost.persistence.reconciliation import CanonicalReconciler

    data_dir: Path = args.data_dir
    repository = SqliteMetricsRepository(base_path=data_dir)
    reconciler = CanonicalReconciler(repository=repository)

    end_dt = datetime.combine(
        date.fromisoformat(args.end_date) if args.end_date else datetime.now(tz=UTC).date(),
        datetime.max.time(),
    ).replace(tzinfo=UTC)
    start_dt = datetime.combine(
        date.fromisoformat(args.start_date) if args.start_date else (end_dt.date() - timedelta(days=30)),
        datetime.min.time(),
    ).replace(tzinfo=UTC)

    if args.backfill_legacy:
        created = reconciler.back_fill_from_legacy()
        if not args.output_json:
            print(f"back-fill legado: {created} registros criados em canonical_trades")

    report = reconciler.generate_comparative_report(start_dt=start_dt, end_dt=end_dt)

    if args.output_json:
        import dataclasses
        def _to_dict(obj: Any) -> Any:
            if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
                return {k: _to_dict(v) for k, v in dataclasses.asdict(obj).items()}
            if isinstance(obj, datetime):
                return obj.isoformat()
            if isinstance(obj, dict):
                return {k: _to_dict(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [_to_dict(i) for i in obj]
            return obj
        print(json.dumps(_to_dict(report), ensure_ascii=False, indent=2))
    else:
        print(reconciler.render_text_report(report))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())