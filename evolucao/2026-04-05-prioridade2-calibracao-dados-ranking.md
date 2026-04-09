# 2026-04-05 - prioridade 2 iniciada: calibracao por simbolo, trilha de dados e ranking multiativos

## Objetivo

Executar a próxima etapa do runtime sem quebrar o pipeline único de decisão: calibrar pesos e thresholds por símbolo com replay controlado, abrir uma trilha de dados versionada para decisões do engine e introduzir ranking multiativos por ciclo antes da execução.

## Contexto

- A pasta `projeto` continua ausente na estrutura ativa de `vuno-trader30`, então o alinhamento desta fase foi feito contra a documentação já registrada em `evolucao` e contra o estado atual do código.
- A prioridade desta etapa foi enriquecer o mesmo motor de decisão criado na Prioridade 1, sem reproduzir a divergência de dois motores separados observada como risco arquitetural na comparação com `robotrademeta5`.

## Arquivos impactados

- `vuno-trader30/ghost/config/settings.py`
- `vuno-trader30/ghost/core/models.py`
- `vuno-trader30/ghost/core/signals.py`
- `vuno-trader30/ghost/core/engine.py`
- `vuno-trader30/ghost/persistence/metrics.py`
- `vuno-trader30/ghost/backtest/calibration.py`
- `vuno-trader30/ghost/cli/main.py`
- `vuno-trader30/ghost/cli/dashboard.py`
- `vuno-trader30/ghost/tests/test_backtest.py`
- `vuno-trader30/ghost/tests/test_cli.py`
- `vuno-trader30/ghost/tests/test_engine.py`
- `vuno-trader30/ghost/tests/test_persistence.py`

## Decisoes tomadas

- A calibração por símbolo foi implementada como replay controlado em `ghost/backtest/calibration.py`, reutilizando a leitura técnica atual e persistindo apenas o perfil recomendado, não um segundo motor operacional.
- O schema de trilha de dados foi aberto dentro do SQLite já existente em `ghost/persistence/metrics.py`, com tabelas específicas para `runtime_events` e `confluence_profiles`, preservando o resumo de sessão já usado pelo dashboard.
- O histórico por rodada de calibração passou a ser persistido no mesmo SQLite em `calibration_runs`, armazenando `run_id`, parâmetros da rodada e o payload completo do relatório para auditoria futura.
- O engine passou para um fluxo em duas fases dentro do mesmo ciclo: analisar símbolos, ranquear oportunidades e só então tentar execução em ordem de prioridade.
- O ranking agora aplica orçamento explícito por ciclo antes da execução, com limite total, limite por símbolo e limite por classe de ativo, sempre dentro do mesmo engine.
- O `SignalDecision.metadata` passou a transportar `threshold_used`, `opportunity_score` e `profile_source`, permitindo auditoria do motivo da decisão sem duplicar lógica fora do pipeline.
- O perfil calibrado por símbolo é injetado em `TechnicalAnalysis.metadata` antes da consolidação do sinal, para que pesos e thresholds afetem a própria decisão e não apenas a telemetria.
- O calibrador deixou de usar apenas um pool pequeno e fixo de perfis; agora ele combina perfis-base com perfis adicionais por classe de ativo, ampliando a busca sem criar um motor paralelo de otimização.
- O dashboard textual foi ampliado para mostrar volume de eventos versionados, bloqueios por orçamento, rodadas de calibração e ranking do ciclo com status de budget.
- A CLI ganhou o comando `calibrate-confluence`, com opção de persistir o perfil recomendado no SQLite local e gerar relatório JSON versionável.
- Cada execução de `calibrate-confluence` agora também grava automaticamente a rodada histórica no SQLite, mesmo quando o operador decide não ativar imediatamente o perfil recomendado.
- Durante a implementação foi necessário corrigir resíduos de patch em `ghost/core/engine.py`; a validação final foi feita só depois de restaurar a integridade do fluxo de análise, trailing e registro de eventos.

## Alternativas consideradas

- Criar um motor de ranking separado do pipeline principal: descartado para evitar drift lógico entre decisão, explicação e execução.
- Salvar dataset bruto de candles dentro da mesma trilha de eventos: descartado nesta etapa para não inflar o SQLite operacional com granularidade ainda sem contrato de consumo.
- Calibrar pesos diretamente no loop ao vivo: descartado porque misturaria aprendizado e execução em tempo real sem trilha de validação controlada.
- Executar somente o primeiro colocado do ranking nesta fase: descartado por enquanto; o runtime atual ainda permite múltiplas execuções elegíveis, mas agora de forma ordenada por score de oportunidade.
- Criar uma base histórica separada só para calibração: descartado por enquanto para não abrir mais uma camada de persistência e manter a auditoria local concentrada no SQLite operacional.

## Validacao executada

- `pytest ghost/tests/test_persistence.py ghost/tests/test_engine.py ghost/tests/test_backtest.py ghost/tests/test_cli.py`
- `pytest ghost/tests`

Resultado validado na primeira entrega desta fase: `57 passed`.

Resultado final validado após ampliar o calibrador, persistir rodadas históricas e aplicar budget explícito no ranking: `59 passed`.

## Riscos e observacoes

- O calibrador agora cobre um conjunto maior de perfis e registra histórico por rodada, mas ainda faz busca heurística finita; ele não explora hiperparâmetros contínuos nem tuning adaptativo.
- A trilha de eventos é suficiente para auditoria operacional inicial, mas ainda não constitui um dataset offline completo para treino supervisionado ou analytics históricos mais pesados.
- O ranking multiativos agora tem orçamento explícito por ciclo, símbolo e classe de ativo, mas ainda não tem orçamento por sessão nem por regime de mercado.
- Como o motor agora depende de perfis calibrados opcionais, qualquer ajuste manual nesses perfis precisa continuar rastreado para não reabrir divergência entre backtest, telemetria e runtime.

## Proximos passos

- Expandir o calibrador para comparar famílias adicionais de perfis por regime e manter comparativos entre rodadas históricas.
- Definir contrato de exportação da trilha de eventos para analytics offline sem acoplar isso ao loop ao vivo.
- Evoluir o ranking com critérios de desempate por liquidez, risco e regime depois do budget explícito já estar estabilizado em demo.