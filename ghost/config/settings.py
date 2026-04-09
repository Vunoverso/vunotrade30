"""Este módulo faz a configuração estática do projeto e não faz leitura de segredos nem integração com serviços externos.

Dependências externas: logging, json.
Dependências internas: ghost.core.models.
"""

from __future__ import annotations

import json
import logging
import logging.config
import pathlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ghost.core.models import AssetType


PROJECT_NAME = "GHOST"
PROJECT_VERSION = "3.0.0"
DATABASE_SCHEMA_VERSION = 1
RUNTIME_EVENTS_SCHEMA_VERSION = 1
CONFLUENCE_PROFILE_SCHEMA_VERSION = 1
CALIBRATION_RUNS_SCHEMA_VERSION = 1
CANONICAL_DECISIONS_SCHEMA_VERSION = 1
CANONICAL_ORDERS_SCHEMA_VERSION = 1
CANONICAL_TRADES_SCHEMA_VERSION = 1
DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION = 1
LABELED_DECISIONS_SCHEMA_VERSION = 1
SHADOW_PREDICTIONS_SCHEMA_VERSION = 1
CHALLENGER_LOG_SCHEMA_VERSION = 1
ROLLBACK_LOG_SCHEMA_VERSION = 1
RANKER_LOG_SCHEMA_VERSION = 1
LABELED_DECISIONS_SCHEMA_VERSION_V2 = 2  # adição de pnl_atr e horizon_candles
BASE_WIN_RATE = 0.4722  # medido em Fase 0.5 — não alterar sem novo experimento baseado em dados
CHALLENGER_K = 0.2  # peso conservador: ajuste máximo de ~10% no score em Fase 3
CHAMPION_K = 0.5  # peso Fase 4: escala controlada (~25% de ajuste no score)
ROLLBACK_MAX_CONSECUTIVE_LOSSES = 5  # trigger 1: perdas consecutivas acima do esperado
ROLLBACK_WINRATE_DROP_THRESHOLD = 0.15  # trigger 2: queda de 15% no winrate dos últimos 7 dias
ROLLBACK_SHARPE_DROP_THRESHOLD = 0.10  # trigger 3: queda de 10% no Sharpe vs baseline
ROLLBACK_DRAWDOWN_MULTIPLIER = 2.0  # trigger 4: drawdown excede 2× a média histórica
ROLLBACK_EVALUATION_WINDOW_DAYS = 7  # janela de avaliação para winrate + drawdown
SCORE_BLEND_W = 0.3  # w em final_score = (1-w)*opportunity_score + w*ml_score (Ponto 2)
RANKER_MIN_CANDIDATES_FOR_ML = 2  # mínimo de candidatos para ativar ranker ML
BREAKEVEN_PNL_THRESHOLD = 0.0001
MODEL_PROMOTION_MIN_LABELED_DECISIONS = 50
MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS = 3
MODEL_PROMOTION_MAX_SHARPE_DROP_PCT = 0.10
MODEL_PROMOTION_MAX_DRAWDOWN_WORSENING_PCT = 0.10
MODEL_REGISTRY_DB_NAME = "model_registry.db"
MODEL_REGISTRY_SCHEMA_VERSION = 1
EXPERIMENT_REGISTRY_SCHEMA_VERSION = 1

DEFAULT_TIMEZONE = UTC
DEFAULT_LOG_LEVEL = "INFO"
JSON_LOGGER_NAME = "ghost"

FOREX_SYMBOLS = (
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "AUDUSD",
    "USDCAD",
    "USDCHF",
    "NZDUSD",
)
CRYPTO_SYMBOLS = ("BTCUSD", "ETHUSD", "BNBUSD", "XRPUSD", "ADAUSD")
ALL_SYMBOLS = FOREX_SYMBOLS + CRYPTO_SYMBOLS

SNIPER_MODE_ENABLED = True
FAST_TIMEFRAME = "M1"
SLOW_TIMEFRAME = "H1"
MID_TIMEFRAME = "H4"          # novo — tendência principal (H4)
PIVOT_TIMEFRAME = "D1"

TREND_SLOW_CANDLES = 50
TREND_FAST_CANDLES = 30
MID_CANDLES = 50              # H4 — últimos ~8 dias de estrutura
MACRO_CANDLES = 220           # D1 — suficiente para EMA200
TREND_SLOW_SMA_WINDOW = 20
TREND_FAST_SMA_WINDOW = 10
SUPPORT_RESISTANCE_WINDOW = 20
FIBONACCI_LOOKBACK = 20
VOLUME_LOOKBACK = 20
ATR_PERIOD = 14
RSI_PERIOD = 14
MULTI_TEST_LOOKBACK = 20
MULTI_TEST_MIN_TOUCHES = 3

# Indicadores adicionais — camada multi-timeframe
EMA200_PERIOD = 200           # D1 — filtro direcional absoluto (nunca remover)
EMA9_PERIOD = 9               # H1 — trigger de entrada
BB_PERIOD = 20                # H1 — Bollinger Bands
BB_STD_DEV = 2.0              # H1 — desvio padrão Bollinger
RSI_DIVERGENCE_LOOKBACK = 5   # H1 — comparar RSI vs preço N candles atrás
SWING_PIVOT_COUNT = 3         # H4 — quantidade de pivôs estruturais a detectar
ATR_H4_PERIOD = 14            # H4 — referência de volatilidade e stop sizing

