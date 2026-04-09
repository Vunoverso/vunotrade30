# Telegram — Notificações de Mercado Completo

**Data:** 2026-04-07  
**Status:** Implementado e testado ✅

---

## Objetivo

Reformular todas as notificações Telegram para:
- Eliminar spam de STATUS OPERACIONAL
- Mostrar entradas com ticket/hora/SL/TP
- Linkar entrada↔fechamento pelo mesmo `#ticket`
- Avisar mercado fechado (1x a cada 4h)
- Avisar mercado prestes a abrir (~10 min antes)

---

## Mudanças implementadas

### `ghost/config/settings.py`
- `TELEGRAM_MARKET_CLOSED_THROTTLE_SECONDS = 14400` (4h)
- `TELEGRAM_MARKET_OPENING_SOON_THROTTLE_SECONDS = 3600` (1h)
- `FOREX_OPENING_SOON_MINUTES = 10`

### `ghost/notifications/telegram.py`
- `_BLOCKED_EVENT_TYPES = frozenset({"market_context"})` — suprime STATUS OPERACIONAL
- `_resolve_throttle_seconds`: `market_closed` → 14400, `market_opening_soon` → 3600

### `ghost/notifications/formatter.py`
- `format_order_result_message` — novo formato compacto com `#ticket`, hora, SL/TP, timeframe
- `format_trade_closed_message` — LUCRO/PREJUIZO com `#ticket`
- `format_market_context_message` — retorna `""` (suprimido)
- `format_market_closed_message` — `🔴 Mercado fechado\nPróxima abertura: seg DD/MM às HH:MM UTC`
- `format_market_opening_soon_message` — `🟡 Mercado abre em X min\nAbertura: ...` (**adicionado**)
- `format_notification` dispatcher atualizado para todos os eventos

### `ghost/core/engine.py`
- `_maybe_notify_market_context` reescrito:
  - Se `0 < minutes_until_open <= FOREX_OPENING_SOON_MINUTES` → dispara `market_opening_soon`
  - Caso contrário → dispara `market_closed` (throttle 4h)
- Payload `order_result` agora inclui `timeframe`, `trend_timeframe`, `opened_at`

---

## Correção aplicada

**Problema:** `format_market_opening_soon_message` estava referenciada no dispatcher mas a função não existia no arquivo, causando `NameError` em runtime.

**Causa:** A sessão anterior adicionou a referência no dispatcher mas a função não foi escrita no arquivo (possivelmente substituição que falhou silenciosamente).

**Solução:** Função criada em `formatter.py` logo antes de `format_ai_advice_message`, com mesma lógica de parse de data ISO 8601 e `_DIAS_PT`.

---

## Formato das mensagens no Telegram

```
ENTRADA CONFIRMADA — 14:32 | #10045
EURUSD | M1/H1 | COMPRA
Preco: 1.08432
SL: 1.08310
TP: 1.08700
Motivo: rompimento confirmado
Lote: 0.01
```

```
FECHADO — LUCRO | #10045
EURUSD | PnL: +12.50
Motivo: take_profit
```

```
🔴 Mercado fechado
Próxima abertura: seg 06/04 às 00:00 UTC

Posições: 3 fechadas
Forex: —  |  Cripto: —
```

```
🟡 Mercado abre em 8 min
Abertura: ter 07/04 às 00:00 UTC
Prepare os gráficos — o robô já está monitorando.
```

---

## Testes

- 446/446 testes passando
- Teste manual Telegram: `ok: True | erro: None` para todos os formatos
- Arquivo temporário de teste removido após validação
