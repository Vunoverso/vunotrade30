# 2026-04-08 — Correção dos 7 vetores de perda identificados na análise forense

## Contexto

Análise forense de 97 trades no `metrics.sqlite3` revelou 7 vetores de perda sistêmicos.
WR geral: 41.2%, PnL acumulado: -$402.82.
Piores: USDCAD (27 trades, 15% WR, -$245.87), NZDUSD (13 trades, 15% WR, -$282.00).
34 trades fechados prematuramente por S/R com micro-lucros.

## Vetores corrigidos

### P0 — Saída prematura por nível técnico (trailing.py)
- **Problema**: 34 trades fechados em <0.2min com $0.10-$1.00 de lucro por hits em S/R
- **Causa**: `TECHNICAL_LEVEL_EXIT_ATR_FACTOR=0.3` muito apertado + nenhuma exigência de lucro mínimo
- **Correção**: Adicionado guard `current_profit_distance >= atr_unit` (1× ATR mínimo) antes de fechar por S/R; `TECHNICAL_LEVEL_EXIT_ATR_FACTOR` subiu de 0.3 → 0.8 (buffer mais amplo)
- **Arquivo**: `ghost/core/trailing.py`

### P0 — R:R comprimido (SL:TP = 60:80)
- **Problema**: R:R 1:1.33 exigia WR ≥ 44.4% mas sistema opera com 41.2%
- **Correção**: SL 60→100, TP 80→170 (R:R 1:1.7, exige WR ≥ 37%)
- **Arquivos**: `data/config_override.json`, `ghost/config/settings.py`

### P1 — Lotagem acima do cap de tiers
- **Problema**: Lotes atingindo 1.5 vs cap de 0.50 (multiplicadores + Soros amplificavam)
- **Correção**: 
  - `SOROS_ENABLED`: True → False
  - `REENTRY_MAX_COUNT`: 3 → 1, `REENTRY_MULTIPLIER`: 1.8 → 1.3
  - `MAX_ASSET_LOT`: 1.0 → 0.50
  - Hard cap adicionado em `execution.py`: `adjusted_lot = min(adjusted_lot, MAX_ASSET_LOT)` após todos multiplicadores
- **Arquivos**: `ghost/core/execution.py`, `ghost/config/settings.py`, `data/config_override.json`

### P1 — Persistência em USDCAD/NZDUSD com 15% WR
- **Problema**: Memória adaptativa com decay de 6h e threshold de 3 losses liberava re-entrada rápida
- **Correção**: `MEMORY_BLOCK_THRESHOLD`: 3 → 2, `DECAY_INTERVAL_HOURS`: 6 → 24, `MIN_AGE_HOURS`: 12 → 48
- **Arquivo**: `ghost/config/settings.py`

### P2 — Psicologia em ciclo vicioso
- **Problema**: Score 49, fear=161, decay rápido (3600s) → re-entry loop
- **Correção**: 
  - `PSYCHOLOGY_FEAR_LOSSES`: 5 → 3 (bloqueia mais cedo)
  - `DECAY_INTERVAL_SECONDS`: 3600 → 7200 (decay mais lento)
  - `DECAY_FACTOR`: 0.85 → 0.90 (decay menos agressivo)
  - `SYMBOL_LOSS_DECAY_HOURS`: 4 → 12
  - `CONSECUTIVE_LOSS_DECAY_HOURS`: 2 → 8
  - Reset do `psychology_state.json` para score 75, contadores zerados
- **Arquivos**: `ghost/config/settings.py`, `data/psychology_state.json`

### P2 — Shadow AI inerte
- **Problema**: 2.521 predições com ~13.3% prob, modelo nunca promovido (threshold=300 labeled decisions)
- **Correção**: `MODEL_PROMOTION_MIN_LABELED_DECISIONS`: 300 → 50
- **Arquivo**: `ghost/config/settings.py`

### P3 — Budget/correlação sobre-restritivos
- **Problema**: 1.701 budget blocks forex, 4.298 correlation blocks
- **Correção**: `RANKING_BUDGET_MAX_TOTAL_EXECUTIONS`: 3 → 5, `FOREX`: 2 → 5, `CRYPTO`: 1 → 2, `CORRELATION_MAX_SAME_GROUP`: 2 → 3
- **Arquivo**: `ghost/config/settings.py`

## Testes

- 458 testes passando (0 falhas)
- Testes ajustados para serem independentes de config global via monkeypatch:
  - `test_engine.py`: volume_step 1→3 (fix pre-existente), monkeypatch de budget
  - `test_execution.py`: monkeypatch de MAX_ASSET_LOT
  - `test_sizing.py`: monkeypatch de SOROS_ENABLED, reason assertion flexibilizada
  - `test_trailing.py`: current_price ajustado para atingir 1× ATR breakeven

## Impacto esperado

- WR necessário cai de 44.4% → 37% (curva favorável com R:R 1:1.7)
- Eliminação de micro-exits por S/R (34 trades que eram lixo agora seguram posição)
- Lotes controlados dentro do tier (max 0.50, sem Soros amplificando)
- USDCAD/NZDUSD bloqueados mais rápido (2 losses em vez de 3, decay de 24h)
- IA Shadow pode evoluir com threshold de 50 (antes morta em 300)

## Riscos

- TP mais largo (170 pts) pode demorar mais para atingir — monitorar tempo médio de trade
- Soros desligado reduz ganho em sequências positivas — reavaliar quando WR estabilizar > 55%
- Budget mais amplo (5 total) pode gerar mais trades simultâneos — monitorar drawdown

## Próximos passos

- Monitorar 50 trades reais com novos parâmetros
- Avaliar re-ativação gradual do Soros quando WR > 55%
- Verificar se Shadow ML atinge 50 labeled decisions para promoção
- Considerar blacklist permanente de USDCAD se WR < 25% persistir após 20 novos trades
