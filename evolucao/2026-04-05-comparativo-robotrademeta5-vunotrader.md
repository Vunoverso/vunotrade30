# 2026-04-05 - comparativo técnico entre robotrademeta5, vunotrader e vuno-trader30

## Objetivo

Comparar a inteligência do robô, a estratégia de decisão e a maturidade operacional dos diretórios `robotrademeta5` e `vunotrader` contra o runtime atual do `vuno-trader30`.

## Escopo analisado

- `robotrademeta5/README.md`
- `robotrademeta5/projeto/planotrader.md`
- `robotrademeta5/evolucao/2026-03-30-diferenciacao-motor-explicavel.md`
- `robotrademeta5/evolucao/2026-03-31-autonomia-scanner-multiativos.md`
- `robotrademeta5/vuno_core/decision_engine.py`
- `robotrademeta5/vuno_core/trading_profiles.py`
- `robotrademeta5/vuno_core/cycle_collector.py`
- `robotrademeta5/backend/app/core/signal_engine.py`
- `robotrademeta5/scripts/mt5_cmd_bot.py`
- `vunotrader/README.md`
- `vunotrader/python/main_pipeline.py`
- `vunotrader/python/ml_model.py`
- `vunotrader/python/feature_engineering.py`
- `vunotrader/python/ia_assistente.py`
- `vunotrader/mql5/ML_Trading_EA.mq5`
- `vuno-trader30/ghost/core/engine.py`
- `vuno-trader30/ghost/core/signals.py`
- `vuno-trader30/ghost/core/specialized_strategy.py`
- `vuno-trader30/ghost/learning/adaptive.py`
- `vuno-trader30/ghost/learning/psychology.py`

## Leitura executiva

Hoje os três projetos sao fortes em camadas diferentes.

- `robotrademeta5` e o mais completo como produto de inteligencia operacional: junta motor explicavel, filtros por regime, scanner multiativos, autonomia local, persistencia rica e trilha SaaS.
- `vunotrader` e o mais forte como pipeline de ciencia de dados aplicado a trading: engenharia de features ampla, varios modelos, validacao e exportacao ONNX para execucao no EA.
- `vuno-trader30` e o mais forte como runtime limpo, seguro e testavel: loop modular, bloqueios explicitos, memoria adaptativa, psicologia operacional e estrategias especializadas sem acoplar o motor a uma plataforma grande.

Em outras palavras: `robotrademeta5` ganha em abrangencia do cerebro, `vunotrader` ganha em maturidade de treino offline, e `vuno-trader30` ganha em disciplina de execucao.

## Risco central

O maior risco identificado nao e tecnico isolado. E arquitetural.

O `robotrademeta5` e poderoso porque acumulou inteligencia em mais de um ponto do sistema, mas esse mesmo desenho criou o principal risco de evolucao: divergencia entre motores que deveriam representar a mesma decisao. Se o `vuno-trader30` absorver ideias dele sem definir com rigor onde cada responsabilidade vive, o projeto perde exatamente o atributo que hoje o diferencia melhor: um runtime unico, previsivel, auditavel e testavel.

Isso muda a leitura do comparativo.

- O objetivo nao deve ser copiar motores.
- O objetivo deve ser enriquecer o unico pipeline de decisao do `vuno-trader30`.
- Tudo o que entrar no runtime precisa entrar como etapa do pipeline atual, e nao como segundo cerebro concorrente.

## 1. robotrademeta5

### Inteligencia

O `robotrademeta5` nao tem um unico motor. Ele opera com duas linhas de inteligencia que se complementam.

- No backend, `backend/app/core/signal_engine.py` implementa um motor explicavel por score, combinando RSI, MACD, EMAs, Bollinger, estocastico, ADX, volume e price action estrutural. Os pesos mudam por regime de mercado e o racional final sai em linguagem humana.
- No core local, `vuno_core/decision_engine.py` implementa um motor ensemble com RandomForest + GradientBoosting, com `confidence`, `risk`, `prob_buy`, `prob_sell`, `regime`, `feature_snapshot` e ajuste por win rate historico.
- Em `scripts/mt5_cmd_bot.py`, a decisao ainda passa por um scanner multiativos com memoria local por simbolo e timeframe, o que ajuda a escolher o melhor candidato do ciclo em vez de apenas reagir a uma lista fixa.

