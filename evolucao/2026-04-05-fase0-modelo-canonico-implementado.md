# Fase 0 — Modelo Canônico de Dados: Implementação Completa

**Data:** 2026-04-05  
**Status:** Concluído — 78 testes passando (59 existentes + 19 novos)

---

## Objetivo

Implementar a camada canônica de dados do roadmap (Fase 0): reconciliar o schema existente com um modelo formal de decisão → ordem → trade, sem perder rastreabilidade e com suporte a back-fill de legados.

---

## Problema que foi resolvido

O sistema existente registrava `trade_metrics` (resultado) e `runtime_events` (decisão), mas sem ligação formal entre eles. Não havia:
- `data_source` tagging (live vs replay vs hipótese)
- `decision_id` que percorresse toda a cadeia
- Entidades canônicas para comparativo entre sessões
- Serviço de reconciliação ou detecção de violações de invariante
- Command CLI para relatório comparativo

---

## Arquivos impactados

| Arquivo | Tipo de mudança |
|---|---|
| `ghost/config/settings.py` | +3 constantes de versão de schema canônico |
| `ghost/core/models.py` | +7 tipos canônicos, `opened_at` em TradeMetric |
| `ghost/persistence/metrics.py` | +3 tabelas SQLite, +7 métodos, helper `_row_to_canonical_trade` |
| `ghost/core/engine.py` | Protocolo estendido; 3 pontos de escrita canônica |
| `ghost/persistence/reconciliation.py` | Novo: `CanonicalReconciler` + `InvariantViolation` |
| `ghost/cli/main.py` | Novo subcommand `compare-sessions` |
| `ghost/tests/test_canonical.py` | Novo: 19 testes de contrato |

---

## Arquitetura implementada

### Cadeia canônica

```
CanonicalDecision  ──┐
                     │ decision_id
CanonicalOrder     ──┤
                     │ ticket (MT5 ID)
CanonicalTrade     ──┘ (+ order_id + decision_id)
```

### DataSource enum

```python
LIVE        # execução real (demo ou live)
REPLAY      # backtest com dados históricos
HYPOTHESIS  # simulação what-if sem execução
LEGACY      # migrado de trade_metrics antigos
```

### Tabelas SQLite criadas em `ghost_metrics.db`

- `canonical_decisions` + índice em (cycle_id, symbol)
- `canonical_orders` + índice em ticket + índice em decision_id
- `canonical_trades` + índice em order_id + ticket + closed_at

### Invariantes verificadas pelo `CanonicalReconciler`

1. Trade LIVE sem `order_id` → violação (exceto legados marcados como `migrado_de_trade_metrics`)
2. Trade com `duration_minutes < 0` → violação
3. Order LIVE sem `decision_id` → violação

### Pontos de escrita no engine

1. `_record_decision_event` — agora retorna `decision_id: str` e emite `CanonicalDecision`
2. `_execute_candidate` — captura `decision_id`, emite `CanonicalOrder` após `place_order`
3. `_handle_close_result` — emite `CanonicalTrade` via lookup por ticket

---

## Invariantes de schema

```python
CANONICAL_DECISIONS_SCHEMA_VERSION = 1
CANONICAL_ORDERS_SCHEMA_VERSION = 1
CANONICAL_TRADES_SCHEMA_VERSION = 1
```

Futuramente: ao incrementar versão, a `_ensure_database_schema` deve executar migração.

---

## Back-fill de legados

`reconcile_from_legacy_trade_metrics()` migra registros de `trade_metrics` para `canonical_trades` com `DataSource.LEGACY`. O dedup é por `(cycle_id, symbol, timestamp)`. É idempotente.

Via CLI: `ghost compare-sessions --backfill-legacy`

---

## CLI compare-sessions

```bash
ghost compare-sessions [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--json] [--backfill-legacy]
```

- Default: últimos 30 dias
- Compara LIVE vs REPLAY vs HYPOTHESIS
- Calcula delta PnL por fonte e por ativo
- Detecta violações de invariante no relatório

---

## Decisões de design e alternativas descartadas

### `opened_at` em TradeMetric (adotado)
Adicionado como `opened_at: datetime | None = None` para preservar compat retroativa. Em trades canônicos, é passado de `close_trade_context` que tem `opened_timestamp` disponível. Fallback: `closed_at - timedelta(minutes=duration_minutes)`.

### Reconciler com SQLite direto (adotado)
O `CanonicalReconciler` acessa o mesmo `database_path` via sqlite3 diretamente para as invariantes, evitando expor métodos de baixo nível no `SqliteMetricsRepository`. Alternativa — métodos adicionais no repository — descartada por over-engineering neste momento.

### `INSERT OR IGNORE` para idempotência (adotado)
Todas as inserções canônicas são idempotentes por `INSERT OR IGNORE` na chave primária `*_id`. Não há `UPSERT` porque entidades canônicas são imutáveis por design.

---

## Riscos e observações

- `get_canonical_order_by_ticket` retorna a ordem mais recente com aquele ticket (ORDER BY rowid DESC). Em casos de reentrada no mesmo símbolo com o mesmo ticket (improvável no MT5), pode retornar a ordem errada.
- O back-fill de legados computa `opened_at = closed_at - timedelta(minutes=duration_minutes)` — é uma aproximação. Para trades reais, o `opened_at` exato está no MT5.

---

## Próximos passos (Fase 1)

Com a cadeia canônica no lugar, a **Fase 1** (execução guiada por estado) pode usar:
- `list_canonical_trades(data_source=LIVE)` para ver histórico real
- `get_canonical_pnl_report(LIVE)` para calibração de tamanho de posição
- `validate_invariants()` como health-check antes de ligar o engine
