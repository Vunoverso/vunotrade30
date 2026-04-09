# 2026-04-05 - roadmap de execucao para elevar inteligencia, autonomia e maturidade do vuno-trader30

## Objetivo

Definir um roadmap de execucao para trazer ao `vuno-trader30` as melhores qualidades observadas em `robotrademeta5` e `vunotrader`, sem perder o que hoje e o maior diferencial do projeto: runtime unico, arquitetura limpa, semantica clara, dados auditaveis e manutencao simples.

## Contexto

- A pasta `projeto` nao existe na estrutura ativa do `vuno-trader30`; este roadmap foi alinhado com o historico de `evolucao` e com o estado atual do codigo.
- O projeto ja possui base forte de runtime: pipeline unico de decisao, risco, sizing, execucao, memoria adaptativa, psicologia, ranking multiativos com budget e trilha de eventos versionada.
- O projeto ainda nao possui dois elementos fortes dos outros benchmarks:
  - a riqueza de inteligencia de runtime do `robotrademeta5`;
  - a maturidade de treino offline e promocao de modelos do `vunotrader`.

## Regra mestra

O projeto deve ficar mais inteligente, mais autonomo e mais forte sem criar um segundo cerebro.

Traducao pratica:

- a decisao final continua nascendo em um unico pipeline;
- qualquer modelo futuro entra como componente do pipeline, nunca como motor concorrente;
- dados servem para melhorar decisao, auditoria e calibracao, nao para inflar complexidade sem governanca;
- toda evolucao precisa manter semantica clara, logs explicaveis, schema versionado e testes.

## O que queremos absorver dos outros projetos

### Do robotrademeta5

- leitura de mercado mais rica em runtime;
- filtros de contexto e price action estrutural;
- scanner e priorizacao melhores;
- autonomia operacional mais forte;
- observabilidade mais rica por ciclo.

### Do vunotrader

- disciplina de dados;
- pipeline de features reproduzivel;
- treino offline serio;
- validacao temporal;
- promocao de modelo com criterio claro.

### O que nao vamos copiar

- dois motores de decisao concorrentes;
- conclusoes automaticas infladas sem separar fato, simulacao e hipotese;
- acoplamento desnecessario a backend externo para fazer o loop funcionar.

## Estado atual do projeto

O `vuno-trader30` ja tem:

- pipeline unico de decisao;
- confluencia, regime e rationale;
- memoria adaptativa e psicologia;
- estrategias por ativo;
- ranking multiativos com budget explicito;
- SQLite com eventos versionados, perfis calibrados e rodadas de calibracao;
- dashboard e relatorios tecnicos separados;
- suite de testes consistente.

Ou seja: a base certa ja existe. O roadmap daqui para frente nao e reconstruir o projeto; e aprofundar inteligencia, autonomia e qualidade de dados.

## Roadmap de execucao

## Camada transversal - Contratos, testes e limites desde o inicio

### Objetivo

Garantir que a inteligencia maior nao destrua a capacidade de manter o projeto enquanto ela esta sendo adicionada.

### Entregas

- contratos formais entre modulos principais;
- testes por camada:
  - analise;
  - sinais;
  - ranking;
  - persistencia;
  - relatorios;
- schema versionado com migracoes simples;
- docs curtas e objetivas por modulo;
- limite de complexidade por arquivo e por funcao;
- criterio de entrada e saida por fase.

### Regra obrigatoria

- esta camada comeca junto com a Fase 0 e acompanha todas as demais;
- nenhuma fase avanca sem contrato minimo, testes do trecho afetado e registro em `evolucao`;
- Fase 6 nao inicia sem esta camada ativa e validada.

### Resultado esperado

- o projeto cresce sem regressar a monolito nem acumular divida silenciosa.

## Fase 0 - Verdade operacional unica e modelagem canonica

### Objetivo

Parar de depender de relatorios "magicos" e consolidar uma unica fonte de verdade para o que e real, replay e hipotese a partir de um modelo canonico de dados operacionais.

### Entregas

- glosario operacional canonico para:
  - trade fechado;
  - operacao bruta;
  - ordem aberta;
  - ciclo;
  - decisao;
  - evento;
- schema canonico com relacao explicita entre decisao, ordem, execucao parcial, trade fechado e ciclo;
- invariantes de dominio:
  - um trade fechado nasce de uma ou mais ordens executadas;
  - um ciclo pode produzir zero ou mais decisoes;
  - PnL consolidado nunca e calculado diretamente de eventos ambiguos;
  - fato, replay e hipotese ficam separados no armazenamento e no relatorio;
- migracao ou adaptacao do schema atual para esse modelo sem perder rastreabilidade;
- consolidacao de PnL por sessao, por ativo e por classe de ativo em cima do schema canonico;
- comando de comparativo no `vuno-trader30` para juntar:
  - historico real importado;
  - replay comparavel no mesmo periodo;
  - diferenca por ativo;
  - bloco separado de fato, simulacao e hipotese.

