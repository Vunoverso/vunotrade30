# CONTEXTO
Você está trabalhando no runtime `vuno-trader30`, um robô trader em Python conectado
ao MetaTrader 5. A arquitetura é modular com pipeline único de decisão. Esse runtime
é o mais limpo dos três projetos existentes e precisa continuar assim após essa tarefa.

# LEITURA OBRIGATÓRIA ANTES DE QUALQUER EDIÇÃO
Leia esses arquivos nessa ordem. Não comece a editar antes de terminar a leitura.

1. `vuno-trader30/evolucao/2026-04-05-vuno-trader30-rewrite-base.md`
2. `vuno-trader30/evolucao/2026-04-05-operacao-contextual-e-ai.md`
3. `vuno-trader30/evolucao/2026-04-05-comparativo-robotrademeta5-vunotrader.md`
4. `vuno-trader30/ghost/core/models.py`
5. `vuno-trader30/ghost/core/analysis.py`
6. `vuno-trader30/ghost/core/signals.py`
7. `vuno-trader30/ghost/tests/test_engine.py`

Após ler, declare em uma frase: "Entendi o pipeline atual. O sinal hoje passa por X, Y, Z."
Só então continue.

# OBJETIVO DESTA TAREFA
Enriquecer o pipeline de decisão com três adições que devem entrar como um bloco único
e coeso entre a análise técnica e a decisão base:

  [análise técnica]
       ↓
  [NOVO: regime + score de confluência + rationale]   ← esta tarefa
       ↓
  [decisão base]
       ↓
  [memória adaptativa]
       ↓
  [filtro psicológico]
       ↓
  [estratégia especializada]
       ↓
  [risco, sizing, execução]

As três adições são:
- Classificação de regime de mercado (tendencial / lateral / volátil).
- Score composto de confluência com pesos ajustados por regime.
- Rationale humano curto e coerente com o sinal final.

# RESTRIÇÃO ARQUITETURAL — NÃO NEGOCIÁVEL
Não crie um segundo motor de decisão.
Não crie módulo novo de decisão fora de `ghost/core/signals.py`.
Não crie backend, banco ou worker paralelo.
Não replique o padrão do `robotrademeta5` de ter dois cérebros concorrentes.

Se perceber que a implementação está criando uma segunda linha de decisão,
pare, reporte o problema e aguarde instrução antes de continuar.

# CONTRATO DE ENTREGA

## ghost/core/analysis.py
Adicione somente os dados mínimos para suportar regime e score.
Indicadores aceitos para adicionar (não obrigatório incluir todos):
  - distância entre EMAs curta e longa (em ATR);
  - ATR percentual sobre o preço atual;
  - volume ratio: volume atual / média de volume dos últimos N candles;
  - momentum curto: retorno percentual dos últimos M candles;
  - slope da EMA longa (direção de tendência).

Cada campo novo em `TechnicalAnalysis` ou em `metadata` deve ter:
  - nome descritivo em snake_case;
  - tipo declarado;
  - docstring de uma linha explicando o que representa.

Não transforme esse módulo num clone do `signal_engine.py` do `robotrademeta5`.
Se precisar de um dado que não está na lista acima, declare o campo, explique
o motivo e aguarde aprovação antes de implementar.

## ghost/core/signals.py
Implemente uma função `classify_regime(analysis) -> MarketRegime` retornando
um Enum com pelo menos três estados: TRENDING, RANGING, VOLATILE.

Implemente uma função `compute_confluence_score(analysis, regime) -> ConfluenceScore`
retornando um dataclass com:
  - `total: float` — score final normalizado entre 0.0 e 1.0;
  - `components: dict[str, float]` — contribuição de cada indicador;
  - `weights_used: dict[str, float]` — pesos aplicados para o regime atual.

Implemente uma função `build_rationale(signal, regime, score, blocks) -> str`
gerando uma frase curta e coerente. Regras da frase:
  - Mencione o regime.
  - Mencione o score ou os dois principais componentes.
  - Se o sinal for NEUTRAL por baixa confluência, explique.
  - Se houver bloqueio adaptativo ou psicológico, mencione.
  - Máximo 2 frases. Sem jargão técnico interno de código.

Substitua a lógica de decisão base atual por:
  - se regime TRENDING e score acima de threshold_trending → sinal direcional;
  - se regime RANGING e score acima de threshold_ranging → NEUTRAL por padrão ou sinal direcional conservador usando apenas os tipos de sinal já existentes;
  - se regime VOLATILE → NEUTRAL por padrão, exceto score muito alto;
  - thresholds devem ser constantes nomeadas em `ghost/config/settings.py`.

