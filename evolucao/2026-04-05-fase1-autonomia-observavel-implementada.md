# Fase 1 — Autonomia Observável de Runtime: Implementação Completa

**Data:** 2026-04-05  
**Status:** Concluído — 130 testes passando (78 anteriores + 52 novos, zero regressão)

---

## Objetivo

Dar ao runtime mais autonomia prática com rastreabilidade total de cada transição operacional, sem misturar isso com inteligência de leitura de mercado (Fase 2).

---

## Fronteira respeitada

| Incluído | Excluído |
|---|---|
| Memória curta por símbolo e por setup | Price action estrutural |
| Cooldowns mais inteligentes (por setup) | Suporte/resistência como sinal |
| Gates de estado operacional | Desempate técnico de ranking |
| Máquina de estados explícita | Sinais extras de contexto |
| Política de inconsistências | |

---

## Arquivos impactados

| Arquivo | Tipo |
|---|---|
| `ghost/core/state_machine.py` | Novo |
| `ghost/core/short_term_memory.py` | Novo |
| `ghost/config/settings.py` | +6 constantes |
| `ghost/core/models.py` | +2 valores em RiskFilterType |
| `ghost/core/engine.py` | Integração em 8 pontos |
| `ghost/tests/test_state_machine.py` | Novo — 33 testes |

---

## Arquitetura implementada

### Máquina de estados (`RobotStateMachine`)

6 estados com grafo explícito de transições válidas:

```
OBSERVANDO           → AGUARDANDO_CONFIRMACAO, ELEGIVEL, PAUSADO_POR_CONTEXTO
AGUARDANDO_CONFIRMACAO → OBSERVANDO, ELEGIVEL, PAUSADO_POR_CONTEXTO
ELEGIVEL             → OBSERVANDO, BLOQUEADO_POR_RISCO, BLOQUEADO_POR_BUDGET, PAUSADO_POR_CONTEXTO
BLOQUEADO_POR_RISCO  → OBSERVANDO, PAUSADO_POR_CONTEXTO
BLOQUEADO_POR_BUDGET → OBSERVANDO, PAUSADO_POR_CONTEXTO
PAUSADO_POR_CONTEXTO → OBSERVANDO
```

**Política de inconsistências:**
1. Transição inválida → força OBSERVANDO + incrementa `inconsistency_count` + emite `state_transition_invalid` CRITICAL
2. Ao atingir `STATE_INCONSISTENCY_PAUSE_THRESHOLD` (3): `eligibility_paused = True`
3. Com `eligibility_paused`: candidatos aprovados pelo budget recebem `RiskFilterType.ELIGIBILITY_PAUSED` e não chegam a `_execute_candidate`
4. Resolução via `resolve_inconsistency()` (operação manual)

**`begin_processing(cycle_id, symbol=None)`:** reset administrativo entre unidades de processamento — não sujeito às regras de transição, não incrementa contador.

### Memória curta (`ShortTermMemory`)

Cooldown por **setup** = `strategy_name:direção` (mais granular que cooldown por símbolo).

**Hierarquia de bloqueio:**
1. `SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK` (3) falhas consecutivas → `SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS` (30 min)
2. Última execução dentro de `SETUP_COOLDOWN_SECONDS` (10 min) → cooldown padrão

**Outcomes registrados:** `executed`, `order_failed`, `risk_blocked`, `budget_blocked`, `setup_cooldown`

### Integração no engine

8 pontos de integração:

| Ponto | O que faz |
|---|---|
| `run_cycle` início | `state_machine.begin_processing(cycle_id)` |
| Budget loop — início de cada candidato | `state_machine.begin_processing(cycle_id, symbol=...)` |
| Budget loop — candidato bloqueado pelo budget | `OBSERVANDO → ELEGIVEL → BLOQUEADO_POR_BUDGET` |
| Budget loop — eligibility pausada | Emite evento + SymbolCycleOutcome com `ELIGIBILITY_PAUSED` |
| `_execute_candidate` — check de memória | Verifica setup cooldown antes de avaliar risco |
| `_execute_candidate` — antes da avaliação de risco | `OBSERVANDO → ELEGIVEL` |
| `_execute_candidate` — risco bloqueou | `ELEGIVEL → BLOQUEADO_POR_RISCO` + `record_outcome("risk_blocked")` |
| `_execute_candidate` — ordem executada | `ELEGIVEL → OBSERVANDO` + `record_outcome("executed")` |
| `_execute_candidate` — ordem falhou | `record_outcome("order_failed")` |

