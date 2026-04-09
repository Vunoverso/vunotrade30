# 2025-07-18 — Fase 5: ML Avançado com LightGBM, Calibração e Ranker

## Objetivo

Implementar a Fase 5 do plano iatrade.md: evolução real do modelo de ML com LightGBM,
calibração de probabilidade, ranker por score blend e retreino automático.

## Arquivos criados

| Arquivo | Papel |
|---|---|
| `ghost/ml/lightgbm_model.py` | `LightGBMSignalModel` — substituto do WinRateBaselineModel quando lgbm disponível |
| `ghost/ml/calibrator.py` | `PlattCalibrator` + `IsotonicCalibrator` — pós-processamento de probabilidades |
| `ghost/ml/ranker.py` | `MLRanker` — reordena candidatos por blend_score antes do budget |
| `scripts/fase5_auto_retrain.py` | Retreino automático com walk-forward + promoção no registry |
| `scripts/fase5_ranker_metrics.py` | Análise de eficácia do ranker (rank flips, blend ativo, etc.) |

## Arquivos modificados

| Arquivo | Mudança |
|---|---|
| `ghost/config/settings.py` | `RANKER_LOG_SCHEMA_VERSION=1`, `LABELED_DECISIONS_SCHEMA_VERSION_V2=2`, `SCORE_BLEND_W=0.3`, `RANKER_MIN_CANDIDATES_FOR_ML=2` |
| `ghost/persistence/metrics.py` | Importa `RANKER_LOG_SCHEMA_VERSION`; cria tabela `ranker_log`; migra `pnl_atr` + `horizon_candles` em `labeled_decisions`; `record_ranker_log()` + `get_ranker_log_for_analysis()` |
| `ghost/core/engine.py` | Importa `MLRanker`, `RankerDecision`, `RANKER_MIN_CANDIDATES_FOR_ML`; `record_ranker_log()` no protocol e in-memory; campo `ranker: MLRanker | None`; substitui sort por `ranker.rank()`; método `_try_record_ranker_log()` |
| `ghost/cli/runtime.py` | Importa `MLRanker`; injeta `ranker=MLRanker(base_path=data_dir)` no TradingEngine |
| `pyproject.toml` | Adiciona `lightgbm>=4.0.0` e `scikit-learn>=1.3.0` às dependências |

## Decisões técnicas

### Ranker — Ponto 1 (prioridade alta)
- Reordena candidatos **antes** do `_apply_execution_budget`
- Rollback ativo (`_rollback_active=True`) ou `ranker=None` → heurística pura (nenhuma mudança)
- `RANKER_MIN_CANDIDATES_FOR_ML=2` para não ranquear quando há apenas 1 candidato
- Qualquer falha intern do ranker → fallback silencioso para sort heurístico

### Score Blend — Ponto 2
- Fórmula: `ml_score = (1 - 0.3) * opportunity_score + 0.3 * model_probability`
- `blend_active=False` quando modelo é apenas SHADOW (sem `criteria_met`) → w=0.0
- Garante que 70% do peso ainda seja heurístico para evitar divergência abrupta

### LightGBM
- Parâmetros conservadores: 100 estimators, learning_rate=0.05, max_depth=4, num_leaves=15
- Import opcional via try/except → `LIGHTGBM_AVAILABLE: bool`
- Serialização: booster via `lgb.train()` → bytes → base64 → `artifact_payload["booster_b64"]`

### Calibração
- `PlattCalibrator`: `LogisticRegression` 1-D sobre probabilidades brutas (mínimo 10 amostras)
- `IsotonicCalibrator`: `IsotonicRegression` (mínimo 30 amostras)
- Ambos com import opcional (`SKLEARN_AVAILABLE`) e fallback identidade

### Persistência de ranker_log
- Tabela `ranker_log` criada com migração idempotente
- Campos: `original_rank`, `ml_rank`, `opportunity_score`, `ml_score`, `model_probability`, `blend_active`
- Índices por `cycle_id` e `(symbol, logged_at)` para análise eficiente

### pnl_atr / horizon_candles
- Migração via `ALTER TABLE labeled_decisions ADD COLUMN` com try/except (SQLite não suporta IF NOT EXISTS)
- Colunas `NULL` por default — retrocompatíveis com dados existentes
- Preenchimento futuro via backfill ou rotuladores assíncronos

## Resultado dos testes

```
458 passed in 85.62s (0:01:25)
```

Todos os testes passam sem regressão.

## Alternativas consideradas e não adotadas

- **CalibratedClassifierCV do sklearn**: mais robusto mas requer wrapper sobre estimator externo.
  Descartado em favor de `LogisticRegression` manual (mais simples, sem acoplamento).
- **Score blend aplicado em `_execute_candidate`** (Ponto 2 alternativo): substituído por blend
  direto no `MLRanker.rank()`, evitando mudança de assinatura de métodos críticos.
- **pnl_atr como target primário**: adiado. Labeled_decisions hoje usa WIN/LOSS binário.
  pnl_atr será calculado em sessão futura quando `CanonicalTrade` for linkado ao `labeled_decision`.

## Próximos passos

- [ ] Coletar 300+ labeled_decisions (WIN/LOSS) via execução real ou backfill
- [ ] Executar `scripts/fase5_auto_retrain.py` para treinar primeiro LightGBMSignalModel real
- [ ] Monitorar `scripts/fase5_ranker_metrics.py` para validar eficácia de reordenação
- [ ] Implementar retreino periódico (cron/task scheduler)
- [ ] Calcular e preencher `pnl_atr` nas labeled_decisions via ATR do momento do trade
