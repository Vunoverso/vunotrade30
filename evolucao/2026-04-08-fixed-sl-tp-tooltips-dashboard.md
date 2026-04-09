# 2026-04-08 — SL/TP Fixos + Tooltips no Dashboard

## Objetivo

Permitir que o usuário defina Stop Loss e Take Profit em **pontos fixos** via dashboard,
sobrescrevendo o cálculo dinâmico por ATR. Quando os campos estão em 0, o sistema volta ao cálculo automático.

Adicionalmente: exibir **popups flutuantes de ajuda** em cada card de parâmetros para o usuário entender o que cada grupo controla.

---

## Arquivos Impactados

| Arquivo | Mudança |
|---|---|
| `ghost/config/settings.py` | +`FIXED_SL_POINTS = 200`, `FIXED_TP_POINTS = 100` + entradas no EDITABLE_PARAMS |
| `ghost/core/execution.py` | Lógica para usar pontos fixos em `prepare_order_request` quando > 0 |
| `ghost/dashboard/server.py` | `_CONFIG_SCHEMA` — adicionados `FIXED_SL_POINTS` e `FIXED_TP_POINTS`, max do lote corrigido para 100.0 |
| `ghost/dashboard/static/app.js` | Grupo 'Execução' com novos campos + sistema de tooltip por card + hints inline por campo |
| `ghost/dashboard/static/style.css` | Estilos de `.tooltip-btn` (botão `?` flutuante) e `.param-hint` (texto abaixo do campo) |

---

## Decisão Técnica: "Pontos MT5" vs "Pips"

- Optou-se por usar **pontos MT5** (`symbol_info.point`) como unidade base.
- Para EURUSD (5 decimais): 1 ponto = 0.00001; 200 pontos = 0.002 = 20 pips.
- Para USDJPY (3 decimais): 1 ponto = 0.001; 200 pontos = 0.2 = 20 pips.
- A escala é proporcional entre símbolos — comportamento consistente.

### Alternativa não adotada
Usar pips diretamente (0.0001 fixo). Descartado pois exige manter tabela separada de pip-value por símbolo; MT5 já fornece `symbol_info.point` nativamente.

---

## Comportamento

### Defaults configurados
- `FIXED_SL_POINTS = 200` → ~20 pips para EURUSD
- `FIXED_TP_POINTS = 100` → ~10 pips para EURUSD (foco em scalping)

### Lógica em execution.py
```python
if _cfg.FIXED_SL_POINTS > 0 or _cfg.FIXED_TP_POINTS > 0:
    symbol_info = self.market_data_service.gateway.symbol_info(symbol)
    if symbol_info is not None:
        point = symbol_info.point
        if _cfg.FIXED_SL_POINTS > 0:
            stop_distance = _cfg.FIXED_SL_POINTS * point
        if _cfg.FIXED_TP_POINTS > 0:
            take_profit_distance = _cfg.FIXED_TP_POINTS * point
```

- Fallback: se `symbol_info` for None (sem MT5), mantém cálculo ATR.

---

## Tooltips Implementados

- CSS puro — sem dependência externa.
- Ícone `?` circular ao lado do título de cada card.
- Popup aparece no hover via `::after` com `content: attr(data-tooltip)`.
- Textos em português simples:
  - **Execução**: explicação de lotes, risco, SL/TP fixos.
  - **Confiança mínima**: nota mínima para entrar em trade.
  - **Budget por sessão**: limite de operações por sessão.
  - **Símbolos ativos**: quais pares o robô opera.
- **Hints inline** abaixo dos campos FIXED_SL_POINTS, FIXED_TP_POINTS, INITIAL_LOT, MAX_RISK_PER_TRADE_PCT.

---

## Testes

- 442 testes passando após as mudanças (exit code 0).
- Bot reiniciado com PID 30624 em modo LIVE-ORDERS.

---

## Próximos Passos

- Monitorar se 200/100 pontos são valores adequados para o estilo de operação.
- Considerar adicionar seletor de unidade (pontos vs pips) se usuários confundirem.
