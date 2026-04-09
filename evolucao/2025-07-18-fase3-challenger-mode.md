# Fase 3 — Challenger Mode (Score Adjustment + Counterfactual Log)

**Data:** 2025-07-18  
**Objetivo:** Implementar infraestrutura de ajuste de score com modelo ML, com log contrafactual e sem impacto em execução enquanto modelo estiver em status SHADOW.

---

## Arquivos impactados

| Arquivo | Tipo | Mudança |
|---|---|---|
| `ghost/config/settings.py` | modificado | `CHALLENGER_K = 0.2`, `CHALLENGER_LOG_SCHEMA_VERSION = 1` |
| `ghost/ml/challenger_adjuster.py` | **criado** | `ChallengerAdjuster`, `ChallengerResult` |
| `ghost/persistence/metrics.py` | modificado | tabela `challenger_log`, `record_challenger_log()`, `get_challenger_log_for_analysis()` |
| `ghost/core/engine.py` | modificado | campo `challenger_adjuster`, método `_try_record_challenger_log()`, hook em `_execute_candidate()` |
| `ghost/cli/runtime.py` | modificado | `ChallengerAdjuster(base_path=data_dir)` injetado no `TradingEngine` |
| `scripts/fase3_challenger_metrics.py` | **criado** | análise de ajuste, contrafactual, missed opportunities |

---

## Decisão técnica

### Fórmula implementada (centralizada em base_winrate)
```
adjustment   = model_probability - BASE_WIN_RATE   # BASE_WIN_RATE = 0.4722
adjusted     = opportunity_score * (1 + k * adjustment)  # k = 0.2
adjusted     = max(0.0, adjusted)
```

Com `k=0.2`:
- `model_prob = 0.7` → multiplier ≈ 1.045 (boost de 4.5%)
- `model_prob = 0.2` → multiplier ≈ 0.945 (redução de 5.5%)
- `model_prob = BASE_WIN_RATE` → multiplier = 1.0 (sem efeito)

### Ativação por status do modelo
| Status | `criteria_met` | `adjustment_active` | Efeito no score |
|---|---|---|---|
| SHADOW | qualquer | False | apenas log contrafactual |
| CHALLENGER | True | True | adjusted_score aplicado |
| CHALLENGER | False | False | apenas log contrafactual |
| CHAMPION | True | True | adjusted_score aplicado |

### Estado atual (2025-07-18)
- Modelo ativo: SHADOW (79bfc34f), `criteria_met=False`
- → `adjustment_active=False` para todas as decisões
- → todos os dados em `challenger_log` são contrafactuais
- → score de execução inalterado (idêntico à Fase 2)

---

## Arquitetura da tabela `challenger_log`

```sql
CREATE TABLE challenger_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    asset_class TEXT NOT NULL,
    model_version TEXT NOT NULL,
    model_probability REAL NOT NULL,
    original_score REAL NOT NULL,
    adjusted_score REAL NOT NULL,
    k_value REAL NOT NULL,
    adjustment_active INTEGER NOT NULL DEFAULT 0,
    decision_source TEXT NOT NULL,  -- "heuristic" | "model_assisted"
    logged_at TEXT NOT NULL
)
```

---

## Ponto de injeção no engine

1. `_execute_candidate()` chama `_try_record_shadow_prediction()` (Fase 1)
2. Em seguida chama `_try_record_challenger_log()` (Fase 3)
3. Ambos são silenciosos em caso de falha (exceto log WARNING)
4. `challenger_adjuster=None` → método retorna imediatamente sem overhead

---

## Alternativas descartadas

### A) Modificar ranking antes de `_apply_execution_budget`
Requereria snapshot de features antes de `_record_decision_event`, criando processamento duplo.  
→ Reservado para Fase 4 (Ponto 1 — Ranker).

### B) Sobrescrever `opportunity_score` no `PreparedSymbolCandidate`
Viola imutabilidade do dataclass e afeta ranking antes de validação estatística suficiente.  
→ Somente quando critérios de Fase 4 forem atingidos.

### C) Adicionar campos challenger diretamente em `shadow_predictions`
Criaria acoplamento entre Fase 1 e Fase 3. Schema migration complexo para dados existentes.  
→ Tabela separada `challenger_log` mantém isolamento por fase.

---

## Critérios para Fase 4 (Ranker ativo)

- `challenger_log` rodando por ≥ 2 semanas com `adjustment_active=True`
- Win-rate model-assisted ≥ win-rate heurística + 5%
- Sem drawdown adicional
- Spearman entre `adjusted_score` e WIN/LOSS > 0.15

---

## Resultado dos testes

**458/458 passando** (nenhuma regressão introduzida).  
Suite: `ghost/tests/ -q` em Python 3.12.2 / pytest 8.4.2.

---

## Próximos passos

1. Acumular dados em `challenger_log` (motor em execução)
2. Usar `scripts/fase3_challenger_metrics.py` para análise contrafactual semanal
3. Executar `scripts/fase2_run_promoter.py` quando ≥ 300 decisões rotuladas → pode promover para CHALLENGER
4. Quando modelo atingir CHALLENGER + `criteria_met=True` → `adjustment_active` passa para True automaticamente
5. Monitorar por 2 semanas com ajuste ativo → Fase 4 (Ranker)
