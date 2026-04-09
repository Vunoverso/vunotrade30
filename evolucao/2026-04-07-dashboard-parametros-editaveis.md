# Dashboard — Aba de Parâmetros Editáveis

**Data:** 2026-04-07  
**Objetivo:** Permitir edição visual dos parâmetros de trading/budget no dashboard sem necessidade de editar código ou arquivos manualmente.

---

## Motivação

O bot não tinha interface para ajustar parâmetros de operação (lote, risco, budget de sessão, confiança mínima, símbolos ativos). Toda mudança exigia editar `settings.py` diretamente. A solução foi criar um sistema de override via arquivo JSON que persiste entre reinicios.

---

## Arquitetura implementada

### Fluxo de override

```
settings.py (defaults)
       ↓
data/config_override.json (valores customizados, opcional)
       ↓ (bot lê ao iniciar via cli/main.py)
ghost engine usa os valores efetivos
```

### Componentes criados/alterados

| Arquivo | Mudança |
|---|---|
| `ghost/config/settings.py` | Adicionado `EDITABLE_PARAMS`, `apply_overrides()`, `load_config_override()` |
| `ghost/cli/main.py` | Chama `load_config_override()` antes de iniciar o engine |
| `ghost/dashboard/server.py` | 3 novas rotas: `GET/POST /api/config`, `POST /api/config/reset` |
| `ghost/dashboard/static/index.html` | Nav item ⚙️ Parâmetros + `section-params` |
| `ghost/dashboard/static/app.js` | `fetchConfig`, `renderParams`, `saveConfig`, `resetConfig` |
| `ghost/dashboard/static/style.css` | CSS completo da seção params |

---

## Parâmetros expostos (13 total)

| Chave | Tipo | Default |
|---|---|---|
| `INITIAL_LOT` | float | 0.01 |
| `MAX_RISK_PER_TRADE_PCT` | float | 1.5 |
| `MAX_DAILY_LOSS_PCT` | float | 4.5 |
| `MAX_CONCURRENT_POSITIONS` | int | 10 |
| `FOREX_DIRECIONAL_MIN_CONFIDENCE` | float | 62.0 |
| `FOREX_LATERAL_MIN_CONFIDENCE` | float | 58.0 |
| `CRYPTO_MOMENTUM_MIN_CONFIDENCE` | float | 65.0 |
| `SESSION_BUDGET_MAX_EXECUTIONS_TOTAL` | int | 10 |
| `SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL` | int | 3 |
| `SESSION_BUDGET_MAX_EXECUTIONS_FOREX` | int | 7 |
| `SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO` | int | 3 |
| `ACTIVE_SYMBOLS` | list | [EURUSD, GBPUSD, USDJPY] |

---

## Bugs encontrados e corrigidos

### Bug 1 — `_DATA_DIR` relativo sobrescrevia o absoluto

**Causa:** `server.py` definia corretamente `_DATA_DIR = Path(__file__).parent.parent.parent / "data"` no topo, mas o bloco `__main__` usava `default=Path("data")` no argparse, que chamava `configure(Path("data"))` e sobrescrevia para path relativo ao CWD.

**Fix:** Mudado o default do argparse para:
```python
default=Path(__file__).parent.parent.parent / "data"
```

**Impacto:** Sem este fix, `POST /api/config` retornava 500 ao tentar escrever em `data/config_override.json` (path relativo ao diretório de onde o processo foi iniciado, que geralmente é `E:\projeto-soul`).

---

## Comportamento esperado (interface)

1. Usuário clica em **⚙️ Parâmetros** na nav  
2. Dashboard carrega os 13 parâmetros agrupados em 4 cards:
   - Execução (lote, risco, loss, posições)
   - Confiança mínima (3 parâmetros)
   - Budget de sessão (4 parâmetros)
   - Símbolos ativos (chips checkbox)
3. Campos com override ativo mostram badge roxo "custom"
4. Usuário altera valores e clica **Salvar**
5. Dashboard exibe aviso "Reinicie o bot para aplicar as mudanças"
6. Botão **Resetar** remove o override.json e volta aos defaults

---

## Próximos passos sugeridos

- [ ] Quando bot for reiniciado via dashboard (Start), `load_config_override` já é chamado automaticamente via `cli/main.py` — confirmar que isso funciona no fluxo integrado
- [ ] Considerar live-reload: engine monitorar changes no override.json a cada N min (complexidade maior, não prioritário)
- [ ] Adicionar validação de range no frontend (min/max já vêm do schema)
