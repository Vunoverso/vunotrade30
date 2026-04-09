# 2026-04-05 - prioridade 1 implementada: regime, confluência e rationale

## Objetivo

Implementar a Prioridade 1 do `vuno-trader30` dentro do pipeline único de decisão, adicionando classificação de regime, score composto de confluência e rationale humano sem criar um segundo motor concorrente.

## Arquivos impactados

- `vuno-trader30/ghost/config/settings.py`
- `vuno-trader30/ghost/core/models.py`
- `vuno-trader30/ghost/core/analysis.py`
- `vuno-trader30/ghost/core/signals.py`
- `vuno-trader30/ghost/tests/test_analysis.py`
- `vuno-trader30/ghost/tests/test_signals.py`

## Decisões tomadas

- A classificação de regime ficou dentro de `ghost/core/signals.py`, junto com o cálculo de confluência e o rationale, para preservar um único pipeline de decisão.
- Os inputs mínimos para regime e confluência foram adicionados a `TechnicalAnalysis` como campos opcionais e calculados em `ghost/core/analysis.py`.
- O fallback conservador foi implementado para dados ausentes: warning estruturado, exclusão proporcional do componente e neutralidade quando faltar mais da metade da base de leitura.
- Os thresholds de confluência e os limites de classificação de regime foram centralizados em `ghost/config/settings.py`.
- O `SignalDecision.metadata` passou a ser preenchido sistematicamente com `regime`, `raw_score`, `score_components`, `weights_used` e `rationale_parts`.
- O comportamento em regime lateral foi mantido conservador, sem criar novo tipo de sinal.
- O bloqueio adaptativo e o bloqueio psicológico foram preservados e passaram a gerar rationale mais legível.

## Validação executada

- `pytest ghost/tests/test_analysis.py ghost/tests/test_signals.py ghost/tests/test_engine.py`
- `pytest ghost/tests`

Resultado final validado: `53 passed`.

## Riscos e observações

- Os thresholds e pesos iniciais ainda são conservadores e devem ser calibrados com backtest e operação demo antes de qualquer endurecimento para conta real.
- O pipeline ganhou capacidade explicativa e leitura de contexto, mas ainda não possui ranking multiativos; isso continua sendo escopo da Prioridade 2.
- Os campos adicionados em `TechnicalAnalysis` suportam o motor novo, mas ainda não constituem dataset de treino offline; essa trilha continua separada.

## Próximos passos

- Medir o comportamento do score por símbolo em backtests controlados para calibrar pesos e thresholds.
- Iniciar a trilha de dados com schema de eventos versionado, sem sobrecarregar as métricas-resumo existentes.
- Implementar ranking multiativos por ciclo como próxima evolução do runtime.