# 2026-04-05 - comparativo separado entre projetos: robo, inteligencia, armazenamento, aprendizado e estrategias

## Objetivo

Responder duas perguntas de forma direta:

- o `vuno-trader30` ja tem hoje um relatorio do tipo legado, no estilo `real vs projecao ghost`;
- como `vuno-trader30`, `robotrademeta5` e `vunotrader` se comparam nos eixos de robo, inteligencia, armazenamento, aprendizado e estrategias.

## Resposta curta sobre o novo projeto

O `vuno-trader30` ainda nao tem um relatorio automatico igual ao legado no formato "resultado real + projecao forte + veredito pronto".

O que ele ja tem hoje:

- `summary` da sessao;
- `dashboard` textual com estado do ciclo;
- `backtest` com relatorio JSON;
- `calibrate-confluence` com relatorio de calibracao;
- historico de `runtime_events`, `confluence_profiles` e `calibration_runs` em SQLite.

O que ele ainda nao tem pronto como um unico comando:

- juntar historico real, replay comparavel, diferenca por ativo e conclusao consolidada em um unico relatorio automatico;
- separar automaticamente o que e fato, o que e simulacao e o que e hipotese.

Entao a resposta correta e:

- base para esse tipo de relatorio: sim;
- relatorio automatico igual ao legado: ainda nao.

## Escopo analisado

- `vuno-trader30/ghost/core/engine.py`
- `vuno-trader30/ghost/core/signals.py`
- `vuno-trader30/ghost/learning/adaptive.py`
- `vuno-trader30/ghost/learning/psychology.py`
- `vuno-trader30/ghost/persistence/metrics.py`
- `vuno-trader30/ghost/ai/advisory.py`
- `robotrademeta5/vuno_core/decision_engine.py`
- `robotrademeta5/vuno_core/cycle_collector.py`
- `robotrademeta5/backend/app/core/signal_engine.py`
- `vunotrader/python/main_pipeline.py`
- `vunotrader/python/ml_model.py`
- `vunotrader/python/ia_assistente.py`

## 1. Robo

### vuno-trader30

- E o robo mais limpo como runtime.
- Tem pipeline unico de decisao.
- O loop operacional e claro: analise, sinal, memoria, psicologia, estrategia especializada, risco, sizing, execucao.
- Agora ja tem ranking multiativos com budget explicito por ciclo.

### robotrademeta5

- E o robo mais amplo como produto.
- Tem scanner, cerebro explicavel, motor local, backend e trilha SaaS.
- Opera mais como ecossistema do que como runtime enxuto.

### vunotrader

- E menos um robo Python ao vivo e mais um pipeline de treino + execucao no EA.
- O Python prepara e treina; o MQL5 executa.

### Leitura pratica

- Melhor runtime operacional: `vuno-trader30`.
- Produto mais abrangente: `robotrademeta5`.
- Melhor ponte treino-offline para EA: `vunotrader`.

## 2. Inteligencia

### vuno-trader30

- Usa regime, confluencia, rationale, memoria adaptativa, psicologia e estrategia por ativo.
- Tem IA externa opcional, mas fora do loop principal.
- A inteligencia e mais disciplinada e auditavel.

### robotrademeta5

- E o mais rico em inteligencia de mercado hoje.
- Junta score explicavel, regime, price action, ensemble ML e scanner multiativos.
- Entende melhor contexto de entrada, mas com mais risco arquitetural de divergencia.

### vunotrader

- A inteligencia principal esta no treino de modelos.
- Tem engenharia de features, varios algoritmos e exportacao ONNX.
- E mais forte em ML do que em explicabilidade operacional ao vivo.

### Leitura pratica

- Inteligencia de runtime mais completa: `robotrademeta5`.
- Inteligencia de ML offline mais forte: `vunotrader`.
- Inteligencia mais segura e governavel: `vuno-trader30`.

## 3. Armazenamento

### vuno-trader30

- Usa SQLite e JSON local.
- Guarda metricas, eventos versionados, perfis calibrados e historico de rodadas de calibracao.
- E o mais simples de manter e auditar localmente.

### robotrademeta5

