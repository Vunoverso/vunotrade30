# Correção: PNL zerado e win rate incorreto em fechamentos externos

**Data:** 2026-04-05  
**Módulos impactados:** `ghost/core/engine.py`, `ghost/core/market.py`

## Problema

Quando uma posição era fechada externamente (SL/TP do broker) antes do bot executar o close,
o engine detectava o ticket como "orfão" e chamava `fetch_last_closed_deal` para recuperar pnl e preço de saída.

Se o histórico MT5 ainda não tinha sido atualizado no momento da consulta (race condition de timing),
`fetch_last_closed_deal` retornava `None` e o trade era gravado com `pnl=0.0` e `exit_price=0.00000`.

Consequência:
- PNL do trade ficava zerado no dashboard
- Trade era contado como loss (condição `pnl <= 0` no SQL)
- Win rate diminuía incorretamente

## Causa raiz

`_manage_open_positions` chamava `close_trade_context` imediatamente mesmo quando `closed_deal is None`,
irreversivelmente deletando o ticket do `open_trades` com dados errados.

## Correção aplicada

### `ghost/core/engine.py`
- Adicionado campo `_orphan_retry_count: dict[int, int]` à classe `TradingEngine`.
- Quando `closed_deal is None`, o engine **pula** o processamento do orphan naquele ciclo
  e incrementa o contador de tentativas.
- Após 5 tentativas (`_MAX_ORPHAN_RETRIES`) sem encontrar o deal, usa fallback com valores zerados
  (comportamento anterior, agora apenas como último recurso).
- Quando o deal é encontrado, o contador é limpo.

### `ghost/core/market.py`
- `fetch_last_closed_deal` agora inclui `swap` e `commission` no cálculo do `profit` total,
  tornando o PNL mais preciso (profit líquido real creditado na conta).

## Resultado

- Trades com SL/TP externo aguardam até `_MAX_ORPHAN_RETRIES` ciclos para o histórico MT5 atualizar.
- PNL é registrado corretamente, win rate reflete a realidade.
- 442 testes passando sem regressão.

## Observação

Se após 5 ciclos o deal ainda não for encontrado (ex: broker com histórico lento), o fallback grava
pnl=0.0 e loga `warning`. Caso seja recorrente, aumentar `_MAX_ORPHAN_RETRIES` ou adicionar
notificação específica.
