# 2026-04-05 — Fase 2: Inteligência de Runtime Mais Forte

## Objetivo

Trazer profundidade de leitura de mercado para o pipeline sem criar um segundo motor de decisão — mantendo a fronteira semântica da Fase 1 intacta.

## Arquivos impactados

| Arquivo | Tipo de mudança |
|---------|----------------|
| `ghost/core/models.py` | + `StructuralContext`, `RankingContext`; + campo `structural_context` em `TechnicalAnalysis` |
| `ghost/config/settings.py` | + 8 constantes de contexto estrutural e ranking |
| `ghost/core/analysis.py` | + `calculate_structural_context`; atualizado `build_technical_analysis` |
| `ghost/core/signals.py` | + `structural_alignment` como 6º componente de confluência; + `compute_ranking_context`; atualizado `_build_signal_decision`, `_build_rationale_parts`, `_estimate_signal_confidence` |
| `ghost/core/engine.py` | `_analyze_symbol` usa `composite_rank_score`; `_serialize_ranking_decision` loga dimensões do ranking |
| `ghost/tests/test_fase2_runtime_intelligence.py` | 42 testes de contrato novos |

## Decisões tomadas

### StructuralContext
Dataclass frozen com 5 campos:
- `near_key_level`: preço dentro de `ATR * 0.5` de suporte ou resistência
- `rejection_signal`: padrão de rejeição (hammer, shooting_star, engulfing) presente no nível
- `confirmation_signal`: multi-teste com force >= 40 E preço próximo ao nível
- `level_test_count`: número de toques do multi-teste
- `proximity_score`: 0-1 normalizado pelo threshold de proximidade

Calculado em `analysis.py` e armazenado em `TechnicalAnalysis.structural_context`.

### structural_alignment como componente de confluência
Adicionado como 6º componente em `signals.py`.
Pesos por regime: TRENDING=0.15, RANGING=0.20, VOLATILE=0.10.
A função `_normalize_weights` cuida do ajuste proporcional dos pesos existentes.
Quando `structural_context is None`, o componente é simplesmente omitido do cálculo.

### RankingContext e compute_ranking_context
Desempate multidimensional explícito com 5 dimensões:
- `liquidity_score`: `clamp((volume_ratio - 0.8) / 1.2)`
- `risk_score`: `1.0 - clamp(atr_pct / 0.003)` — menor volatilidade = entrada mais segura
- `regime_score`: TRENDING=1.0, RANGING=0.65, VOLATILE=0.35
- `structural_score`: derivado de `_score_structural_alignment`
- `composite_rank_score`: média ponderada de opportunity_score (30%), liquidity (20%), risk (20%), regime (15%), structural (15%)

O `ranking_context` é serializado no metadata de `SignalDecision` quando sinal ≠ NEUTRAL.

### Engine: composite_rank_score substitui opportunity_score no sort
`_analyze_symbol` extrai `composite_rank_score` de `signal_decision.metadata["ranking_context"]` e o usa como `opportunity_score` no `PreparedSymbolCandidate`.
Fallback para `opportunity_score` original quando `ranking_context` está ausente.

### _serialize_ranking_decision com campos novos
Agora inclui: `composite_rank_score`, `liquidity_score`, `risk_score`, `structural_score`, `ranking_rationale`.

## Novas constantes em settings.py

```python
STRUCTURAL_CONTEXT_ATR_PROXIMITY_FACTOR = 0.5
STRUCTURAL_REJECTION_WICK_RATIO = 2.0
STRUCTURAL_CONFLUENCE_WEIGHT_TRENDING = 0.15
STRUCTURAL_CONFLUENCE_WEIGHT_RANGING = 0.20
STRUCTURAL_CONFLUENCE_WEIGHT_VOLATILE = 0.10

RANKING_OPPORTUNITY_WEIGHT = 0.30
RANKING_LIQUIDITY_WEIGHT = 0.20
RANKING_RISK_WEIGHT = 0.20
RANKING_REGIME_WEIGHT = 0.15
RANKING_STRUCTURAL_WEIGHT = 0.15
```

## Fronteiras mantidas

- Cooldowns, memória de setup, transições de estado e políticas de pause/resume são da Fase 1 e não foram tocados.
- `analysis` interpreta mercado e gera features.
- `signals` transforma contexto em score, filtros e rationale.
- `engine` apenas orquestra, aplica budget e prioriza — não decide por conta própria.

## Alternativas não adotadas

- **Supply/demand zones explícitas**: detectar zonas de acumulação/distribuição. Descartada agora por complexidade de serialização e risco de sobrecarga do pipeline. Pode entrar na Fase 3 como feature de estratégia por classe de ativo.
- **Volume profile (VWAP, POC)**: útil para intraday, mas exige candles mais granulares e aumentaria o número de candles carregados. Reservado para Fase 4 com camada de dados reproduzivel.
- **Performance recente por ativo via metrics_repository**: a dimensão de performance histórica do ativo foi omitida do `compute_ranking_context` nesta implementação porque o acesso ao `metrics_repository` está no `engine` e não em `signals`. Para manter o contrato `analysis → signals → engine`, um ciclo de leitura de métricas que já entra como contexto pré-calculado seria a forma correta. Reservado para Fase 3 / Fase 6.

## Resultado

- 172 testes passando (130 + 42 novos), zero regressões.
- Contrato `analysis → signals → engine` formalizado e verificável por testes.

## Próximos passos

- Fase 3: estratégias mais maduras por ativo e por classe (perfis forex direcional, forex lateral, cripto momentum, metais).
- Performance recente por ativo no ranking (entrada correta via contexto pré-calculado no engine).
