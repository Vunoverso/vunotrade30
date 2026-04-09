# Dashboard — Controle do Bot pela Web

**Data:** 2026-04-05  
**Objetivo:** Eliminar dependência de arquivos .bat para iniciar/parar o bot; controle via browser.

---

## Motivação

O usuário não queria abrir o terminal para usar `.bat` ou `python -m ghost.cli.main run`.  
O dashboard já existia como painel de leitura; foi estendido com controle de processo.

---

## Decisão de arquitetura

O bot passa a rodar como **subprocesso do servidor do dashboard** (`subprocess.Popen`).  
Trade-off aceito: se o dashboard morrer, o bot morre junto.  
Alternativas descartadas:
- **Supervisor externo** (systemd/PM2): complexidade desnecessária neste momento.
- **Arquivo de sinal** (flag file que o bot monitora): delay maior, more moving parts.

---

## Arquivos impactados

| Arquivo | Tipo | Mudança |
|---|---|---|
| `ghost/dashboard/server.py` | backend | Imports subprocess/threading + helpers + 3 endpoints |
| `ghost/dashboard/static/index.html` | frontend | Painel "Controle do Bot" na sidebar |
| `ghost/dashboard/static/app.js` | frontend | `startBot()`, `stopBot()`, `fetchBotControl()`, `_updateCtrlButtons()` |
| `ghost/dashboard/static/style.css` | frontend | `.bot-control`, `.ctrl-btn`, `.ctrl-msg` + variantes |

---

## Implementação

### server.py

Adicionados no topo:
```python
import subprocess, sys, threading
_bot_proc: subprocess.Popen | None = None
_bot_lock = threading.Lock()
```

Helpers:
- `_bot_running()` — `poll() is None`
- `_bot_symbols()` — lê `.env` chave `SYMBOLS=`, fallback `["EURUSD","GBPUSD","USDJPY"]`

Endpoints novos:
- `GET /api/control/status` → `{"running": bool, "pid": int|null}`
- `POST /api/control/start` → lança `python -m ghost.cli.main run --symbols ...`
- `POST /api/control/stop` → `terminate()` + `wait(5s)` + `kill()` se necessário

Modo padrão: **dry-run** (sem `--live-orders`).  
Bot roda com `stdout=DEVNULL, stderr=DEVNULL`; logs vão para o arquivo de log do bot.

### Frontend

- Sidebar: dois botões (`▶ Iniciar` / `■ Parar`) + mensagem de feedback (`ctrlMsg`)
- Polling de 5s já existente foi estendido para incluir `fetchBotControl()`
- Estado dos botões: `btnStart.disabled = running`, `btnStop.disabled = !running`
- Feedback imediato ao clicar (mensagem + botões desabilitados temporariamente)
- Erros exibidos em vermelho via `.ctrl-msg--error`

---

## Testes

- `GET /api/control/status` respondeu `{"running": false, "pid": null}` ✅
- `GET /api/snapshot` continua respondendo ciclo 106 / saldo 100000 ✅
- Import limpo sem erros ✅

---

## Observações

- O bot inicia com `--log-level INFO`; pode ser ajustado para `ERROR` em produção.
- Para modo live é necessária mudança futura no endpoint (parâmetro `live=true`).
- A sidebar agora tem: logo → nav → bot-control → status-pill → footer.

---

## Próximos passos

- Avaliar adição de checkbox "Ordens reais" para habilitar `--live-orders` de forma explícita.
- Considerar mostrar o PID e tempo de uptime do processo no painel.