# Filtro de spread Forex (em pips)
MAX_SPREAD_PIPS = 2.0

# Filtro de sessão por símbolo — UTC hours
# Pares com baixa liquidez na sessão asiática (00h-06h BRT = 03h-09h UTC)
SESSION_BLOCKED_SYMBOLS: dict[str, tuple[int, int]] = {
    "NZDUSD": (0, 9),   # bloqueia 00h-06h BRT (03h-09h UTC) — spread alto, volume mínimo
    "AUDUSD": (0, 7),   # bloqueia 00h-04h BRT (03h-07h UTC) — pré-Sydney sem liquidez
}

# Distância mínima entre preço de entrada e suporte/resistência (fator do ATR)
# Impede entradas onde o SL seria acionado imediatamente
MIN_ENTRY_SUPPORT_ATR_FACTOR = 0.5

# Sessões Forex em UTC (BRT = UTC-3)
SESSION_FX_START_UTC_H = 8    # 05h BRT = 08h UTC
SESSION_FX_END_UTC_H = 22     # 19h BRT = 22h UTC
SESSION_PRIORITY_START_UTC_H = 13  # abertura NY = prioridade máxima
SESSION_PRIORITY_END_UTC_H = 17

# ---------------------------------------------------------------------------
# Config B3 Futuros — Mini Índice (WIN) e Mini Dólar (WDO)
# ---------------------------------------------------------------------------
#
# SYMBOL NO MT5:
#   WIN@N = contrato contínuo (recomendado — sem precisão de trocar na virada do mês)
#   WINM25 / WINJ25 = vencimento específico (maio 2025, junho 2025)
#
# VALOR POR PONTO:
#   WIN: R$0,20 por ponto por contrato mini
#   WDO: R$10,00 por ponto por contrato mini
#
# CONTA DE R$150-200: apenas WIN, 1 contrato
#   SL=100pts = R$20 de risco (13% da banca) — aceitável
#   TP=150pts = R$30 de ganho — R:R 1:1.5 (precisa de 40% win rate)

# —— WIN (Mini Índice Bovespa) ——
WIN_SYMBOLS = ("WIN@N", "WINM25", "WINJ25", "WING25", "WINK25")
WIN_FAST_TIMEFRAME = "M5"     # M5 = leitura de entrada (não M1 como Forex)
WIN_MID_TIMEFRAME = "H1"      # H1 = tendência de curto prazo
WIN_SLOW_TIMEFRAME = "D1"     # D1 = viés direcional
WIN_FAST_CANDLES = 50         # M5: 50 candles = ~4h de contexto
WIN_MID_CANDLES = 50          # H1: 50 horas
WIN_SLOW_CANDLES = 30         # D1: 30 dias
WIN_MACRO_CANDLES = 220       # D1: EMA200
WIN_EMA_FAST_PERIOD = 9       # M5 — trigger
WIN_EMA_SLOW_PERIOD = 21      # H1 — tendência
WIN_POINT_VALUE = 0.20        # R$ por ponto por contrato mini
WIN_FIXED_SL_POINTS = 100     # SL: 100 pontos = R$20 por contrato
WIN_FIXED_TP_POINTS = 150     # TP: 150 pontos = R$30 por contrato (R:R 1:1.5)
WIN_MIN_CONTRACTS = 1         # mínimo absoluto
WIN_MAX_DAILY_LOSS_POINTS = 300  # stop loss diário: 300pts = R$60 por contrato
WIN_MAX_CONTRACTS_500  = 1    # banca R$500  → máx 1 contrato
WIN_MAX_CONTRACTS_2000 = 2    # banca R$2000 → máx 2 contratos
WIN_MAX_CONTRACTS_5000 = 4    # banca R$5000 → máx 4 contratos
# Horário B3 (BRT = UTC-3):
#   Abertura: 09:00 BRT = 12:00 UTC
#   Sem entrada após: 17:00 BRT = 20:00 UTC (evita leilão e baixa liquidez)
#   Fechar tudo: 17:45 BRT = 20:45 UTC (antes do leilão de fechamento)
WIN_SESSION_START_UTC_H = 12  # 09h BRT
WIN_SESSION_END_UTC_H = 20    # 17h BRT — sem novas entradas após
WIN_CLOSE_ALL_BY_UTC_H = 21   # 17h45-18h BRT — fechar todas as posições
# Não entrar nos primeiros 15min (abertura volátil) nem nos últimos 45min
WIN_NO_ENTRY_FIRST_MINUTES = 15   # aguardar estabilizar a abertura
WIN_SNIPER_REGIME_ONLY = True     # WIN: APENAS em regime Trending (não operar lateral)
WIN_MIN_ATR_POINTS = 80           # ATR mínimo M5 em pontos para operar (evita mercado morto)