Isso faz o projeto parecer mais proximo de um "sistema de decisao em camadas" do que de um robô tradicional. Ele mistura heuristica explicavel, ML supervisionado e memoria operacional local.

### Estrategia

A estrategia do `robotrademeta5` e mais rica que a do `vuno-trader30` no ponto de entrada puro.

- Faz adaptacao por regime: tendencia, lateral e volatil.
- Repondera indicadores de acordo com esse regime.
- Usa price action estrutural para melhorar entrada, stop, take profit e smart exit.
- Tem perfis operacionais claros em `trading_profiles.py` para conservador, moderado e agressivo.
- Tem scanner e ranking de ativos por ciclo, o que melhora selecao de oportunidade.

Na pratica, ele pensa melhor o "onde operar agora" e o "por que operar agora".

### Pontos fortes

- Melhor equilibrio entre explicabilidade e sofisticacao da decisao.
- Melhor selecao de ativos e priorizacao por oportunidade.
- Observabilidade superior com `cycle_collector.py` e integracao com Supabase.
- Estrutura de produto mais alinhada a SaaS real com memoria, auditoria e portal.

### Fragilidades

- Ha duplicidade de inteligencia entre backend e motor local; isso aumenta risco de divergencia entre decisao cloud e decisao local.
- O projeto e naturalmente mais acoplado a backend, banco e stack web do que o `vuno-trader30`.
- E um sistema mais poderoso, mas tambem mais caro para manter, calibrar e governar.

## 2. vunotrader

### Inteligencia

O `vunotrader` e claramente o mais orientado a ML classico.

- `python/feature_engineering.py` constroi um conjunto amplo de indicadores e features com TA-Lib.
- `python/ml_model.py` suporta RandomForest, GradientBoosting, regressao logistica, SVM e rede neural, com scaling, cross-validation, tuning e exportacao ONNX.
- `python/main_pipeline.py` organiza o fluxo de coleta, engenharia, treino, exportacao e validacao.
- `mql5/ML_Trading_EA.mq5` usa o modelo exportado para inferencia no MT5 com filtros adicionais de spread, horario e risco.

Ou seja: a inteligencia principal esta no treino offline e nao no runtime Python.

### Estrategia

A estrategia do `vunotrader` depende mais da qualidade do dataset, das features e do modelo treinado do que de um motor simbolico explicavel em execucao.

- A camada Python e forte para experimentar modelos.
- A camada MQL5 e forte para executar o modelo no terminal.
- A camada de explicabilidade operacional e bem menor do que no `robotrademeta5`.
- `ia_assistente.py` tem valor de apoio e educacao, mas nao representa inteligencia operacional do robo.

Na pratica, ele e o mais promissor para pesquisa quantitativa, mas nao o mais maduro em governanca operacional em tempo real.

### Pontos fortes

- Melhor pipeline de treino entre os tres.
- Melhor capacidade de experimentar modelos e exportar para producao no EA.
- Boa separacao entre treino Python e execucao MQL5.

### Fragilidades

- Menos explicavel no momento da decisao operacional.
- Menos forte em memoria online, psicologia, auditoria rica e autonomia por contexto.
- Menos flexivel para bloquear ou reinterpretar sinais em runtime quando o mercado muda de forma rapida.

## 3. vuno-trader30

### Inteligencia

O `vuno-trader30` ainda nao tem a profundidade de ML dos outros dois, mas o desenho do runtime esta melhor resolvido.

- `ghost/core/signals.py` mantem a consolidacao de sinal simples, previsivel e desacoplada.
- `ghost/learning/adaptive.py` adiciona memoria de losses, bloqueio por padrao e inversao controlada de sinal por ativo ou assinatura tecnica.
- `ghost/learning/psychology.py` adiciona um eixo raro em robos: bloqueio por estado emocional simulado e score psicologico operacional.
- `ghost/core/specialized_strategy.py` permite especializacao por ativo sem contaminar o motor base.
- `ghost/core/engine.py` centraliza loop, trailing, status snapshot, metricas e filtros de risco com baixo acoplamento.

