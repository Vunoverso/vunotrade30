# Fase 6 — Autonomia controlada de produção

**Data:** 2025-07-14  
**Status:** Implementado e testado ✅

---

## Objetivo

Implementar modo autônomo de produção controlada no `TradingEngine`, com:

- Políticas automáticas de pause e resume por contexto (perda diária, falhas consecutivas, deterioração de performance)
- Orçamento de sessão por ativo e por classe de ativo (com reset diário automático)
- Limite de exposição por correlação entre grupos de ativos
- Observação de deterioração de performance por ativo (janela deslizante de PnL)
- Fallback operacional rastreado para: MT5, Telegram, IA externa e feed de dados

---

## Arquivos impactados

| Arquivo | Mudança |
|---|---|
| `ghost/core/models.py` | +4 valores em `RiskFilterType`; +2 enums; +3 dataclasses frozen |
| `ghost/config/settings.py` | +16 constantes de configuração |
| `ghost/core/production_controls.py` | **Criado** — 5 componentes plugáveis (~520 linhas) |
| `ghost/core/engine.py` | Integração em `run_cycle`, `_execute_candidate`, `_handle_close_result` |
| `ghost/tests/test_fase6_production_autonomy.py` | **Criado** — 58 testes unitários |

---

## Componentes implementados

### `SessionBudgetManager`
Rastreia execuções por sessão diária. Limites configuráveis por total, por símbolo e por classe de ativo (forex/crypto/unknown). Reset automático ao detectar nova data de calendário.

**Configurações:** `SESSION_BUDGET_MAX_EXECUTIONS_TOTAL=10`, `MAX_PER_SYMBOL=3`, `FOREX=7`, `CRYPTO=3`, `UNKNOWN=0`

### `CorrelationExposureGuard`
Frozen dataclass. Verifica se adicionar um símbolo excederia o limite de posições simultâneas em um grupo correlacionado. Grupos pré-definidos: majors EUR (EURUSD/GBPUSD/AUDUSD/NZDUSD), USD-base (USDJPY/USDCAD/USDCHF), crypto (BTC/ETH/BNB/XRP/ADA).

**Configuração:** `CORRELATION_EXPOSURE_MAX_SAME_GROUP=2`

### `PerformanceDeteriorationWatcher`
Janela deslizante de PnL por símbolo via `deque(maxlen=window_size)`. Detecta deterioração quando win rate abaixo do mínimo com volume mínimo de trades avaliados.

**Configurações:** `PERFORMANCE_WATCHER_WINDOW=10`, `MIN_WIN_RATE_PCT=30.0`, `MIN_TRADES_FOR_EVAL=3`

### `AutoPauseResumePolicy`
Política de pause automático idempotente com auto-resume por tempo. Suporta 4 gatilhos: perda diária, falhas consecutivas, deterioração de performance e manual. Histórico auditável via `OperationalPauseRecord`.

**Configurações:** `AUTO_PAUSE_COOLDOWN_MINUTES=30.0`, `AUTO_PAUSE_DAILY_LOSS_THRESHOLD_PCT=4.5`, `AUTO_PAUSE_CONSECUTIVE_FAILURES=5`

### `FallbackTracker`
Rastreia erros consecutivos de cada componente externo. MT5 e IA com limite 3; Telegram com limite 5. Feed: detecta staleness por timeout configurável. Reset por `record_*_ok()`.

**Configurações:** `FALLBACK_MT5_MAX_CONSECUTIVE_ERRORS=3`, `FALLBACK_TELEGRAM=5`, `FALLBACK_AI=3`, `FALLBACK_FEED_STALE_SECONDS=120.0`

---

## Integração no engine.py

### `run_cycle`
1. `pause_policy.check_and_maybe_auto_resume(now)` — avalia auto-resume por tempo
2. Se pausado: emite `RuntimeEvent("operational_paused")`, retorna ciclo com `OPERATIONAL_PAUSED` como filtro
3. Falha de conexão MT5: `fallback_tracker.record_mt5_error()` + incrementa `_consecutive_failures` + avalia `pause_policy.evaluate_consecutive_failures()`
4. Conexão OK: `fallback_tracker.record_mt5_ok()` + zera `_consecutive_failures`
5. Falha de `account_snapshot`: registra erro MT5
6. Após obter saldo: `pause_policy.evaluate_daily_loss(daily_loss_pct, now)`