# —— WDO (Mini Dólar) ——
# ATENÇÃO: com banca < R$1.500, não operar WDO (risco por contrato muito alto)
WDO_SYMBOLS = ("WDO@N", "WDOM25", "WDOJ25", "WDOK25")
WDO_FAST_TIMEFRAME = "M5"
WDO_MID_TIMEFRAME = "H1"
WDO_SLOW_TIMEFRAME = "D1"
WDO_FAST_CANDLES = 50
WDO_MID_CANDLES = 50
WDO_SLOW_CANDLES = 30
WDO_MACRO_CANDLES = 220
WDO_POINT_VALUE = 10.00       # R$10,00 por ponto por contrato mini
WDO_FIXED_SL_POINTS = 30     # SL: 30pts = R$300 por contrato
WDO_FIXED_TP_POINTS = 50     # TP: 50pts = R$500 por contrato (R:R 1:1.67)
WDO_MIN_BALANCE_FOR_OPERATION = 1500.0  # banca mínima para operar WDO
WDO_SESSION_START_UTC_H = 12  # 09h BRT
WDO_SESSION_END_UTC_H = 21    # 18h BRT
# PTAX: fix de referência do BC — BLOQUEAR entrada 10min antes/depois
# 10h00 BRT = 13h00 UTC, 13h00 BRT = 16h00 UTC
WDO_PTAX_BLACKOUT_UTC = ((12, 55, 13, 10), (15, 55, 16, 10))  # (h_ini, m_ini, h_fim, m_fim)
WDO_ENABLED = False           # DESATIVADO por padrão — ativar quando banca >= R$1.500

# Scalper tático PTAX: entra na JANELA de fixação ao invés de bloquear
# Só ativo quando WDO_ENABLED=True E WDO_PTAX_SCALPER_ENABLED=True
# Targets menores (scalp rápido): SL reduzido 40%, TP reduzido 30%
WDO_PTAX_SCALPER_ENABLED: bool = False    # ativar via config_override.json
WDO_PTAX_SCALPER_LOT_MULT: float = 0.7   # lote menor — scalp tem R:R apertado
WDO_PTAX_SCALPER_SL_MULT: float = 0.6    # SL = 60% do SL normal (~18pts)
WDO_PTAX_SCALPER_TP_MULT: float = 0.7    # TP = 70% do TP normal (~35pts)

# IA de monitoramento de trades abertos
AI_TRADE_MONITOR_ENABLED = True
AI_TRADE_MONITOR_BREAKEVEN_ATR_MULT = 1.0   # mover SL para BE ao atingir 1× ATR de lucro
AI_TRADE_MONITOR_LOCK_PROFIT_ATR_MULT = 2.0 # travar parcial ao atingir 2× ATR de lucro
AI_TRADE_MONITOR_LOCK_PROFIT_SL_FACTOR = 0.5 # SL vai para 50% do caminho percorrido

HIGH_LIQUIDITY_START_HOUR_UTC = 0   # opera 24h nos dias úteis + dom após FOREX_SUNDAY_OPEN_HOUR_UTC
HIGH_LIQUIDITY_END_HOUR_UTC = 23
FOREX_SUNDAY_OPEN_HOUR_UTC = 21    # Forex abre ~21:00 UTC no domingo

CYCLE_INTERVAL_HIGH_LIQUIDITY_SECONDS = 15
CYCLE_INTERVAL_LOW_LIQUIDITY_SECONDS = 45
MARKET_CLOSED_INTERVAL_SECONDS = 300
RECONNECT_BASE_DELAY_SECONDS = 5
RECONNECT_MAX_DELAY_SECONDS = 60
RECONNECT_MAX_ATTEMPTS = 5
TELEGRAM_CONTEXT_THROTTLE_SECONDS = 300
TELEGRAM_MARKET_CLOSED_THROTTLE_SECONDS = 14400  # 4 horas — dispara uma vez por fechamento de mercado
TELEGRAM_MARKET_OPENING_SOON_THROTTLE_SECONDS = 3600  # 1 hora — evita repetir o aviso pre-abertura
FOREX_OPENING_SOON_MINUTES = 10  # avisa este número de minutos antes da abertura Forex
SIGNAL_PRE_DELAY_SECONDS = 180  # alerta 3 min antes da entrada; após esse prazo executa a ordem

INITIAL_LOT = 0.01
MAX_ASSET_LOT = 0.50

# ---------------------------------------------------------------------------
# Sizing progressivo por banca (camadas)
# ---------------------------------------------------------------------------
# PROGRESSIVE_LOT_MODE:
#   True  = robô escolhe o lote automaticamente com base no saldo (LOT_TIERS)
#   False = usa sempre INITIAL_LOT fixo
PROGRESSIVE_LOT_MODE: bool = True