Aqui a inteligencia e menos estatistica e mais comportamental/operacional. Ele entende menos o mercado do que `robotrademeta5`, mas entende melhor as regras de seguranca e disciplina do proprio runtime.

### Estrategia

A estrategia atual do `vuno-trader30` e um hibrido de:

- sinal base direcional;
- memoria adaptativa;
- filtro psicologico;
- regra especializada por simbolo;
- bloqueios explicitos de operacao.

Isso gera um runtime forte para demo e para promocao controlada, mas ainda nao gera a mesma riqueza de confluencia, ranking de ativos e leitura de regime do `robotrademeta5`.

### Pontos fortes

- Melhor arquitetura de runtime entre os tres.
- Menor acoplamento e melhor testabilidade.
- Melhor clareza de responsabilidade entre sinal, risco, execucao, memoria e notificacao.
- Mais seguro para evoluir sem voltar ao monolito legado.

### Fragilidades

- Sinal base ainda simples demais frente ao benchmark.
- Nao possui pipeline de treino e promocao de modelo comparavel ao `vunotrader`.
- Nao possui scanner/ranking multiativos comparavel ao `robotrademeta5`.
- A inteligencia de mercado ainda depende mais de heuristica do que de confluencia estatistica forte.

## Comparativo direto

| Eixo | robotrademeta5 | vunotrader | vuno-trader30 |
|---|---|---|---|
| Motor de decisao | Hibrido: score explicavel + ensemble ML + regime + VPE | ML offline + inferencia ONNX no EA | Regras modulares + memoria adaptativa + psicologia + especializacao |
| Explicabilidade | Alta | Media/baixa | Media/alta |
| Treino offline | Medio | Alto | Baixo |
| Adaptacao online | Media/alta | Baixa | Media |
| Scanner multiativos | Alto | Baixo | Baixo |
| Seguranca operacional | Media | Media | Alta |
| Acoplamento arquitetural | Alto | Medio | Baixo |
| Maturidade SaaS | Alta | Baixa | Baixa |
| Facilidade de evolucao limpa | Media | Media | Alta |

## O que eles tem melhor do que o nosso

### robotrademeta5

- Regime de mercado mais explicito e melhor aproveitado na decisao.
- Confluencia tecnica superior no ponto de entrada.
- Scanner e ranking de ativos por ciclo.
- Observabilidade mais rica para auditoria e analise posterior.

### vunotrader

- Pipeline de treino e validacao muito mais maduro.
- Base mais pronta para A/B de modelos e promocao por performance.
- Caminho mais claro para usar modelos supervisionados reais no EA.

## O que o nosso tem melhor do que eles

- Runtime mais limpo e menos acoplado.
- Separacao melhor entre inteligencia, execucao e operacao.
- Menor risco de regressao arquitetural ao evoluir.
- Mais facil de testar, manter e endurecer para uso demo/real com disciplina.
- Psicologia operacional e adaptacao por losses estao mais integradas ao fluxo de execucao do que no `vunotrader`.

## Melhor caminho para evoluir o vuno-trader30

O melhor caminho nao e copiar nenhum dos dois projetos inteiro. E absorver apenas o que aumenta inteligencia sem destruir a arquitetura atual.

### Regra de absorcao

Do `robotrademeta5`, nao vale importar apenas o score. O ganho real vem do conjunto:

- classificacao de regime;
- reponderacao dos sinais por regime;
- score composto de confluencia;
- rationale humano coerente com a decisao.

Se entrar so o score, o runtime fica mais complexo sem ficar realmente mais inteligente. O bloco precisa entrar como uma unidade logica unica dentro de `ghost/core/signals.py`, preservando o pipeline atual.

### Trilha 1 - runtime

Essa trilha evolui a capacidade de decidir e selecionar melhor oportunidades sem acoplar o motor a backend, banco ou infraestrutura externa.

#### Etapa 1 - regime + confluencia + rationale

Trazer para `ghost/core/signals.py` um bloco de decisao inspirado no `signal_engine.py` do `robotrademeta5`, mas mantendo um unico pipeline:

