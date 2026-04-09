"""Este módulo faz composição de runtime e mock data para a CLI e não implementa parsing de argumentos.

Dependências externas: nenhuma.
Dependências internas: ghost.config, ghost.core, ghost.learning, ghost.notifications, ghost.persistence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from ghost.config.secrets import SecretSettings, load_secret_settings
from ghost.config.settings import ALL_SYMBOLS, FAST_TIMEFRAME, PIVOT_TIMEFRAME, SLOW_TIMEFRAME
from ghost.core.engine import TradingEngine
from ghost.core.execution import OrderExecutionService
from ghost.core.market import MarketDataService, MetaTrader5Gateway, MockMt5Gateway
from ghost.core.risk import RiskManager
from ghost.core.specialized_strategy import SpecializedStrategyService
from ghost.core.trailing import TrailingManager
from ghost.learning.adaptive import AdaptiveLearningService
from ghost.learning.psychology import TradingPsychologyService
from ghost.ml.runtime_scorer import ShadowScorer
from ghost.ml.challenger_adjuster import ChallengerAdjuster
from ghost.ml.rollback_guard import RollbackGuard
from ghost.ml.ranker import MLRanker
from ghost.notifications.telegram import TelegramNotifier
from ghost.persistence.metrics import SqliteMetricsRepository
from ghost.persistence.state import JsonAdaptiveStore, JsonPsychologyStore, RuntimeStateStore
from ghost.ai.advisory import ExternalAIAdvisor


@dataclass
class RuntimeComponents:
    """Agrupa os serviços montados pela CLI para um comando."""

    engine: TradingEngine
    state_store: RuntimeStateStore
    metrics_repository: SqliteMetricsRepository
    adaptive_service: AdaptiveLearningService
    psychology_service: TradingPsychologyService
    notifier: TelegramNotifier
    market_data_service: MarketDataService
    secret_settings: SecretSettings


def build_runtime_components(
    project_root: Path,
    data_dir: Path,
    use_mock: bool,
    dry_run: bool,
    engine_symbols: Sequence[str] | None = None,
    mock_symbols: Sequence[str] | None = None,
    mock_bars: int = 600,
) -> RuntimeComponents:
    """Monta todos os serviços necessários para um comando da CLI.

    Parâmetros:
        project_root: Raiz do projeto para leitura de .env.
        data_dir: Diretório base de persistência da execução.
        use_mock: Indica se o runtime deve usar gateway mock.
        dry_run: Indica se o executor deve bloquear envio real de ordens.
        engine_symbols: Lista opcional de símbolos operados pelo engine.
        mock_symbols: Lista opcional de símbolos para seed do gateway mock.
        mock_bars: Quantidade de barras sintéticas para o gateway mock.

    Retorno:
        Um objeto RuntimeComponents com os serviços montados.
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    secret_settings = load_secret_settings(env_file=resolve_env_file(project_root))
    gateway = build_gateway(use_mock=use_mock)
    if use_mock:
        seed_mock_gateway(gateway, symbols=tuple(mock_symbols or ALL_SYMBOLS), bars=mock_bars)
    market_data_service = MarketDataService(gateway=gateway, secret_settings=secret_settings)
    execution_service = OrderExecutionService(market_data_service=market_data_service, dry_run=dry_run)
    state_store = RuntimeStateStore(base_path=data_dir)
    metrics_repository = SqliteMetricsRepository(base_path=data_dir)
    adaptive_service = AdaptiveLearningService(store=JsonAdaptiveStore(data_dir))
    psychology_service = TradingPsychologyService(store=JsonPsychologyStore(data_dir))
    specialized_strategy = SpecializedStrategyService()
    notifier = TelegramNotifier(secret_settings=secret_settings)
    engine = TradingEngine(
        market_data_service=market_data_service,
        execution_service=execution_service,
        risk_manager=RiskManager(),
        trailing_manager=TrailingManager(),
        adaptive_engine=adaptive_service,
        psychology_engine=psychology_service,
        adaptive_sizing=adaptive_service,
        specialized_strategy=specialized_strategy,
        state_store=state_store,
        metrics_repository=metrics_repository,
        notifier=notifier,
        symbols=tuple(engine_symbols or ALL_SYMBOLS),
        shadow_scorer=ShadowScorer(base_path=data_dir),
        challenger_adjuster=ChallengerAdjuster(base_path=data_dir),
        rollback_guard=RollbackGuard(base_path=data_dir),
        ranker=MLRanker(base_path=data_dir),
        advisor=ExternalAIAdvisor(secret_settings=secret_settings),
        _config_override_path=data_dir / "config_override.json",
    )
    return RuntimeComponents(
        engine=engine,
        state_store=state_store,
        metrics_repository=metrics_repository,
        adaptive_service=adaptive_service,
        psychology_service=psychology_service,
        notifier=notifier,
        market_data_service=market_data_service,
        secret_settings=secret_settings,
    )


def build_gateway(use_mock: bool) -> Any:
    """Monta o gateway MT5 real ou mock conforme o modo solicitado.

    Parâmetros:
        use_mock: Indica se o gateway mock deve ser usado.

    Retorno:
        O gateway compatível com o contrato do MarketDataService.
    """

    if use_mock:
        return MockMt5Gateway()
    try:
        return MetaTrader5Gateway()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc


def resolve_env_file(project_root: Path) -> Path | None:
    """Resolve o melhor arquivo .env disponível para a CLI.

    Parâmetros:
        project_root: Raiz do projeto vuno-trader30.

    Retorno:
        O caminho do .env local do projeto ou None quando ausente.
    """

    candidate = project_root / ".env"
    if candidate.exists():
        return candidate
    return None


def seed_mock_gateway(gateway: MockMt5Gateway, symbols: Sequence[str], bars: int) -> None:
    """Preenche o gateway mock com conta, ticks e candles sintéticos.

    Parâmetros:
        gateway: Gateway mock a ser populado.
        symbols: Símbolos que receberão dados sintéticos.
        bars: Quantidade de barras sintéticas por símbolo.

    Retorno:
        Nenhum.
    """

    now = datetime.now(tz=UTC)
    gateway.account = build_runtime_object(
        balance=1000.0,
        equity=1000.0,
        profit=0.0,
        margin=0.0,
        margin_free=1000.0,
        margin_level=0.0,
        trade_allowed=True,
        trade_mode=0,
        server="mock-demo",
        company="mock-broker",
        login=123456,
    )
    for symbol in symbols:
        base_price = base_price_for_symbol(symbol)
        spread = 0.02 if symbol.endswith("JPY") else 0.0002
        if symbol.startswith(("BTC", "ETH", "BNB", "XRP", "ADA")):
            spread = max(base_price * 0.0005, 0.1)
        m1_rates = generate_rates(now=now, bars=bars, minutes_per_bar=1, base_price=base_price)
        h1_rates = generate_rates(now=now, bars=max(80, bars // 60), minutes_per_bar=60, base_price=base_price)
        d1_rates = generate_rates(now=now, bars=max(10, bars // 1440), minutes_per_bar=1440, base_price=base_price)
        gateway.rates[(symbol, FAST_TIMEFRAME, 0)] = m1_rates
        gateway.rates[(symbol, SLOW_TIMEFRAME, 0)] = h1_rates
        gateway.rates[(symbol, PIVOT_TIMEFRAME, 0)] = d1_rates
        gateway.rates[(symbol, PIVOT_TIMEFRAME, 1)] = d1_rates[-1:]
        last_close = float(m1_rates[-1]["close"])
        gateway.symbol_ticks[symbol] = build_runtime_object(time=int(now.timestamp()), bid=last_close - (spread / 2.0), ask=last_close + (spread / 2.0))
        gateway.symbol_info_map[symbol] = build_runtime_object(volume_min=0.01, volume_max=5.0, volume_step=0.01, point=0.0001, stops_level=0)


def generate_rates(now: datetime, bars: int, minutes_per_bar: int, base_price: float) -> list[dict[str, Any]]:
    """Gera candles sintéticos coerentes para o modo mock.

    Parâmetros:
        now: Timestamp de referência.
        bars: Quantidade de barras desejada.
        minutes_per_bar: Intervalo do timeframe em minutos.
        base_price: Preço de referência do ativo.

    Retorno:
        Uma lista serializável de candles no formato esperado pelo gateway mock.
    """

    rates: list[dict[str, Any]] = []
    point = max(base_price * 0.0005, 0.0001)
    for index in range(bars):
        candle_time = now - timedelta(minutes=(bars - index) * minutes_per_bar)
        wave = math.sin(index / 7.0) * point * 1.6
        drift = (index / max(bars, 1)) * point * 0.4
        close_price = base_price + wave + drift
        open_price = close_price - (math.cos(index / 5.0) * point * 0.4)
        high_price = max(open_price, close_price) + (point * 0.6)
        low_price = min(open_price, close_price) - (point * 0.6)
        rates.append(
            {
                "time": int(candle_time.timestamp()),
                "open": round(open_price, 6),
                "high": round(high_price, 6),
                "low": round(low_price, 6),
                "close": round(close_price, 6),
                "tick_volume": 100 + (index % 20) * 5,
            }
        )
    return rates


def base_price_for_symbol(symbol: str) -> float:
    """Retorna um preço base plausível para o ativo no modo mock.

    Parâmetros:
        symbol: Símbolo consultado.

    Retorno:
        Um preço base plausível para seed dos candles sintéticos.
    """

    if symbol.endswith("JPY"):
        return 150.0
    if symbol == "BTCUSD":
        return 65000.0
    if symbol == "ETHUSD":
        return 3200.0
    if symbol == "BNBUSD":
        return 580.0
    if symbol == "XRPUSD":
        return 0.62
    if symbol == "ADAUSD":
        return 0.48
    return 1.10


def build_runtime_object(**kwargs: Any) -> Any:
    """Cria um objeto leve com atributos dinâmicos para testes e mocks.

    Parâmetros:
        kwargs: Atributos que devem existir no objeto retornado.

    Retorno:
        Um objeto simples com os atributos informados.
    """

    return type("RuntimeObject", (), kwargs)()