# LOT_TIERS: lista de (saldo_minimo_R$, lote)
# O robô seleciona o maior tier cujo saldo_minimo <= saldo_atual.
# Matemática: cada tier usa ~1.5% de risco com SL=60pts.
# Editável via config_override.json sem reiniciar o bot.
LOT_TIERS: list[tuple[float, float]] = [
    (0.0,     0.01),   # R$0–500      → 0.01 lot  (~R$3 de risco/trade)
    (500.0,   0.03),   # R$500–1000   → 0.03 lot  (~R$9 de risco/trade)
    (1000.0,  0.05),   # R$1000–2000  → 0.05 lot  (~R$15 de risco/trade)
    (2000.0,  0.10),   # R$2000–5000  → 0.10 lot  (~R$30 de risco/trade)
    (5000.0,  0.25),   # R$5000–10000 → 0.25 lot  (~R$75 de risco/trade)
    (10000.0, 0.50),   # R$10000+     → 0.50 lot  (~R$150 de risco/trade)
]
FIXED_SL_POINTS = 100   # pontos fixos de stop loss (0 = usa cálculo dinâmico por ATR)
FIXED_TP_POINTS = 170   # pontos fixos de take profit (0 = usa cálculo dinâmico por ATR) → R:R mínimo 1.7:1
MAX_RISK_PER_TRADE_PCT = 1.5
MAX_DAILY_LOSS_PCT = 4.5
MAX_CONCURRENT_POSITIONS = 10
MAX_POSITIONS_PER_SYMBOL = 1
RANKING_BUDGET_MAX_TOTAL_EXECUTIONS = 5
RANKING_BUDGET_MAX_EXECUTIONS_PER_SYMBOL = 1
RANKING_BUDGET_MAX_FOREX_EXECUTIONS = 5
RANKING_BUDGET_MAX_CRYPTO_EXECUTIONS = 2
RANKING_BUDGET_MAX_UNKNOWN_EXECUTIONS = 0

SYMBOL_COOLDOWN_SECONDS = 300
SETUP_COOLDOWN_SECONDS = 600
SHORT_TERM_MEMORY_MAX_ENTRIES_PER_SETUP = 10
SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK = 3
SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS = 1800
STATE_INCONSISTENCY_PAUSE_THRESHOLD = 3

# Fase 6 — Autonomia de Produção Controlada
SESSION_BUDGET_MAX_EXECUTIONS_TOTAL = 10
SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL = 3
SESSION_BUDGET_MAX_EXECUTIONS_FOREX = 7
SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO = 3
SESSION_BUDGET_MAX_EXECUTIONS_UNKNOWN = 0
CORRELATION_EXPOSURE_MAX_SAME_GROUP = 3
PERFORMANCE_WATCHER_WINDOW = 10
PERFORMANCE_WATCHER_MIN_WIN_RATE_PCT = 30.0
PERFORMANCE_WATCHER_MIN_TRADES_FOR_EVAL = 3
AUTO_PAUSE_DAILY_LOSS_THRESHOLD_PCT = 4.5
AUTO_PAUSE_CONSECUTIVE_FAILURES = 5
AUTO_PAUSE_COOLDOWN_MINUTES = 30.0
FALLBACK_MT5_MAX_CONSECUTIVE_ERRORS = 3
FALLBACK_TELEGRAM_MAX_CONSECUTIVE_ERRORS = 5
FALLBACK_AI_MAX_CONSECUTIVE_ERRORS = 3
FALLBACK_FEED_STALE_SECONDS = 120.0

STRUCTURAL_CONTEXT_ATR_PROXIMITY_FACTOR = 0.5
STRUCTURAL_REJECTION_WICK_RATIO = 2.0
STRUCTURAL_CONFLUENCE_WEIGHT_TRENDING = 0.25
STRUCTURAL_CONFLUENCE_WEIGHT_RANGING = 0.30
STRUCTURAL_CONFLUENCE_WEIGHT_VOLATILE = 0.15

# Proximidade a níveis de Fibonacci e Pivot — componente de confluência obrigatório
FIBONACCI_CONFLUENCE_WEIGHT_TRENDING = 0.25
FIBONACCI_CONFLUENCE_WEIGHT_RANGING = 0.30
FIBONACCI_CONFLUENCE_WEIGHT_VOLATILE = 0.15
FIBONACCI_PROXIMITY_ATR_FACTOR = 1.5   # tolerância = 1.5x ATR para considerar próximo a fib
PIVOT_PROXIMITY_ATR_FACTOR = 2.0       # tolerância = 2x ATR para pivô diário
# Score mínimo de fib/pivô para permitir entrada quando não há confirmação estrutural
FIBONACCI_MIN_SCORE_FOR_ENTRY = 0.15

RANKING_OPPORTUNITY_WEIGHT = 0.30
RANKING_LIQUIDITY_WEIGHT = 0.20
RANKING_RISK_WEIGHT = 0.20
RANKING_REGIME_WEIGHT = 0.15
RANKING_STRUCTURAL_WEIGHT = 0.15

# Fase 3 - Perfis por Classe de Ativo: FOREX_DIRECIONAL
FOREX_DIRECIONAL_LOT_MULTIPLIER = 1.0
FOREX_DIRECIONAL_SL_MULTIPLIER = 1.0
FOREX_DIRECIONAL_TP_MULTIPLIER = 1.25
FOREX_DIRECIONAL_MIN_CONFIDENCE = 62.0
FOREX_DIRECIONAL_MAX_REENTRY_COUNT = 1
FOREX_DIRECIONAL_REENTRY_LOT_MULT = 0.80
FOREX_DIRECIONAL_TRAILING_ATR_FACTOR = 1.0
FOREX_DIRECIONAL_NEUTRAL_RSI_LOW = 45.0
FOREX_DIRECIONAL_NEUTRAL_RSI_HIGH = 55.0