- Usa CSV local e pode mandar dados para Supabase.
- Tem estrutura mais forte para observabilidade e SaaS.
- E mais rico, mas tambem mais acoplado.

### vunotrader

- Usa pastas de `data`, `models` e `logs`.
- Guarda datasets, artefatos de modelo, scaler e ONNX.
- O armazenamento e orientado a treino e exportacao.

### Leitura pratica

- Melhor armazenamento local e enxuto: `vuno-trader30`.
- Melhor armazenamento para SaaS e telemetria ampla: `robotrademeta5`.
- Melhor armazenamento para artefatos de ML: `vunotrader`.

## 4. Como o sistema aprende

### vuno-trader30

- Aprende por memoria adaptativa, bloqueio de padroes ruins, psicologia operacional e calibracao por simbolo.
- Ja registra historico de calibracao por rodada.
- Ainda nao faz treino supervisionado automatico de modelo.

### robotrademeta5

- Aprende mais por ajuste de motor, memoria curta e leitura historica de performance.
- Tem mais inteligencia online do que trilha limpa de promocao de modelo.

### vunotrader

- Aprende por treino offline.
- Coleta dados, cria features, treina modelos, valida e exporta artefatos.
- E o mais forte quando a pergunta e "como treinar um cerebro estatistico".

### Leitura pratica

- Melhor aprendizado operacional online: `vuno-trader30` e `robotrademeta5`, com estilos diferentes.
- Melhor aprendizado supervisionado offline: `vunotrader`.

## 5. Estrategias

### vuno-trader30

- Tem estrategia base, filtros, memoria, psicologia, especializacao por ativo e ranking com budget.
- O foco esta em manter um unico pipeline de decisao.

### robotrademeta5

- Tem estrategia mais rica no ponto de entrada.
- Trabalha melhor regime, confluencia, price action e ranking de oportunidades.

### vunotrader

- A estrategia depende muito do modelo treinado e dos filtros do EA.
- E forte para experimentar abordagens, mas menos forte em explicacao online.

### Leitura pratica

- Estrategia mais sofisticada de entrada: `robotrademeta5`.
- Estrategia mais limpa e controlada para evoluir: `vuno-trader30`.
- Estrategia mais dependente de dataset e modelo: `vunotrader`.

## Comparativo direto

| Eixo | vuno-trader30 | robotrademeta5 | vunotrader |
|---|---|---|---|
| Robo | Runtime modular e seguro | Ecossistema mais amplo | Pipeline Python + EA |
| Inteligencia | Regime + confluencia + memoria + psicologia | Score explicavel + regime + ML + scanner | ML offline + inferencia ONNX |
| Armazenamento | SQLite + JSON + eventos versionados | CSV + Supabase + trilha SaaS | Data + logs + modelos + ONNX |
| Como aprende | Memoria, calibracao e ajuste operacional | Memoria e ajustes por performance | Treino offline com features e validacao |
| Estrategias | Unico pipeline com especializacao por ativo | Mais rico no ponto de entrada | Dependente do modelo treinado |

## Veredito simples

Se a pergunta for "qual parece mais impressionante num relatorio?", o legado e o `robotrademeta5` tendem a soar mais fortes.

Se a pergunta for "qual esta mais certo para crescer sem virar bagunca?", a resposta continua sendo `vuno-trader30`.

Se a pergunta for "qual ja tem um relatorio automatico daquele estilo magico do legado?", a resposta e: o `vuno-trader30` ainda nao tem esse relatorio pronto como produto final.

Mas ele ja tem a base melhor para gerar um relatorio mais serio:

- dados de sessao;
- eventos versionados;
- historico de calibracao;
- dashboard;
- backtest;
- relatorio de calibracao;
- trilha de decisao auditavel.

Ou seja: o projeto novo ainda nao tem o mesmo formato de relatorio do legado, mas tem uma base melhor para gerar um relatorio confiavel, menos magico e mais tecnico.

## Proximos passos sugeridos

1. Criar um comando especifico de comparativo no `vuno-trader30` que junte real, replay comparavel e diferenca por ativo.
2. Separar no relatorio final tres blocos: fato, simulacao e hipotese.
3. So depois adicionar recomendacoes automaticas, para nao repetir o problema de conclusoes infladas do legado.