### Criterio de saida

- nao existe ambiguidade entre trade, ordem, decisao e ciclo no codigo e na documentacao;
- o mesmo periodo gera comparativo reproduzivel entre real e replay;
- todo numero de PnL do relatorio consegue ser reconciliado com entidades canonicas persistidas.

### Resultado esperado

- toda analise futura passa a ser confiavel e repetivel;
- o projeto ganha relatorio forte sem virar marketing tecnico.

## Fase 1 - Autonomia observavel de runtime

### Objetivo

Dar ao runtime mais autonomia pratica sem misturar isso com inteligencia de leitura de mercado.

### Fronteira desta fase

- aqui entram memoria curta, cooldowns, gates e estado operacional;
- aqui nao entram price action estrutural, suporte ou resistencia, sinais extras de contexto ou desempate tecnico de ranking.

### Entregas

- memoria curta por simbolo e por setup dentro do ciclo;
- cooldowns mais inteligentes por ativo, setup e contexto;
- gates por sessao, liquidez minima operacional e estado do robo;
- maquina de estados explicita do robo:
  - observando -> aguardando_confirmacao, elegivel, pausado_por_contexto;
  - aguardando_confirmacao -> observando, elegivel, pausado_por_contexto;
  - elegivel -> observando, bloqueado_por_risco, bloqueado_por_budget, pausado_por_contexto;
  - bloqueado_por_risco -> observando, pausado_por_contexto;
  - bloqueado_por_budget -> observando, pausado_por_contexto;
  - pausado_por_contexto -> observando;
- politica de inconsistencias:
  - transicao invalida gera evento critico;
  - estado inconsistente entre ciclos regride para observando;
  - reincidencia de inconsistencia pausa elegibilidade ate reconciliacao.

### Resultado esperado

- o robo fica mais autonomo como legado, mas com trilha de decisao clara e sem decisoes ocultas.

## Fase 2 - Inteligencia de runtime mais forte

### Objetivo

Trazer a profundidade de leitura do `robotrademeta5` para dentro do pipeline atual sem contaminar a orquestracao da Fase 1.

### Fronteira desta fase

- aqui entram leitura de mercado, price action estrutural, features adicionais, score de contexto e desempate tecnico do ranking;
- aqui nao entram cooldowns, memoria de setup, transicoes de estado ou politicas de pause e resume.

### Entregas

- price action estrutural como componente de confluencia, nao como motor separado;
- contexto adicional de suporte, resistencia, teste multiplo, candle de rejeicao e confirmacao;
- criterio de desempate do ranking por:
  - liquidez;
  - risco;
  - regime;
  - performance recente por ativo;
- rationale mais forte para explicar porque um ativo ficou acima de outro no ranking;
- contrato funcional entre camadas:
  - `analysis` interpreta mercado e gera features e contexto;
  - `signals` transforma contexto em score, filtros e rationale;
  - `engine` apenas orquestra, aplica budget e prioriza.

### Regra obrigatoria

- tudo entra em `analysis`, `signals` e `engine` como continuidade do pipeline atual;
- nenhum modulo novo pode virar "decisor paralelo".

### Resultado esperado

- o runtime pensa melhor em tempo real sem perder semantica nem manutenibilidade.

## Fase 3 - Estrategias mais maduras por ativo e por classe

### Objetivo

Sair de regras isoladas por ativo e evoluir para pacotes de estrategia bem definidos.

### Entregas

- perfis por classe de ativo:
  - forex direcional;
  - forex lateral;
  - cripto momentum;
  - metais com tratamento proprio;
- politicas claras de:
  - entrada;
  - stop;
  - take profit;
  - reentrada;
  - trailing;
  - bloqueio;
- metricas por estrategia e por ativo.

### Resultado esperado

- o projeto deixa de ser apenas um runtime inteligente e vira um runtime com estrategia realmente configuravel e auditavel.

## Fase 4 - Camada de dados reproduzivel

### Objetivo

Criar uma trilha de dados forte o suficiente para aprendizado serio e manutencao simples.

### Pre-requisito

- Fase 0 concluida com schema canonico reconciliado.

### Entregas

- exportacao versionada dos eventos operacionais para dataset offline;
- rotulos limpos para:
  - win;
  - loss;
  - breakeven;
  - bloqueio;
  - oportunidade rejeitada;
- snapshots de features por decisao;
- relacao clara entre evento, decisao, ordem e trade fechado;
- comparativo historico entre rodadas de calibracao.

### Resultado esperado

- o projeto passa a usar dados de forma seria, sem misturar KPI operacional com dataset de treino.

## Fase 5 - Aprendizado offline com governanca

### Objetivo