# Fase 3 - Perfis por Classe de Ativo: FOREX_LATERAL
FOREX_LATERAL_LOT_MULTIPLIER = 0.75
FOREX_LATERAL_SL_MULTIPLIER = 0.90
FOREX_LATERAL_TP_MULTIPLIER = 1.10
FOREX_LATERAL_MIN_CONFIDENCE = 58.0
FOREX_LATERAL_MAX_REENTRY_COUNT = 0
FOREX_LATERAL_REENTRY_LOT_MULT = 0.0
FOREX_LATERAL_TRAILING_ATR_FACTOR = 0.75

# Fase 3 - Perfis por Classe de Ativo: CRYPTO_MOMENTUM
CRYPTO_MOMENTUM_LOT_MULTIPLIER = 0.50
CRYPTO_MOMENTUM_SL_MULTIPLIER = 1.25
CRYPTO_MOMENTUM_TP_MULTIPLIER = 1.80
CRYPTO_MOMENTUM_MIN_CONFIDENCE = 65.0
CRYPTO_MOMENTUM_MAX_REENTRY_COUNT = 1
CRYPTO_MOMENTUM_REENTRY_LOT_MULT = 0.50
CRYPTO_MOMENTUM_TRAILING_ATR_FACTOR = 1.50

# Fase 3 - Perfis por Classe de Ativo: METAIS
METAIS_LOT_MULTIPLIER = 0.50
METAIS_SL_MULTIPLIER = 1.15
METAIS_TP_MULTIPLIER = 1.35
METAIS_MIN_CONFIDENCE = 60.0
METAIS_MAX_REENTRY_COUNT = 0
METAIS_REENTRY_LOT_MULT = 0.0
METAIS_TRAILING_ATR_FACTOR = 1.25
METAIS_NEUTRAL_RSI_LOW = 40.0
METAIS_NEUTRAL_RSI_HIGH = 60.0
# Fase 3 - Perfis por Classe de Ativo: FOREX_SCALPER_M1
# Scalper rápido em M1 — entradas frequentes, TP $10-15, SL $30
# Com 0.10 lot forex: $1/ponto → TP 10-15pts, SL 30pts
FOREX_SCALPER_M1_LOT_MULTIPLIER = 1.0
FOREX_SCALPER_M1_SL_MULTIPLIER = 1.0
FOREX_SCALPER_M1_TP_MULTIPLIER = 1.0
FOREX_SCALPER_M1_MIN_CONFIDENCE = 45.0     # Threshold baixo: mais entradas
FOREX_SCALPER_M1_MAX_REENTRY_COUNT = 2     # Permite 2 reentradas no mesmo setup
FOREX_SCALPER_M1_REENTRY_LOT_MULT = 0.70
FOREX_SCALPER_M1_TRAILING_ATR_FACTOR = 0.5  # Trailing curto para scalper
FOREX_SCALPER_M1_NEUTRAL_RSI_LOW = 42.0    # Faixa neutra estreita — mais gatilhos
FOREX_SCALPER_M1_NEUTRAL_RSI_HIGH = 58.0
# SL/TP fixos do scalper (pontos) — aplicados via execution_profile
FOREX_SCALPER_M1_FIXED_SL_POINTS = 30   # SL 30 pontos ≈ $30 c/ 0.10 lot
FOREX_SCALPER_M1_FIXED_TP_POINTS = 12   # TP 12 pontos ≈ $12 c/ 0.10 lot (meio do range $10-15)
# Lote fixo do scalper (ignora progressive tiers)
FOREX_SCALPER_M1_FIXED_LOT = 0.10
# Confluência mais leve para scalper
FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD = 0.42  # vs 0.62-0.72 das outras
# Gate estrutural relaxado
FOREX_SCALPER_M1_FIB_MIN_SCORE = 0.15  # vs 0.35 padrão

MAX_SOROS_STEPS = 3
SOROS_ENABLED = False
SOROS_MIN_MULTIPLIER = 1.2
SOROS_MAX_MULTIPLIER = 1.3
REENTRY_MAX_COUNT = 1
REENTRY_MULTIPLIER = 1.3
MAGIC_NUMBER = 777777

DEFAULT_SL_MIN_DISTANCE = 0.0002
DEFAULT_TP_MIN_DISTANCE = 0.0002
LOW_VOLATILITY_ATR = 0.0007
HIGH_VOLATILITY_ATR = 0.0010
LOW_VOLATILITY_SL_MULTIPLIER = 0.6
LOW_VOLATILITY_TP_MULTIPLIER = 1.2
MID_VOLATILITY_SL_MULTIPLIER = 0.8
MID_VOLATILITY_TP_MULTIPLIER = 1.6
HIGH_VOLATILITY_SL_MULTIPLIER = 1.0
HIGH_VOLATILITY_TP_MULTIPLIER = 2.0
SUPPORT_BREAK_LOT_MULTIPLIER = 0.75
SUPPORT_BREAK_TP_MULTIPLIER = 0.7
SUPPORT_BREAK_SL_MULTIPLIER = 0.8