- classificacao de regime;
- pesos diferentes por regime;
- score composto por RSI, MACD, EMA, volatilidade e volume;
- rationale humano melhor;
- metadados estruturados para auditoria.

Esse e o ganho de inteligencia com melhor relacao impacto/complexidade.

#### Etapa 2 - scanner e ranking multiativos

Hoje o `vuno-trader30` percorre simbolos. O proximo salto e ranquear simbolos por oportunidade do ciclo.

- score de oportunidade por simbolo;
- memoria curta por ativo;
- prioridade por contexto e performance recente;
- limite por correlacao no futuro.

Isso aproxima o runtime do que o `robotrademeta5` faz bem sem puxar toda a estrutura SaaS junto.

### Trilha 2 - dados

Essa trilha pode comecar agora, em paralelo, sem depender da conclusao da trilha de runtime.

O objetivo aqui nao e treinar modelo ainda. E preparar o terreno para que ML futuro seja confiavel.

#### Etapa 1 - saneamento de logs e rotulos

- padronizar campos de decisao, contexto, filtro, entrada e saida;
- garantir rotulos limpos para win, loss, breakeven e bloqueios;
- registrar rationale, regime, score e sinais intermediarios;
- versionar schema de metricas e eventos.

Observacao importante: o `vuno-trader30` ja possui `TradeMetric` e `CycleMetric`, mas eles hoje servem melhor para KPI operacional do que para dataset de treino. A trilha de dados nao deve sobrecarregar essas tabelas-resumo com responsabilidades de dataset bruto. O caminho correto e criar um schema de eventos mais rico e versionado, preservando o repositório atual para observabilidade da operacao.

#### Etapa 2 - dataset offline versionado

Depois de estabilizar os registros:

- dataset versionado;
- engenharia de features reproduzivel;
- treino offline;
- validacao temporal;
- promocao de modelo aprovada manualmente.

Sem isso, trazer a trilha de ML do `vunotrader` antes da hora so treinaria ruido com aparencia de sofisticacao.

### Restricao arquitetural obrigatoria

O erro a evitar e repetir o risco do `robotrademeta5`: dois motores com responsabilidades parecidas em lugares diferentes. No `vuno-trader30`, o runtime deve continuar com um unico pipeline de decisao e extensoes plugaveis. Regime, score, rationale, psicologia e estrategia especializada devem compor a mesma linha de decisao, com interfaces claras e sem um segundo cerebro concorrente.

## Conclusao

Se a pergunta for "qual projeto tem a inteligencia mais completa hoje?", a resposta e `robotrademeta5`.

Se a pergunta for "qual projeto tem a melhor base de ML e treino?", a resposta e `vunotrader`.

Se a pergunta for "qual projeto esta melhor posicionado para evoluir com seguranca sem virar bagunca?", a resposta e `vuno-trader30`.

Portanto, a melhor estrategia para o nosso runtime e:

1. importar a leitura de regime, reponderacao, confluencia e rationale do `robotrademeta5` para dentro de um unico pipeline;
2. iniciar desde ja a trilha de dados para que a disciplina de dataset e treino do `vunotrader` tenha base limpa quando chegar a hora;
3. manter a arquitetura modular e segura do `vuno-trader30` como coluna vertebral.

## Riscos e observacoes

- O `robotrademeta5` parece ter mais de um motor de decisao em producao; isso e poderoso, mas aumenta governanca e risco de divergencia.
- O `vunotrader` depende mais de maturidade de dados do que de governanca de runtime.
- O `vuno-trader30` ainda precisa enriquecer o sinal base para competir em inteligencia de mercado, mas nao precisa sacrificar a arquitetura para isso.
- A trilha de dados pode e deve começar antes do ML, desde que fique limitada a logging, schema e qualidade de rótulos.

## Proximos passos sugeridos

1. Implementar regime + score composto com rationale estruturado no `vuno-trader30`.
2. Estruturar desde ja logging e rotulagem para dataset futuro.
3. Implementar ranking multiativos por ciclo.
4. So depois avaliar ensemble supervisionado ou exportacao de modelo.