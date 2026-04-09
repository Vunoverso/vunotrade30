# 2026-04-07 — Fase 1: Shadow Mode implementado

## Objetivo

Implementar o Shadow Mode do iatrade.md: o modelo ML observa cada decisão do engine
em paralelo, prediz probabilidade de WIN e persiste o resultado — sem jamais alterar
a decisão heurística original.

## Contexto anterior

- Fase 0 (leakage tests 12/12 pass) e Fase 0.5 (edge metrics, base_winrate=0.4722)
  concluídas em 2026-04-07.
- Engine em produção, acumulando decisões com decision_feature_snapshots.
- 61.446 decisões rotuladas via `auto_label_decisions_from_trades()`.

## Arquivos criados

### `ghost/ml/runtime_scorer.py`
- Classe `ShadowScorer(base_path, model_family, logger)`
- Método `predict(snapshot, asset_class) -> (prob, latency_ms)`
- Fallback incondicional: qualquer falha retorna `(BASE_WIN_RATE=0.4722, 0.0)`
- Sem dependências externas de ML — apenas stdlib + ghost internals
- Consulta `SqliteModelRegistry.get_champion()` para carregar modelo campeão
- Se não há campeão: retorna BASE_WIN_RATE (fase de cold start)

### `scripts/fase1_shadow_metrics.py`
- Calcula lift, Spearman e calibração das predições shadow vs rótulos reais
- WR empírico, prob média, lift Q1 superior, erro de calibração por decil
- Recomendação automática: aguardar dados / detectar edge / rodar promoter

## Arquivos modificados

### `ghost/config/settings.py`
- Adicionado `SHADOW_PREDICTIONS_SCHEMA_VERSION = 1`
- Adicionado `BASE_WIN_RATE = 0.4722` (constante oficial Fase 0.5)

### `ghost/persistence/metrics.py`
- Import de `SHADOW_PREDICTIONS_SCHEMA_VERSION`
- Nova tabela `shadow_predictions` criada em `_ensure_database_schema()`:
  `(id, decision_id, cycle_id, symbol, asset_class, model_version, model_family,
   model_probability, latency_ms, opportunity_score, signal, predicted_at)`
- Índices: `idx_shadow_predictions_decision`, `idx_shadow_predictions_symbol`
- Novo método `record_shadow_prediction(...)`: persiste predição
- Novo método `get_shadow_predictions_for_analysis(symbol, limit)`:
  retorna shadow + `actual_label` por LEFT JOIN com `labeled_decisions`

### `ghost/core/engine.py`
- Import de `ShadowScorer`
- `MetricsRepositoryProtocol`: adicionados `record_shadow_prediction()` e
  `get_decision_feature_snapshot()` ao contrato
- `InMemoryMetricsRepository`: implementações no-op dos novos métodos
- `TradingEngine`: campo `shadow_scorer: ShadowScorer | None = None`
- `_try_record_shadow_prediction(decision_id, candidate, cycle_id)`:
  método privado, nunca propaga exceção, busca snapshot e chama scorer
- `_execute_candidate()`: hook após `_record_decision_event()` →
  `self._try_record_shadow_prediction(decision_id, candidate, cycle_id)`

### `ghost/cli/runtime.py`
- Import de `ShadowScorer`
- `build_runtime_components()`: injeta `shadow_scorer=ShadowScorer(base_path=data_dir)`
  na construção do `TradingEngine`

## Testes

- 16/16 passando: `test_fase0_leakage.py` (12) + `test_engine.py` (4)
- Importação validada: `ShadowScorer`, `TradingEngine`, `SqliteMetricsRepository`
- Tabela `shadow_predictions` criada e confirmada no banco de dados

## Comportamento esperado ao reiniciar o engine

1. Engine inicia com `shadow_scorer=ShadowScorer(base_path=data/)`
2. Para cada decisão em `_execute_candidate()`, após gravar `decision_id`:
   - Busca `DecisionFeatureSnapshot` recém-gravado pelo `decision_id`
   - Chama `ShadowScorer.predict(snapshot, asset_class)`
   - Como não há modelo campeão ainda → retorna `(0.4722, latency_ms ~ 1ms)`
   - Persiste em `shadow_predictions` via `record_shadow_prediction()`
3. Ao executar `scripts/fase1_shadow_metrics.py`: mostra total de predições,
   distribuição e breakdown por símbolo

## Limitação conhecida: cold start

A tabela `shadow_predictions` ficará com `model_probability = 0.4722` (constante)
até que um modelo seja treinado e promovido via `promoter.py`. Isso é esperado.
O valor ainda é útil para verificar que o pipeline funciona e que a tabela acumula dados.

## Próximos passos

1. Acumular 300+ trades com decision_id linkado ao canonical_trades
2. Rodar `promoter.py` (já implementado) para treinar e promover WinRateBaselineModel
3. Após promoção: `shadow_scorer._score()` usará o modelo campeão real
4. Rodar `scripts/fase1_shadow_metrics.py` para verificar edge (Spearman > 0.05, lift > 1.1)
5. Se edge confirmado → Fase 2: usar probabilidade para ajustar opportunity_score (w=0.3)

## Riscos

- Engine em execução durante implementação: mudanças entram em efeito no próximo restart
- `get_decision_feature_snapshot()` pode retornar None se snapshot não foi gravado
  (ex: símbolo sem TechnicalAnalysis) → shadow scorer pulado silenciosamente
- `_try_record_shadow_prediction()` nunca propaga exceção → falha silent (intencional)