VOLUME_SPIKE_RATIO = 1.5
WHALE_VOLUME_RATIO = 2.0
WHALE_PRICE_RATIO = 2.0
SUPPORT_RESISTANCE_PROXIMITY_PCT = 0.1
SUPPORT_BREAK_CONFIRMATION_THRESHOLD = 60
SUPPORT_BREAK_DISTANCE_FACTOR = 0.002
# ---------------------------------------------------------------------------
# Modo Sniper — Entradas de alta qualidade
# ---------------------------------------------------------------------------
# SNIPER_MODE_ENABLED: filtra entradas de baixa qualidade com gate de ATR e RSI extremo.
# SNIPER_MIN_ATR_PCT: ATR mínimo do ativo para permitir entrada
#   (abaixo disso o mercado está quieto demais e o SL bate antes do TP).
# SNIPER_RANGING_RSI_EXTREME: RSI precisa estar nessa distância do extremo (30/70)
#   para liberar entrada em mercado lateral.
SNIPER_MIN_ATR_PCT: float = 0.0005         # mínimo 0.05% de ATR — evita mercado morto
SNIPER_RANGING_RSI_EXTREME: float = 35.0   # RSI < 35 compra | RSI > 65 vende em RANGING
SNIPER_MIN_STRUCTURAL_SCORE: float = 0.40  # score estrutural mínimo antes de liberar
CONFLUENCE_THRESHOLD_TRENDING = 0.48   # reduzido de 0.62 — destravar entradas em tendência
CONFLUENCE_THRESHOLD_RANGING = 0.42    # reduzido de 0.68 — ranging tem componentes naturalmente baixos
CONFLUENCE_THRESHOLD_VOLATILE = 0.55   # reduzido de 0.72 — exige confirmação mas não bloqueia tudo
REGIME_TREND_EMA_ATR_DISTANCE = 0.35
REGIME_TREND_EMA_SLOPE_PCT = 0.015
REGIME_TREND_MOMENTUM_PCT = 0.03
REGIME_VOLATILE_ATR_PCT = 0.0025
REGIME_VOLATILE_MOMENTUM_PCT = 0.08
REGIME_VOLATILE_VOLUME_RATIO = 1.8
DAILY_TARGET_PCT = 2.0
TRAILING_MIN_HOLD_SECONDS = 120
TRAILING_MIN_PROFIT_DISTANCE = 0.0001
MARKET_INSTABILITY_SPREAD_THRESHOLD = 0.0005
TECHNICAL_LEVEL_EXIT_ATR_FACTOR = 0.8

MEMORY_BLOCK_THRESHOLD = 2
MEMORY_LOOKBACK_DAYS = 30
MEMORY_MAX_SIMILAR_PATTERNS = 10
MEMORY_DECAY_INTERVAL_HOURS = 24  # reduz loss_count em 1 a cada 24h sem nova perda no padrão
MEMORY_DECAY_MIN_AGE_HOURS = 48  # só aplica decay após 48h desde última atualização
MEMORY_BLOCK_MIN_LOSSES = 3        # losses no padrão para ativar bloqueio de memória adaptativa
ADAPTIVE_REPORT_RECOMMENDATIONS = 5

PSYCHOLOGY_INITIAL_SCORE = 75
PSYCHOLOGY_MIN_SCORE_TO_TRADE = 40
PSYCHOLOGY_OVERCONFIDENCE_WINS = 3
PSYCHOLOGY_FEAR_LOSSES = 5               # bloqueia após N losses consecutivos (era 3)
PSYCHOLOGY_DECAY_INTERVAL_SECONDS = 7200  # decay emocional a cada 2h
PSYCHOLOGY_DECAY_FACTOR = 0.90  # multiplica contadores emocionais por 0.90 a cada intervalo
PSYCHOLOGY_SYMBOL_LOSS_DECAY_HOURS = 12  # reduz losses_by_symbol em 1 a cada 12h sem perda no símbolo
PSYCHOLOGY_CONSECUTIVE_LOSS_DECAY_HOURS = 3  # reduz consecutive_losses em 1 a cada 3h (era 8h)

BACKTEST_DEFAULT_DAYS = 90
BACKTEST_DEFAULT_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY")
BACKTEST_DEFAULT_INITIAL_BALANCE = 1000.0
BACKTEST_TP_MULTIPLIERS = (1.0, 1.5, 2.0, 2.5, 3.0)
BACKTEST_SL_MULTIPLIERS = (0.5, 1.0, 1.5)
BACKTEST_DEFAULT_SPREAD_BPS = 0.8
BACKTEST_DEFAULT_SLIPPAGE_BPS = 0.4
BACKTEST_DEFAULT_COMMISSION_PER_LOT = 7.0
BACKTEST_DEFAULT_STOP_ATR_MULTIPLIER = 1.0
BACKTEST_DEFAULT_TP_ATR_MULTIPLIER = 2.0
BACKTEST_VOLATILITY_SLIPPAGE_REFERENCE_BPS = 8.0
BACKTEST_VOLATILITY_SLIPPAGE_MULTIPLIER_CAP = 3.0
BACKTEST_SYMBOL_SPREAD_BPS = {
    "EURUSD": 0.15,
    "GBPUSD": 0.25,
    "USDJPY": 0.18,
    "AUDUSD": 0.22,
    "USDCAD": 0.20,
    "USDCHF": 0.18,
    "NZDUSD": 0.28,
    "BTCUSD": 4.5,
    "ETHUSD": 5.5,
    "BNBUSD": 6.0,
    "XRPUSD": 8.0,
    "ADAUSD": 8.5,
}
BACKTEST_SYMBOL_COMMISSION_PER_LOT = {
    "EURUSD": 7.0,
    "GBPUSD": 7.0,
    "USDJPY": 7.0,
    "AUDUSD": 7.0,
    "USDCAD": 7.0,
    "USDCHF": 7.0,
    "NZDUSD": 7.0,
    "BTCUSD": 10.0,
    "ETHUSD": 10.0,
    "BNBUSD": 12.0,
    "XRPUSD": 12.0,
    "ADAUSD": 12.0,
}
LIVE_PREFLIGHT_DEFAULT_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY")
LIVE_DEMO_VALIDATION_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY")

