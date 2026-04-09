# Gate Estrutural: Fibonacci, Pivôs e Atraso de Pré-Sinal — Correção dos Testes

**Data:** 2026-04-07  
**Status:** Concluído — 446/446 testes passando

---

## Objetivo

Corrigir a regressão de testes causada por duas implementações desta sessão:
1. **Gate estrutural de Fibonacci/Pivô** em `signals.py`
2. **Mecanismo de pré-sinal com atraso de 3 min** em `engine.py`

---

## Problema

Após o gate estrutural e o pré-sinal serem adicionados, 3 testes do `test_engine.py` passaram a falhar com `pre_signal_delay` bloqueando execução, e 1 teste do `test_signals.py` passou a retornar `LONG_REVERSAL` ao invés de `NEUTRAL`.

### Causa 1 — Pré-sinal bloqueia execução em ciclo único

O mecanismo em `engine._execute_candidate()` registra o sinal em `_pending_signals` na primeira detecção e retorna **sem executar**. Testes que chamam `run_cycle()` uma única vez nunca chegam ao `order_result`.

**Fix:** Pré-semear `_pending_signals` com timestamps já expirados (> `SIGNAL_PRE_DELAY_SECONDS + 10s`) antes do `run_cycle()`. O sinal pre-semeado deve usar o **valor exato** do Signal enum (ex: `"long_reversal"`, não `"long"`), pois o check em `_execute_candidate` compara strings diretamente.

### Causa 2 — Signal value mismatch no pre-seed

O sinal gerado pelos candles mock de uptrend é `Signal.LONG_REVERSAL` (`"long_reversal"`), não `Signal.LONG` (`"long"`). Pre-semear `"long"` causava mismatch, re-disparando o pré-sinal no ciclo de execução.

**Fix:** Alterar pre-seed do teste 1 para `"long_reversal"`. Testes 2 e 3 (com `RankingStrategyStub` que força `Signal.LONG`) continuam usando `"long"` ✓.

### Causa 3 — Gate Fibonacci empurra volatile test acima do threshold 0.70

O `_build_analysis()` padrão em `test_signals.py` usa:
- `current_bid=1.1000, current_ask=1.1002` (preço ≈ 1.1001)
- `fibonacci_levels={"0.5": 1.1000}` + `pivot_levels.pivot=1.1000`

Com preço praticamente **na** fib 0.5 e no pivot, `fib_score ≈ 0.75`. No regime volátil (peso fib = 0.15), isso somou ~0.11 ao total, cruzando o threshold de 0.70 e gerando sinal `LONG_REVERSAL` onde NEUTRAL era esperado.

**Fix:** No teste `test_determine_base_signal_volatile_returns_neutral_by_default`, override `current_bid=1.1025, current_ask=1.1027` — afasta o preço de todos os níveis técnicos (fib 0.5 e todos os pivôs estão em 1.0900–1.1100, com tolerância max 0.0020). `fib_score = 0.0` → gate estrutural aciona → NEUTRAL com razão "volatilidade" ✓.

---

## Arquivos Modificados

| Arquivo | Mudança |
|---------|---------|
| `ghost/tests/test_engine.py` | Import de `SIGNAL_PRE_DELAY_SECONDS`; tick padrão mudou de `(1.1000, 1.1002)` para `(1.1105, 1.1107)` (perto fib 0.5); pre-seed `_pending_signals` com timestamps expirados em 3 testes |
| `ghost/tests/test_signals.py` | Volatile test: override bid/ask para afastar preço dos níveis técnicos |

---

## Tick Default no FakeMarketDataService

O tick padrão foi alterado de `(1.1000, 1.1002)` para `(1.1105, 1.1107)` para satisfazer o gate de proximidade a nível técnico.

Com os candles mock (80 candles, `trend_step=0.00015`):
- Últimos 20 candles: high=1.1123, low=1.10885, range=0.00345
- Fib 0.5 = 1.110575 — preço 1.1106 fica a 0.000025 desta fib (≈2.8% da tolerância)
- ATR ≈ 0.0006, fib_tolerance = 0.0009
- `fib_score ≈ 0.778 >> FIBONACCI_MIN_SCORE_FOR_ENTRY (0.35)` → gate passa ✓

---

## Estado Final

- **446/446 testes passando**
- Sem regressões
- Engine com gate estrutural ativo e pré-sinal funcional

---

## Próximos Passos

- Iniciar bot com live orders pelo dashboard para testar em conta Demo MT5
- Opcional: parametrizar `SIGNAL_PRE_DELAY_SECONDS` via `config_override.json`
