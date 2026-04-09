# Fase 4 — Camada de Dados Reproduzível

**Data:** 2026-04-05  
**Objetivo:** Implementar a camada de dados reproduzível para aprendizado offline supervisionado.

---

## O que foi implementado

### Novos tipos em `ghost/core/models.py`
- `DecisionLabel` (str, Enum): WIN, LOSS, BREAKEVEN, BLOQUEIO, OPORTUNIDADE_REJEITADA
- `DecisionFeatureSnapshot` (frozen dataclass): vetor de features capturado no instante exato da decisão, com `schema_version` para versionamento
- `LabeledDecision` (frozen dataclass): decisão com rótulo supervisionado e snapshot opcional anexado
- `CalibrationRunComparison` (frozen dataclass): comparativo entre duas rodadas históricas de calibração com delta de candidatos, dias e interseção de símbolos

### Novas constantes em `ghost/config/settings.py`
- `DECISION_FEATURE_SNAPSHOT_SCHEMA_VERSION = 1`
- `LABELED_DECISIONS_SCHEMA_VERSION = 1`
- `BREAKEVEN_PNL_THRESHOLD = 0.0001`

### Novas tabelas SQLite em `ghost/persistence/metrics.py`
- `decision_feature_snapshots`: vetor de features por decisão com índice em `decision_id`
- `labeled_decisions`: rótulo supervisionado por decisão (INSERT OR REPLACE)
- Versões registradas em `schema_version`

### Novos métodos em `SqliteMetricsRepository`
- `record_decision_feature_snapshot(snapshot)` → None
- `get_decision_feature_snapshot(decision_id)` → DecisionFeatureSnapshot | None
- `label_decision(decision_id, label, reason)` → None
- `list_labeled_decisions(label, symbol, limit)` → list[LabeledDecision] (com snapshot LEFT JOIN)
- `auto_label_decisions_from_trades(breakeven_threshold)` → int
  - Lógica: trade vinculado → WIN/LOSS/BREAKEVEN; sem trade + neutral → BLOQUEIO; sem trade + não-neutral → OPORTUNIDADE_REJEITADA; já rotulados são ignorados
- `export_dataset_jsonl(output_path, data_source)` → int (JSONL com campos canônicos + rótulo + snapshot)
- `compare_calibration_runs(run_id_a, run_id_b)` → CalibrationRunComparison | None

### Novo arquivo `ghost/persistence/dataset.py`
- `build_feature_snapshot(decision_id, cycle_id, ta, sd)` → DecisionFeatureSnapshot: fábrica stateless que extrai features de TechnicalAnalysis e SignalDecision
- `DatasetExporter`: interface de alto nível que compõe `capture_and_persist`, `label_all_from_trades` e `export_jsonl`

### Extensão em `ghost/core/engine.py`
- `MetricsRepositoryProtocol`: adicionado `record_decision_feature_snapshot`
- `InMemoryMetricsRepository`: campo `feature_snapshots: list[DecisionFeatureSnapshot]` + método
- `_record_decision_event`: adicionado parâmetro opcional `technical_analysis: TechnicalAnalysis | None = None`; quando fornecido, constrói e persiste snapshot automaticamente via `build_feature_snapshot`
- Todos os 3 call sites passam agora `technical_analysis`

---

## Arquivos impactados

| Arquivo | Tipo de alteração |
|---|---|
| `ghost/core/models.py` | 4 novos tipos (enum + 3 dataclasses) |
| `ghost/config/settings.py` | 3 novas constantes |
| `ghost/persistence/metrics.py` | 2 novas tabelas, 6 novos métodos, helper `_row_to_feature_snapshot` |
| `ghost/persistence/dataset.py` | novo arquivo (`build_feature_snapshot` + `DatasetExporter`) |
| `ghost/core/engine.py` | protocolo, InMemory, `_record_decision_event`, 3 call sites |
| `ghost/tests/test_fase4_reproducible_data.py` | novo arquivo: 79 testes |

---

## Resultado dos testes

- **313 testes passando** (234 anteriores + 79 novos)
- Zero regressões

---

## Decisões técnicas

### `build_feature_snapshot` em `dataset.py` vs. inline em `engine.py`
Optou-se por colocar a fábrica em `persistence/dataset.py` para centralizar toda a lógica de captura offline e evitar dependência de negócio no engine. O engine importa o módulo de persistence apenas via `build_feature_snapshot` (função stateless).

### `auto_label_decisions_from_trades` ignora já rotulados
Rótulos manuais são preservados. A auto-rotulação é idempotente — segura para reexecuções.

### Exportação JSONL vs. CSV
JSONL foi escolhido por suportar campos nested (snapshot, rationale) sem escaping problemático e ser padrão em pipelines de ML offline. CSV foi considerado mas descartado neste momento — pode ser adicionado como alias de exportação futuramente.

---

## Próximos passos sugeridos

- Integrar `DatasetExporter.export_jsonl` no CLI para exportação agendada
- Adicionar leitura de dataset JSONL para treinamento/fine-tuning
- Versionar `schema_version` do snapshot quando novos campos forem adicionados (migração incremental)
- Considerar rotulação retroativa de decisões históricas via CLI