### Novas constantes (settings.py)

```python
SETUP_COOLDOWN_SECONDS = 600                         # cooldown por setup (vs 300s por símbolo)
SHORT_TERM_MEMORY_MAX_ENTRIES_PER_SETUP = 10         # histórico máximo por chave
SHORT_TERM_MEMORY_CONSECUTIVE_FAILURE_BLOCK = 3      # falhas → extended cooldown
SHORT_TERM_MEMORY_EXTENDED_COOLDOWN_SECONDS = 1800   # cooldown estendido (30 min)
STATE_INCONSISTENCY_PAUSE_THRESHOLD = 3              # inconsistências → pausa elegibilidade
```

### Novos valores em `RiskFilterType`

```python
SETUP_COOLDOWN = "setup_cooldown"
ELIGIBILITY_PAUSED = "eligibility_paused"
```

---

## Cobertura de testes

**`test_state_machine.py` — 33 testes:**
- 15 transições válidas parametrizadas
- 9 transições inválidas parametrizadas
- Incremento de inconsistência e limiar de pausa
- `resolve_inconsistency` e `begin_processing`
- Ciclos completos (risk_block, executed)
- `as_snapshot`

**`test_short_term_memory.py` (integrado no mesmo arquivo):**
- `make_setup_key` para 7 sinais
- Registro e leitura de outcomes
- Cooldown padrão após execução (dentro e fora da janela)
- Cooldown estendido (acima e abaixo do threshold)
- Reset de consecutive_failures por execução bem-sucedida
- Expiração do cooldown estendido
- Poda por max_entries
- `reset()` limpa tudo
- `as_snapshot`

---

## Decisões de design e alternativas descartadas

### Estado global vs estado por símbolo (adotado: global com reset entre símbolos)
A máquina é global na `TradingEngine`. `begin_processing(symbol=X)` reseta o estado antes de cada símbolo no loop, então a história fica tagueada. Alternativa descartada: uma instância por símbolo — maior complexidade e estado distribuído desnecessário para o pipeline sequencial atual.

### `_transition_state` como método helper (adotado)
Em vez de tratar o retorno de `state_machine.transition()` em cada local, um método helper centraliza o registro do evento crítico. Alternativa descartada: callback passado para a máquina — over-engineering.

### Setup cooldown separado do símbolo cooldown (adotado)
`SETUP_COOLDOWN_SECONDS = 600` (10 min) é mais restritivo que `SYMBOL_COOLDOWN_SECONDS = 300` (5 min) para o MESMO setup. Se o sinal mudar de direção (long → short) no mesmo símbolo, o símbolo cooldown ainda se aplica mas o setup cooldown não. Isso é o comportamento desejado para múltiplos setups por símbolo no futuro (Fase 2+).

---

## Riscos e observações

- `eligibility_paused` persiste entre ciclos até `resolve_inconsistency()` manual. Em produção, um operador (ou monitor automático) precisa invocar `ghost resolve-inconsistency` (não implementado ainda — pode ser adicionado como CLI command na camada transversal).
- `begin_processing` não valida transição — é by design. Qualquer estado pode resetar para OBSERVANDO no início de um novo processamento sem penalidade.
- A memória curta é in-memory e resetada ao reiniciar o processo. Para persistência entre sessões, seria necessário serializar para SQLite (não feito agora — escopo da Fase 4).

---

## Próximos passos (Fase 2)

Com a máquina de estados e memória curta implementadas, a **Fase 2** pode usar:
- `state_machine.as_snapshot()` como feature de contexto para análise (regime + estado operacional)
- `short_term_memory.get_recent_outcomes(symbol, setup_key)` para desempate no ranking por performance recente
- `AGUARDANDO_CONFIRMACAO` como estado intermediário para setups que precisam de confirmação candle (atualmente não usado — reservado para Fase 2)