Não crie novo tipo de sinal para representar "redução". Se houver comportamento mais conservador,
isso deve acontecer por threshold, confidence e rationale, não por um segundo vocabulário de decisão.

## ghost/core/models.py
Adicione ao `SignalDecision.metadata` as seguintes chaves obrigatórias:
  - `regime: str` — nome do regime classificado;
  - `raw_score: float` — score total antes de qualquer bloqueio;
  - `score_components: dict[str, float]` — contribuição por indicador;
  - `weights_used: dict[str, float]` — pesos do regime;
  - `rationale_parts: list[str]` — partes brutas antes de montar o rationale.

Se `SignalDecision` for um dataclass ou Pydantic model, adicione com valor padrão
para não quebrar código existente que não popula metadata.

## ghost/config/settings.py
Adicione as constantes de threshold:
  - `CONFLUENCE_THRESHOLD_TRENDING: float`
  - `CONFLUENCE_THRESHOLD_RANGING: float`
  - `CONFLUENCE_THRESHOLD_VOLATILE: float`

Com valores iniciais conservadores (sugestão: 0.60, 0.70, 0.80).

## ghost/tests/
Adicione testes cobrindo obrigatoriamente:

  1. regime TRENDING com score alto → sinal direcional com rationale não vazio;
  2. regime RANGING com score médio → NEUTRAL ou sinal reduzido com rationale explicando;
  3. regime VOLATILE → NEUTRAL por padrão;
  4. score alto mas bloqueio adaptativo ativo → sinal bloqueado, rationale menciona bloqueio;
  5. score alto mas bloqueio psicológico ativo → sinal bloqueado, rationale menciona bloqueio;
  6. `SignalDecision.metadata` sempre contém as cinco chaves obrigatórias;
  7. rationale nunca é vazio string ou None para nenhum dos casos acima.

Não use dados de mercado real nos testes. Use fixtures com valores fixos e determinísticos.

# COMPORTAMENTO DE FALLBACK
Se algum indicador necessário para o score não estiver disponível na análise:
  - Registre em log com nível WARNING: qual indicador, qual símbolo, qual ciclo.
  - Exclua esse componente do score e ajuste o denominador proporcionalmente.
  - Nunca retorne score None ou lance exceção por dado ausente.
  - Se mais de metade dos componentes estiver ausente, classifique regime como
    RANGING e score como 0.0 (caminho conservador).
  - Nesse fallback conservador, o rationale deve explicar que a confluência ficou insuficiente por dados incompletos.

# FLUXO DE TRABALHO OBRIGATÓRIO
Siga essa sequência. Não pule etapas.

  Passo 1 — Leia todos os arquivos listados acima.
  Passo 2 — Declare o que entendeu do pipeline atual (uma frase).
  Passo 3 — Liste os campos que vai adicionar em `analysis.py` e aguarde ok.
  Passo 4 — Implemente `analysis.py`. Rode os testes existentes. Mostre resultado.
  Passo 5 — Implemente `signals.py`. Rode os testes existentes. Mostre resultado.
  Passo 6 — Implemente `models.py` e `settings.py`.
  Passo 7 — Escreva e rode os novos testes. Todos devem passar.
  Passo 8 — Atualize a pasta `evolucao/` com registro contendo:
             objetivo, arquivos impactados, decisões tomadas, riscos e próximos passos.
  Passo 9 — Declare: "Pipeline preservado. Segundo motor: nenhum. Testes: OK."

# O QUE NÃO FAZER
- Não adicionar ML, modelo treinado ou inferência offline.
- Não adicionar scanner multiativos (essa é a Prioridade 2).
- Não adicionar banco externo ou Supabase.
- Não usar print() em nenhum arquivo de produção.
- Não editar lógica de execução de ordens.
- Não criar função com mais de 40 linhas sem propor divisão antes.
- Não deixar função pública sem docstring.
- Não assumir que um arquivo não mudou — releia antes de editar.

# SINAL DE ALERTA
Se em qualquer momento perceber que a implementação está criando:
  - um segundo lugar onde a decisão é tomada;
  - uma dependência nova de serviço externo;
  - um módulo que mistura análise com execução;

Pare. Escreva: "ALERTA ARQUITETURAL: [descreva o problema]" e aguarde instrução.
