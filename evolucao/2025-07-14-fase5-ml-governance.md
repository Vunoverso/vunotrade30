# 2025-07-14 — Fase 5: Aprendizado offline com governança ML

## Objetivo

Implementar pipeline completo de aprendizado supervisionado offline com governança formal
de artefatos. A IA não decide sozinha: o modelo entra como sinal auxiliar, score auxiliar
ou filtro auxiliar dentro do pipeline único existente.

## Arquivos criados / modificados

| Arquivo | Status | Descrição |
|---|---|---|
| `ghost/core/models.py` | Modificado | 5 novos tipos: ModelArtifactStatus, ModelFamily, WalkForwardMetrics, ExperimentRecord, ModelPromotionManifest |
| `ghost/config/settings.py` | Modificado | 7 novas constantes de governança |
| `ghost/ml/__init__.py` | Criado | Marcador de pacote ML |
| `ghost/ml/baseline_model.py` | Criado | WinRateBaselineModel — histograma sem sklearn |
| `ghost/ml/walk_forward.py` | Criado | WalkForwardValidator, compute_sharpe, compute_max_drawdown |
| `ghost/ml/promoter.py` | Criado | build_experiment_and_promote — orquestrador do pipeline |
| `ghost/persistence/model_registry.py` | Criado | SqliteModelRegistry com guardião de runtime |
| `ghost/tests/test_fase5_ml_governance.py` | Criado | 75 testes novos |

## Decisões técnicas

### Modelo sem sklearn
Optou-se por WinRateBaselineModel baseado em histograma de win rate por segmento de
feature (RSI bucket × signal × trend × near_key_level). Razão: manter zero dependências
externas de ML, como nas fases anteriores. Alternativa considerada e descartada neste
momento: sklearn LogisticRegression (seria 1 dep nova com binário maior e serialização mais
complexa — válida para Fase 6 se o baseline não for suficiente).

### Walk-forward expansivo
Splits temporais expansivos (treino cresce a cada janela). Alternativa considerada:
blocos deslizantes de tamanho fixo (rolling window) — descartada porque ignora o
crescimento natural do dataset histórico. Pode ser revisitada em Fase 6 se o conjunto de
dados se tornar muito grande.

### Guardião no registry
A barreira de segurança está em SqliteModelRegistry.promote_model e promote_to_champion:
- Qualquer tentativa de promover status=CHAMPION com criteria_met=False → ValueError.
- can_load_in_runtime retorna True apenas para CHAMPION + criteria_met=True.
- Caminho: SHADOW → CHALLENGER (criteria_met=True) → CHAMPION (promoção humana explícita).

### Separação de banco de dados
model_registry.db é separado do metrics.db (Fase 4). Razão: concern de responsabilidade
diferente — métricas de runtime vs. artefatos de modelo versionados.

### Parâmetros overridável em build_experiment_and_promote
min_n_decisions e min_windows aceitam override para permitir testes com volume < 300.
Em produção, os defaults settings.py prevalecerão.

## Constantes de governança (settings.py)

```python
MODEL_PROMOTION_MIN_LABELED_DECISIONS = 300
MODEL_PROMOTION_MIN_WALK_FORWARD_WINDOWS = 3
MODEL_PROMOTION_MAX_SHARPE_DROP_PCT = 0.10
MODEL_PROMOTION_MAX_DRAWDOWN_WORSENING_PCT = 0.10
MODEL_REGISTRY_DB_NAME = "model_registry.db"
MODEL_REGISTRY_SCHEMA_VERSION = 1
EXPERIMENT_REGISTRY_SCHEMA_VERSION = 1
```

## Critérios de promoção

1. n_labeled_decisions >= 300 (mínimo de histórico)
2. n_walk_forward_windows >= 3 (validação temporal robusta)
3. Sharpe OOS médio >= champion_sharpe × (1 - 10%) — apenas quando campeão existe
4. Drawdown OOS médio <= champion_drawdown × (1 + 10%) — apenas quando campeão existe

## Resultado dos testes

- Fases 0–4: 313 testes
- Fase 5: +75 testes novos
- Total: **388 testes passando** (0 falhas)

## Próximos passos sugeridos

- Fase 6: Integrar can_load_in_runtime no pipeline de runtime para que o CHAMPION
  influencie o score de confiança de cada DecisionRecord (signal auxiliar, não principal).
- Eventual expansão: feature store persistente com snapshot versionado por schema_version.
- Eventual expansão: modelo LogisticRegression via sklearn se win rate baseline não
  conseguir discriminação suficiente nos dados reais.
- Dashboard: painel de modelos ML com status de cada (asset_class, model_family).

## Riscos

- O baseline pode ter baixa discriminação em assets com pouca variedade de regime.
- A separação CHALLENGER → CHAMPION requer ação humana explícita; se nenhum operador
  promover manualmente, o modelo fica congelado como CHALLENGER para sempre.
  Considerar auto-promoção com flag de configuração em versão futura.
