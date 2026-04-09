# 2026-04-08 — Quick Wins: Estabilidade + Desbloqueio de Entradas

## Objetivo

Implementar melhorias rápidas identificadas na auditoria completa do sistema para:
1. Corrigir crashes por corrupção de state.json
2. Desbloquear entradas que estavam sendo barradas por gates excessivos
3. Tornar o sistema observável com logs detalhados de confluência
4. Permitir hot-reload de configuração sem reiniciar o motor

## Alterações implementadas

### A1 — Escrita atômica de JSON (state.py)
- **Problema:** `json.dump()` direto causava corrupção em crash/restart
- **Solução:** Novo helper `_atomic_json_write()` com `tempfile.mkstemp()` → `os.fdopen()` → `json.dump()` → `flush()` → `fsync()` → `os.replace()`
- **Arquivos:** `ghost/persistence/state.py`
- **Impacto:** `_write_state_payload`, `save_status_snapshot`, `save_loss_memory`, `save_psychology_state`

### A2 — Log em exceções silenciosas (state.py, settings.py)
- **Problema:** `except: pass` ocultava erros críticos
- **Solução:** Substituídos por `except Exception: LOGGER.warning(...)` com contexto
- **Arquivos:** `ghost/persistence/state.py` (update_open_trade_profit), `ghost/config/settings.py` (load_config_override)

### A3 — Hot-reload config_override.json (engine.py, runtime.py)
- **Problema:** Configuração era carregada UMA vez no startup; mudanças exigiam restart
- **Solução:** `_check_config_reload()` verifica `os.path.getmtime()` a cada ciclo; se mudou, chama `load_config_override()` novamente
- **Arquivos:** `ghost/core/engine.py` (novo método + chamada no `run_cycle`), `ghost/cli/runtime.py` (passa `_config_override_path` ao engine)
- **Campos novos no dataclass:** `_config_override_path: Path | None`, `_config_last_mtime: float`

### B1 — Gate Fibonacci relaxado (settings.py)
- **Problema:** `FIBONACCI_MIN_SCORE_FOR_ENTRY = 0.35` matava 90%+ dos sinais antes da confluência
- **Solução:** Reduzido para `0.15`
- **Arquivo:** `ghost/config/settings.py`

### B2 — Floor de volume (signals.py)
- **Problema:** `_score_volume_confirmation()` retornava 0.0 para volume normal, zerando 13-23% do score total
- **Solução:** Fórmula `0.3 + 0.7 * min(max(ratio-1.0,0.0)/0.8, 1.0)` — floor de 0.3 para volume normal
- **Arquivo:** `ghost/core/signals.py`

### B3 — Thresholds reduzidos (settings.py, config_override.json)
- **Antes:** TRENDING 0.62, RANGING 0.68, VOLATILE 0.72
- **Depois:** TRENDING 0.48, RANGING 0.42, VOLATILE 0.55
- **Arquivos:** `ghost/config/settings.py`, `data/config_override.json`

### D1 — Log detalhado de confluência (signals.py)
- **Problema:** Quando sinal era NEUTRAL, não havia como saber qual componente falhou
- **Solução:** Bloco de logging em `determine_base_signal()` mostrando regime, score_total, threshold, 7 componentes, motivo do gate, near_key_level
- **Arquivo:** `ghost/core/signals.py`

## Validação

### Testes: 460 passando, zero falhas
### Run-once (22:01 UTC, 6 pares):
- **USDCHF:** score 0.588 > threshold 0.42 — passou gates, mas `_resolve_ranging_signal` retorna NEUTRAL porque preço não está perto de suporte/resistência com RSI confirmando (comportamento correto para ranging)
- **USDJPY:** confluência 0.41 < 0.42 (margem estreita)
- **NZDUSD:** confluência 0.39 < 0.42
- **EURUSD, GBPUSD, AUDUSD:** bloqueados por `whale_detected` (spike de volume + preço nesse horário)

### Análise
Os gates B1/B2/B3 não estão mais matando sinais. As recusas atuais são por motivos técnicos legítimos:
1. Whale detection (3 pares) — volume anormal real no final de sessão US
2. Ranging sem confluência de suporte/resistência (1 par) — correto
3. Score marginalmente abaixo do threshold (2 pares) — diferença mínima

## Riscos
- WHALE_VOLUME_RATIO = 2.0 pode ser agressivo demais; monitorar se bloqueia muitas entradas no horário Londres/NY
- Thresholds novos precisam validação em horário de pico (08-16 UTC) quando mercado está mais ativo

## Próximos passos prioritários
- [ ] C1: SL/TP dinâmico com ATR (bounds) em execution.py
- [ ] B4: Zona neutra EMA200 para evitar bloqueio absoluto
- [ ] Relaxar ou refinar whale detection (WHALE_VOLUME_RATIO 2.0→2.5?)
- [ ] E1/E2: FVG + Order Blocks como componentes adicionais
- [ ] Monitorar entradas reais nas próximas sessões
