# 2026-04-08 — Filling Mode Fix + Sincronização Histórico MT5

## Objetivo

Corrigir dois bugs críticos que impediam o dashboard de mostrar trades:
1. Todos os pedidos LIVE eram rejeitados com "Unsupported filling mode"
2. Trades fechadas no MT5 não populavam `trade_metrics` (dashboard mostrava "Sem trades hoje")

---

## Problema 1: Unsupported filling mode

**Causa raiz**: `execution.py` hardcodava `ORDER_FILLING_IOC` (valor 1) mas o servidor
MetaQuotes-Demo requer `ORDER_FILLING_RETURN` (valor 2).

**Fix aplicado** — `ghost/core/execution.py`:
- Adicionado método `_get_filling_mode(self, symbol_info) -> int`
- Lê bitmask `symbol_info.filling_mode`: bit 0 = FOK, bit 1 = IOC, bit 2 = RETURN
- Fallback seguro: RETURN (2) para MetaQuotes Demo sem bitmask definido
- `place_order` e `close_position` agora usam o método dinâmico

---

## Problema 2: Dashboard sem histórico

**Causa raiz**: `trade_metrics` só é gravado quando o robô Python fecha uma posição
que ele mesmo abriu. Trades manuais e de sessões anteriores não eram importadas.

**Fix aplicado**:

### `ghost/core/market.py`
- `history_deals_get(date_from, date_to)` adicionado ao protocolo, gateway e mock
- `fetch_closed_trades_today()` em `MarketDataService`: consulta `history_deals_get`
  do início do dia UTC até agora; agrupa deals por `position_id` (entry=0 IN, entry=1 OUT).
  Retorna lista de dicts com: `symbol`, `direction`, `lot_size`, `entry_price`,
  `exit_price`, `pnl`, `duration_minutes`, `exit_reason`, `timestamp`, `_from_mt5: True`

### `ghost/core/engine.py`
- `_sync_mt5_history_to_trade_metrics()` — novo método:
  - Chama `fetch_closed_trades_today()`
  - Constrói `TradeMetric` para cada trade importada (cycle_id="mt5_import")
  - Grava via `metrics_repository.record_trade_metric()`
- Chamado em `run_forever()` imediatamente após `session_started` notify

---

## Bug adicional corrigido: estrutura engine.py corrompida

Durante a sessão anterior, a inserção de `_sync_mt5_history_to_trade_metrics`
danificou o arquivo `engine.py` de duas formas:

1. **Duplicou o método `stop`** — segunda cópia removida
2. **Removeu a linha `def _analyze_symbol(...)`** — método foi restaurado:
   ```python
   def _analyze_symbol(self, symbol: str, cycle_id: str) -> tuple[PreparedSymbolCandidate | None, SymbolCycleOutcome | None]:
   ```

---

## Arquivos impactados

- `ghost/core/execution.py` — filling mode dinâmico
- `ghost/core/market.py` — history_deals_get + fetch_closed_trades_today
- `ghost/core/engine.py` — _sync_mt5_history_to_trade_metrics + _analyze_symbol restaurado

---

## Validação

- **446/446 testes passando** após todas as correções
- `_get_filling_mode` testado via execução real: servidor MetaQuotes-Demo usará RETURN

---

## Próximos passos

1. Reiniciar o bot com Live Orders ativado
2. Verificar que ordens executam sem "Unsupported filling mode"
3. Confirmar que o dashboard mostra trades do dia após sincronização de startup
4. Monitorar `runtime_events` para eventuais erros de `_sync_mt5_history_to_trade_metrics`
