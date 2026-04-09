# Live Orders + Pré-Sinal com Antecipação de 3 Minutos

**Data:** 2026-04-05  
**Objetivo:** Permitir que o bot envie ordens reais ao MT5 via dashboard web, e implementar alerta antecipado de 3 minutos antes de cada entrada.

---

## Problema identificado

- O robô detectava sinais e notificava o Telegram com `ENTRADA SKIPPED` porque o padrão da CLI é `dry_run=True` (sem `--live-orders`).  
- O dashboard só iniciava o bot em modo simulação.
- Não havia mecanismo de antecipação de sinal — entrada era imediata após detecção.

---

## Solução implementada

### 1. `ghost/config/settings.py`
- Adicionado `SIGNAL_PRE_DELAY_SECONDS = 180` — constante de 3 minutos de atraso para execução.

### 2. `ghost/core/engine.py`
- Adicionado campo `_pending_signals: dict[str, tuple[str, datetime]]` ao `TradingEngine`.
- Em `_execute_candidate`, antes de chamar `place_order`:
  - **Primeira detecção do sinal**: registra no `_pending_signals`, envia evento `pre_signal` ao Telegram, retorna sem executar.
  - **Sinal confirmando dentro do prazo**: retorna com `risk_filter=pre_signal_waiting` e informa segundos restantes.
  - **Prazo atingido (sinal persistiu 3+ min)**: limpa da fila e executa a ordem normalmente.
- Importado `SIGNAL_PRE_DELAY_SECONDS` de `settings`.

### 3. `ghost/notifications/formatter.py`
- Adicionada função `format_pre_signal_message(payload)` — formata o alerta `⚡ PRE-SINAL — entrada em ~3 min` com símbolo, direção, preço ref, SL, TP, motivo e lote.
- Registrada no dispatcher `format_notification` para `event_type == "pre_signal"`.

### 4. `ghost/dashboard/server.py`
- Endpoint `POST /api/control/start` tornado `async` para receber body JSON.
- Aceita `live_orders: bool` — se `True`, adiciona `--live-orders` ao comando CLI do subprocesso.
- Mensagem de retorno indica modo: `LIVE-ORDERS` ou `SIMULAÇÃO (dry-run)`.

### 5. `ghost/dashboard/static/index.html`
- Adicionado `<input type="checkbox" id="chkLiveOrders">` com label "Live Orders" na área de controle do bot.

### 6. `ghost/dashboard/static/app.js`
- `startBot()` agora lê o estado do checkbox `chkLiveOrders` e envia `{ live_orders: true/false }` no body do POST.

### 7. `ghost/dashboard/static/style.css`
- Adicionado estilo para `.live-toggle` (label + checkbox): verde quando ativado, dim quando desativado.

---

## Fluxo operacional após a mudança

```
Ciclo detecta sinal forte
    → 1ª vez: envia "⚡ PRE-SINAL" no Telegram + registra timestamp
    → Próximos ciclos (~3 min): aguarda, exibe "Xseg restantes"
    → Após 3 min com sinal persistindo: executa ordem real no MT5
    → Se sinal reverter antes de 3 min: entrada cancelada naturalmente
```

---

## Timeframes

| Timeframe | Papel |
|-----------|-------|
| **H1** | Direção da tendência (define COMPRA ou VENDA) |
| **M1** | Gatilho da entrada (timing preciso) |

---

## Como iniciar com ordens reais

**Via dashboard web:**
1. `python -m ghost.cli.main dashboard-web`
2. Acesse `http://localhost:8080`
3. Marque o checkbox **Live Orders**
4. Clique em **▶ Iniciar**

**Via terminal:**
```
python -m ghost.cli.main run --live-orders --symbols EURUSD GBPUSD USDJPY
```

---

## Riscos e observações

- O atraso de 3 min é ajustável via `SIGNAL_PRE_DELAY_SECONDS` em `settings.py`.
- Se o sinal reverter dentro dos 3 min, a entrada é cancelada automaticamente (sem custo).
- O campo `_pending_signals` é em memória — reiniciar o bot zera as filas pendentes.
- Conta em uso: **MetaQuotes-Demo** (conta demo, sem risco real).

---

## Próximos passos

- Considerar tornar `SIGNAL_PRE_DELAY_SECONDS` configurável via `config_override.json` / dashboard.
- Avaliar purge automático de sinais muito antigos (ex.: > 10 min sem confirmação).