AI_REQUEST_TIMEOUT_SECONDS = 30
OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_DEFAULT_MODEL = "gpt-4.1-mini"
KIMI_CHAT_COMPLETIONS_URL = "https://api.moonshot.cn/v1/chat/completions"
KIMI_DEFAULT_MODEL = "kimi-k2-5"

# Visual Shadow — análise visual de gráficos via GPT-4 Vision
VISUAL_SHADOW_MODEL = "gpt-4o"
"""Modelo OpenAI com suporte a visão usado pela análise visual de gráficos."""

# Visual Shadow Gate — árbitro textual pré-execução (sem imagem)
# Quando habilitado, pergunta ao LLM externo se deve executar o trade antes de enviar a ordem.
# VISUAL_SHADOW_GATE_BLOCK_ON_REJECT=False apenas loga; =True bloqueia a execução.
VISUAL_SHADOW_GATE_ENABLED: bool = False
VISUAL_SHADOW_GATE_BLOCK_ON_REJECT: bool = False  # False = loga; True = veta a ordem
VISUAL_SHADOW_GATE_PROVIDER: str = "auto"         # "auto" | "openai" | "kimi"

# Study Ingest — ingestão local de materiais de estudo
STUDY_CHUNKS_DIR = "data/study_chunks"
"""Diretório local onde os chunks de materiais de estudo são armazenados."""

STUDY_CHUNK_MAX_CHARS = 1600
"""Tamanho máximo de cada chunk em caracteres (~400 tokens a 4 chars/token)."""

STUDY_SUMMARY_MAX_TOKENS = 500
"""Limite de tokens para o resumo gerado pelo modelo de linguagem."""

STATE_FILE_NAME = "state.json"
STATUS_FILE_NAME = "status.json"
METRICS_DB_NAME = "metrics.sqlite3"
MEMORY_DB_NAME = "memory.sqlite3"
PSYCHOLOGY_STATE_FILE_NAME = "psychology_state.json"
ADAPTIVE_STATE_FILE_NAME = "adaptive_state.json"
CONFLUENCE_CALIBRATION_REPORT_FILE_NAME = "confluence_calibration_report.json"


@dataclass(frozen=True)
class SymbolSettings:
    """Representa a configuração estática de um símbolo negociado."""

    symbol: str
    asset_type: AssetType
    use_soros: bool
    max_lot: float
    timeframe_fast: str = FAST_TIMEFRAME
    timeframe_slow: str = SLOW_TIMEFRAME