Absorver a maturidade de ML do `vunotrader` sem jogar ML cru dentro do loop ao vivo.

### Entregas

- pipeline offline de features reproduziveis;
- treino supervisionado por familia de modelo;
- validacao temporal e walk-forward;
- registro de experimentos;
- registro formal de promocao com manifesto versionado de validacao;
- promocao de modelo em modo champion ou challenger;
- artefato versionado por simbolo ou por classe de ativo.

### Guardiao da fase

- o runtime so pode carregar artefato aprovado explicitamente em registro de promocao;
- o criterio inicial de promocao, revisavel com dados da Fase 4, passa a ser:
  - minimo de 6 meses de dados uteis ou 300 decisoes rotuladas por classe, o que for mais restritivo;
  - 3 janelas walk-forward consecutivas;
  - Sharpe out-of-sample nao pode cair mais de 10% versus o champion;
  - drawdown maximo nao pode piorar mais de 10% versus o champion;
  - passagem por modo shadow ou challenger antes de liberar filtro ativo;
- sem manifesto aprovado, o modelo fica proibido em runtime.

### Regra obrigatoria

- o modelo nao decide sozinho;
- ele entra como sinal auxiliar, score auxiliar ou filtro auxiliar dentro do pipeline unico.

### Resultado esperado

- o projeto fica mais inteligente com dados reais, sem perder governanca.

## Fase 6 - Modo autonomo de producao controlada

### Objetivo

Fazer o robo parecer mais autonomo como o legado, mas de um jeito profissional.

### Pre-requisitos obrigatorios

- Fase 0 concluida e reconciliada;
- Fase 1 com maquina de estados validada;
- Fase 4 com relacao limpa entre evento, ordem e trade;
- camada transversal ativa com contratos e testes suficientes.

### Entregas

- politicas automaticas de pause e resume por contexto;
- orcamento por sessao, por ativo e por classe;
- limite de exposicao por correlacao;
- observacao de deterioracao de performance por ativo;
- fallback operacional claro quando:
  - MT5 falha;
  - Telegram falha;
  - IA externa falha;
  - feed fica inconsistente.

### Resultado esperado

- autonomia real, com seguranca e comportamento previsivel.

## Ordem recomendada de execucao

### Bloco 0 - fundacao imediata

- Camada transversal
- Fase 0

### Bloco 1 - runtime controlado

- Fase 1
- completar desempate tecnico da Fase 2

### Bloco 2 - inteligencia e estrategia

- restante da Fase 2
- Fase 3

### Bloco 3 - dados limpos e aprendizado

- Fase 4
- Fase 5

### Bloco 4 - autonomia de producao

- Fase 6

## Prioridade real

Se a meta for ficar mais forte rapido sem quebrar arquitetura, a prioridade correta e:

1. modelagem canonica e reconciliacao operacional;
2. comando comparativo serio em cima dessa modelagem;
3. gates, estados e autonomia observavel;
4. inteligencia de runtime com fronteira clara;
5. camada de dados reproduzivel;
6. ML offline com governanca;
7. autonomia de producao controlada.

## Definicao de sucesso

O roadmap so esta funcionando se o projeto terminar com estes criterios ao mesmo tempo:

- 100% dos relatorios comparativos reconciliaveis com entidades canonicas persistidas;
- 100% das transicoes validas e invalidas da maquina de estados cobertas por teste;
- toda decisao executavel gera snapshot com ranking, rationale, budget e motivo de bloqueio quando houver;
- nenhum modelo entra em runtime sem manifesto versionado de promocao e sem atender aos criterios minimos da Fase 5;
- cobertura automatizada minima de 80% nos modulos novos ou fortemente alterados de `analysis`, `signals`, `engine`, `persistence` e `reports`;
- latencia de ciclo nao pode piorar mais de 20% sem justificativa registrada;
- arquivos novos ou amplamente refatorados do runtime central ficam com alvo de ate 400 linhas, e funcoes criticas com alvo de ate 60 linhas, salvo excecao justificada em `evolucao`.

## Riscos principais

- subestimar a modelagem canonica da Fase 0 e contaminar tudo abaixo dela;
- espalhar logica entre Fase 1 e Fase 2 e perder fronteira semantica;
- aceitar transicoes invalidas na maquina de estados e criar bug silencioso;
- promover modelo sem guardiao formal e sem manifesto de validacao;
- tentar autonomia de producao antes de contratos, testes e dados reconciliados.

## Proximo passo recomendado

O melhor proximo passo concreto e iniciar ao mesmo tempo a camada transversal e a Fase 0, com tres entregas imediatas:

1. glosario canonico de trade, ordem, decisao, evento e ciclo;
2. invariantes e relacao formal entre essas entidades no schema atual;
3. comando de comparativo serio como consequencia dessa base, nao como substituto dela.