### `_execute_candidate`
Após cooldown de setup e antes de `ELEGIVEL`:
1. `session_budget.check()` → bloqueia com `SESSION_BUDGET` se esgotado
2. `correlation_guard.check()` → bloqueia com `CORRELATION_OVEREXPOSURE`  
3. `performance_watcher.is_deteriorating()` → bloqueia com `PERFORMANCE_DETERIORATION`

Após execução confirmada (`OrderStatus.EXECUTED`):
- `session_budget.record_execution()`

### `_handle_close_result`
Após `record_trade_metric()`:
- `performance_watcher.record_outcome(symbol, pnl)` — alimenta a janela de performance

---

## Novos tipos em models.py

```python
# RiskFilterType — novos valores
SESSION_BUDGET = "session_budget"
CORRELATION_OVEREXPOSURE = "correlation_overexposure"
PERFORMANCE_DETERIORATION = "performance_deterioration"
OPERATIONAL_PAUSED = "operational_paused"

# Novos enums
class PauseReason(str, Enum): DAILY_LOSS_EXCEEDED, CONSECUTIVE_FAILURES, PERFORMANCE_DETERIORATION, CORRELATION_OVEREXPOSURE, MANUAL
class FallbackComponent(str, Enum): MT5, TELEGRAM, AI, FEED

# Novos frozen dataclasses
OperationalPauseRecord: pause_id, reason, detail, paused_at, auto_resume_after?, resumed_at?, symbol?
FallbackEvent: component, consecutive_count, detail, occurred_at, is_degraded
SessionBudgetSnapshot: total_executed, by_symbol, by_asset_type, session_date, generated_at
```

---

## Decisões de design

1. **`CorrelationExposureGuard` é frozen**: pura avaliação de estado externo (open_positions), sem estado interno. Correto por design.

2. **`SessionBudgetManager` auto-reset por data**: evita necessidade de scheduler externo. Reset detectado no próximo `check()` ou `record_execution()`.

3. **`pause()` é idempotente**: se já pausado, retorna o registro existente sem sobrescrever razão original. Essencial para chamadas em loop.

4. **Feed staleness retorna False para não-rastreados**: não há base para julgar símbolos nunca reportados. Evita falsos positivos no início de sessão.

5. **`_consecutive_failures` no engine, não no tracker**: o estado de contagem pertence ao fluxo de ciclo do engine; o tracker apenas registra eventos para snapshot/auditoria.

6. **Integração como campos do dataclass `TradingEngine`**: cada componente entra como `field(default_factory=...)` — nenhum construtor precisou ser alterado; componentes são substituíveis por mocks em testes de engine.

---

## Alternativas não adotadas

- **Componentes como serviços injetados via interface**: viável, mas adiciona indirection sem ganho real para o caso de uso atual. Pode ser promovido em Fase 7+ se necessidade de substituição dinâmica surgir.
- **Reset de SessionBudget por evento explícito de "início de sessão"**: descartado pois exigiria coordenação com `state_store`. Auto-reset por data é mais robusto e sem dependência.
- **FallbackTracker acionando pause automaticamente**: decidido manter separação de responsabilidades — tracker detecta, engine decide pausar (via `pause_policy`).

---

## Resultado

- **446 testes** passando (388 anteriores + 58 Fase 6)
- **Zero falhas** no suite completo
- Comportamento previsível e auditável via histórico em `pause_policy.history` e `fallback_tracker.events`

---

## Próximos passos sugeridos

- Fase 7: exposição de `pause_policy.as_snapshot()` e `fallback_tracker.as_snapshot()` no dashboard web
- Adicionar `record_feed_ok()` nas coletas de dados de mercado para ativar detecção de staleness por símbolo
- Considerar `is_ai_degraded` para degradar gracefully para estratégia sem IA externa em vez de bloquear