class StructuredJsonFormatter(logging.Formatter):
    """Serializa logs em JSON com os campos obrigatórios do projeto."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=DEFAULT_TIMEZONE).isoformat()
        context = getattr(record, "context", {}) or {}
        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "module": record.module,
            "function": record.funcName,
            "logger": record.name,
            "message": record.getMessage(),
            "context": context,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


SYMBOL_SETTINGS = {
    **{
        symbol: SymbolSettings(
            symbol=symbol,
            asset_type=AssetType.FOREX,
            use_soros=symbol != "GBPUSD",
            max_lot=1.0 if symbol != "USDJPY" else 2.0,
        )
        for symbol in FOREX_SYMBOLS
    },
    **{
        symbol: SymbolSettings(
            symbol=symbol,
            asset_type=AssetType.CRYPTO,
            use_soros=False,
            max_lot=0.1 if symbol == "BTCUSD" else 0.2,
        )
        for symbol in CRYPTO_SYMBOLS
    },
}


def get_symbol_settings(symbol: str) -> SymbolSettings:
    """Retorna a configuração estática de um símbolo.

    Parâmetros:
        symbol: Símbolo de mercado consultado.

    Retorno:
        A configuração estática do símbolo ou uma configuração padrão segura.
    """

    return SYMBOL_SETTINGS.get(
        symbol,
        SymbolSettings(
            symbol=symbol,
            asset_type=AssetType.UNKNOWN,
            use_soros=False,
            max_lot=0.1,
        ),
    )


def build_logging_config(log_level: str = DEFAULT_LOG_LEVEL) -> dict[str, Any]:
    """Monta a configuração dictConfig para logs estruturados.

    Parâmetros:
        log_level: Nível mínimo desejado para o logger raiz do projeto.

    Retorno:
        Um dicionário compatível com logging.config.dictConfig.
    """

    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "structured_json": {
                "()": "ghost.config.settings.StructuredJsonFormatter",
            }
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "structured_json",
                "level": log_level,
            }
        },
        "loggers": {
            JSON_LOGGER_NAME: {
                "handlers": ["console"],
                "level": log_level,
                "propagate": False,
            }
        },
        "root": {
            "handlers": ["console"],
            "level": log_level,
        },
    }


def configure_logging(log_level: str = DEFAULT_LOG_LEVEL) -> None:
    """Aplica a configuração padrão de logging do projeto.

    Parâmetros:
        log_level: Nível mínimo desejado para o logger.

    Retorno:
        Nenhum. A configuração é aplicada globalmente no processo.
    """

    logging.config.dictConfig(build_logging_config(log_level=log_level))


# ---------------------------------------------------------------------------
# Parâmetros editáveis via dashboard (config_override.json)
# ---------------------------------------------------------------------------

#: Campos que podem ser sobrescritos pelo dashboard sem reiniciar o código-fonte.
EDITABLE_PARAMS: dict[str, Any] = {
    # Execução
    "INITIAL_LOT": INITIAL_LOT,
    "FIXED_SL_POINTS": FIXED_SL_POINTS,
    "FIXED_TP_POINTS": FIXED_TP_POINTS,
    "MAX_RISK_PER_TRADE_PCT": MAX_RISK_PER_TRADE_PCT,
    "MAX_DAILY_LOSS_PCT": MAX_DAILY_LOSS_PCT,
    "MAX_CONCURRENT_POSITIONS": MAX_CONCURRENT_POSITIONS,
    # Sizing progressivo por banca
    "PROGRESSIVE_LOT_MODE": PROGRESSIVE_LOT_MODE,
    "LOT_TIERS": LOT_TIERS,
    # Confiança mínima por perfil
    "FOREX_DIRECIONAL_MIN_CONFIDENCE": FOREX_DIRECIONAL_MIN_CONFIDENCE,
    "FOREX_LATERAL_MIN_CONFIDENCE": FOREX_LATERAL_MIN_CONFIDENCE,
    "CRYPTO_MOMENTUM_MIN_CONFIDENCE": CRYPTO_MOMENTUM_MIN_CONFIDENCE,
    # Orçamento de execuções por sessão
    "SESSION_BUDGET_MAX_EXECUTIONS_TOTAL": SESSION_BUDGET_MAX_EXECUTIONS_TOTAL,
    "SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL": SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL,
    "SESSION_BUDGET_MAX_EXECUTIONS_FOREX": SESSION_BUDGET_MAX_EXECUTIONS_FOREX,
    "SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO": SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO,
    # Psicologia — tolerância emocional
    "PSYCHOLOGY_FEAR_LOSSES": PSYCHOLOGY_FEAR_LOSSES,
    "PSYCHOLOGY_CONSECUTIVE_LOSS_DECAY_HOURS": PSYCHOLOGY_CONSECUTIVE_LOSS_DECAY_HOURS,
    # WDO PTAX Scalper
    "WDO_PTAX_SCALPER_ENABLED": WDO_PTAX_SCALPER_ENABLED,
    # Visual Shadow Gate
    "VISUAL_SHADOW_GATE_ENABLED": VISUAL_SHADOW_GATE_ENABLED,
    "VISUAL_SHADOW_GATE_BLOCK_ON_REJECT": VISUAL_SHADOW_GATE_BLOCK_ON_REJECT,
    "VISUAL_SHADOW_GATE_PROVIDER": VISUAL_SHADOW_GATE_PROVIDER,
    # Scalper M1
    "FOREX_SCALPER_M1_MIN_CONFIDENCE": FOREX_SCALPER_M1_MIN_CONFIDENCE,
    "FOREX_SCALPER_M1_FIXED_SL_POINTS": FOREX_SCALPER_M1_FIXED_SL_POINTS,
    "FOREX_SCALPER_M1_FIXED_TP_POINTS": FOREX_SCALPER_M1_FIXED_TP_POINTS,
    "FOREX_SCALPER_M1_FIXED_LOT": FOREX_SCALPER_M1_FIXED_LOT,
    "FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD": FOREX_SCALPER_M1_CONFLUENCE_THRESHOLD,
    "FOREX_SCALPER_M1_FIB_MIN_SCORE": FOREX_SCALPER_M1_FIB_MIN_SCORE,
    # Símbolos ativos
    "ACTIVE_SYMBOLS": list(LIVE_PREFLIGHT_DEFAULT_SYMBOLS),
}


def apply_overrides(overrides: dict[str, Any]) -> None:
    """Aplica valores de config_override.json sobre as constantes do módulo.

    Só altera chaves que estão em EDITABLE_PARAMS para evitar sobrescrita
    acidental de constantes críticas de infraestrutura.

    Parâmetros:
        overrides: Dicionário com os valores a sobrescrever.
    """
    import sys
    module = sys.modules[__name__]
    allowed = set(EDITABLE_PARAMS.keys())
    for key, value in overrides.items():
        if key in allowed:
            setattr(module, key, value)
            EDITABLE_PARAMS[key] = value


def load_config_override(override_file: "pathlib.Path | str | None") -> None:
    """Lê config_override.json (se existir) e aplica os overrides no módulo.

    Parâmetros:
        override_file: Caminho para o arquivo JSON de overrides.
    """
    from pathlib import Path as _Path
    if override_file is None:
        return
    path = _Path(override_file)
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        apply_overrides(data)
    except Exception:
        import logging as _logging
        _logging.getLogger("ghost").warning("falha ao carregar config_override", extra={"context": {"path": str(path)}}, exc_info=True)
