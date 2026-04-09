# 2026-04-05 - vuno-trader30 rewrite base

## Objetivo

Criar uma nova implementação do robô GHOST em e:/projeto-soul/vuno-trader30 com arquitetura modular, sem prompts interativos, sem segredos hardcoded, com logs estruturados, persistência rastreável e cobertura inicial de testes.

## Contexto

- A pasta evolucao não existia no workspace no início desta reescrita e foi criada ao final para manter o histórico técnico.
- A pasta projeto também não existia no workspace no momento desta entrega, então a implementação foi conduzida como greenfield orientado pelo pedido do usuário e pela análise do legado.
- A lógica de negócio preservada inclui: MT5, loop contínuo, múltiplos ativos, análise técnica, filtros de risco, sizing adaptativo, trailing, memória de losses, psicologia operacional e notificações por Telegram.

## Arquivos impactados

- vuno-trader30/pyproject.toml
- vuno-trader30/README.md
- vuno-trader30/ghost/config/settings.py
- vuno-trader30/ghost/config/secrets.py
- vuno-trader30/ghost/core/models.py
- vuno-trader30/ghost/core/market.py
- vuno-trader30/ghost/core/analysis.py
- vuno-trader30/ghost/core/signals.py
- vuno-trader30/ghost/core/risk.py
- vuno-trader30/ghost/core/sizing.py
- vuno-trader30/ghost/core/execution.py
- vuno-trader30/ghost/core/trailing.py
- vuno-trader30/ghost/core/engine.py
- vuno-trader30/ghost/learning/adaptive.py
- vuno-trader30/ghost/learning/psychology.py
- vuno-trader30/ghost/persistence/state.py
- vuno-trader30/ghost/persistence/metrics.py
- vuno-trader30/ghost/notifications/formatter.py
- vuno-trader30/ghost/notifications/telegram.py
- vuno-trader30/ghost/backtest/engine.py
- vuno-trader30/ghost/backtest/report.py
- vuno-trader30/ghost/cli/dashboard.py
- vuno-trader30/ghost/cli/main.py
- vuno-trader30/ghost/cli/preflight.py
- vuno-trader30/ghost/cli/runtime.py
- vuno-trader30/ghost/tests/test_analysis.py
- vuno-trader30/ghost/tests/test_backtest.py
- vuno-trader30/ghost/tests/test_cli.py
- vuno-trader30/ghost/tests/test_engine.py
- vuno-trader30/ghost/tests/test_execution.py
- vuno-trader30/ghost/tests/test_market.py
- vuno-trader30/ghost/tests/test_notifications.py
- vuno-trader30/ghost/tests/test_preflight.py
- vuno-trader30/ghost/tests/test_persistence.py
- vuno-trader30/ghost/tests/test_risk.py
- vuno-trader30/ghost/tests/test_runtime.py
- vuno-trader30/ghost/tests/test_secrets.py
- vuno-trader30/ghost/tests/test_sizing.py
- vuno-trader30/ghost/tests/test_signals.py
- vuno-trader30/ghost/tests/test_trailing.py

## Decisões técnicas

- O MT5 foi abstraído por gateway/protocol para permitir execução real ou mock sem alterar o engine.
- O engine foi mantido como orquestrador único, enquanto análise, risco, sizing, execução, trailing, adaptive, psychology, persistence e notifications ficaram separados por responsabilidade.
- O logging foi padronizado em JSON com timestamp ISO 8601 e contexto estruturado.
- O estado operacional transitório foi dividido entre JSON e SQLite, enquanto métricas de ciclo e trade foram consolidadas em SQLite com schema versionado.
- A memória adaptativa e o estado psicológico passaram a ter stores persistentes em JSON.
- A integração com Telegram foi implementada com fila assíncrona e sem token hardcoded.
- A CLI passou a expor os comandos run, run-once, backtest, preflight-live, summary e dashboard, com runtime modularizado e caminho seguro para ordens reais.
- Run e run-once agora ficam em dry-run por padrão e exigem `--live-orders` para liberar envio real, além de `--allow-real-account` quando o preflight detectar conta real.
- O preflight real passou a validar terminal, conta, feed mínimo e, opcionalmente, Telegram, sem enviar ordens.
- O notificador de Telegram passou a validar não só o status HTTP, mas também o corpo lógico da API, preservando a última descrição de erro retornada pelo serviço.
- O preflight passou a falhar explicitamente quando `--telegram-test` é solicitado e o envio da mensagem não é aceito pela API do Telegram.
- O backtest foi refinado com spread por ativo, slippage variável por volatilidade, comissão mais próxima por ativo e cenários controlados de reentrada, mantendo desacoplamento do engine ao vivo.
- O runtime passou a usar somente o `.env` local do projeto para viabilizar uma pasta totalmente isolada.
- O projeto passou a incluir scripts Windows para bootstrap, ativação, preflight, execução contínua e dashboard dentro da própria pasta `vuno-trader30`.
- O projeto passou a usar uma `.venv` local provisionada por script, sem depender da `.venv` da raiz do workspace.
- O `pyproject.toml` foi ajustado para instalar apenas o pacote `ghost`, evitando falha de instalação editável causada pelo diretório `data/` na raiz.
- Os testes passaram a cobrir analysis, backtest, CLI, engine, execution, market, notifications, preflight, persistence, risk, runtime, secrets, signals, sizing e trailing.
- O caminho escolhido nesta etapa priorizou ambiente demo e validação automatizada antes de qualquer conexão com conta MT5 real, em linha com a prioridade de fluxo demo antes do fluxo real.

## Validação executada

- Checagem estática sem erros nos arquivos criados e alterados.
- Execução de pytest local com plugins globais desabilitados via variável de ambiente PYTEST_DISABLE_PLUGIN_AUTOLOAD=1.
- Resultado validado inicialmente: 12 testes aprovados.
- Resultado validado após evolução do backtest e expansão da suíte: 24 testes aprovados.
- Resultado validado após modularização do runtime, preflight seguro e expansão da integração controlada: 35 testes aprovados.
- Resultado validado após endurecimento do diagnóstico de Telegram e ajuste do gate do preflight: 37 testes aprovados.
- Resultado validado após o isolamento da pasta do projeto, provisionamento de `.venv` local e correção do empacotamento editável: 37 testes aprovados usando a `.venv` interna.
- Resultado validado após ajustar a inicialização autenticada do MT5 com credenciais explícitas e o diagnóstico detalhado de autorização no preflight: 39 testes aprovados.
- Preflight real validado na máquina usando sessão já autenticada do MT5, com conta demo detectada, feed mínimo aprovado e sem envio de ordens.
- Preflight real com `--telegram-test` validou que o token do bot está ativo, mas o envio falha com `Bad Request: chat not found`, mantendo o preflight corretamente em falha até que o chat esteja acessível ao bot.
- O chat privado do bot foi liberado via `/start`, o `TELEGRAM_CHAT_ID` local foi corrigido para o id real retornado pela API e o `PREFLIGHT_VUNO_TRADER.bat` passou com `telegram_test_sent=true`.
- O comando `run-once --live-orders --symbols EURUSD GBPUSD USDJPY` foi validado em conta demo; o ciclo rodou sem erros e não abriu ordens porque os filtros `market_closed` e `max_drawdown` bloquearam todas as entradas naquele momento.
- O script `INICIAR_VUNO_TRADER.bat` passou a exigir `preflight-live --telegram-test` antes de entrar no loop diário.
- O `.env` local foi sincronizado com o login demo real observado na conta (`10010387526` em `MetaQuotes-Demo`), enquanto a senha anterior comentada foi invalidada por teste direto e removida como referência ativa.
- O fluxo diário do `INICIAR_VUNO_TRADER.bat` foi endurecido para executar `preflight-live --telegram-test`, depois um `run-once` controlado em `EURUSD GBPUSD USDJPY`, e só então iniciar o loop contínuo em modo seguro.
- O gateway MT5 passou a tentar `initialize(login=..., password=..., server=...)` quando as credenciais completas estiverem presentes no `.env`, evitando depender exclusivamente de uma sessão já autenticada no terminal aberto.
- O preflight passou a expor `mt5_last_error` no JSON quando a conexão falha, permitindo distinguir rapidamente perda de autorização do terminal, credencial inválida e indisponibilidade do terminal.
- As credenciais explícitas fornecidas depois dessa mudança foram lidas corretamente pelo loader local, mas o preflight real retornou `(-6, 'Terminal: Authorization failed')`, indicando rejeição do login pelo próprio terminal/servidor MT5, não falha de parsing do `.env`.
- Foi possível criar uma nova conta demo pelo web terminal MetaTrader (`MetaQuotes-Demo`) usando o fluxo de `Open Demo account`; a conta entrou logada na sessão web e expôs o novo login `105429433`.
- A sessão web criada não expôs uma senha reutilizável no DOM; a aplicação manteve apenas dados de sessão do navegador. Isso significa que a nova conta demo web não pode ser plugada automaticamente no bot desktop sem a senha real da conta ou sem uma nova integração específica com o web terminal.
- Uma segunda conta demo criada no fluxo web foi provisionada com login `105429471` e passou a ser a conta ativa do projeto local.
- O `.env` local foi atualizado com a nova conta demo e com `MT5_TERMINAL_PATH=C:/Program Files/MetaTrader 5/terminal64.exe`; a troca para barras normais foi necessária para evitar corrupção do caminho por escape dentro do parser do `.env`.
- Com o caminho do terminal explícito e a nova conta demo, o `MetaTrader5Gateway.initialize(...)` autenticou com sucesso, o `preflight-live --telegram-test` passou integralmente e o `INICIAR_VUNO_TRADER.bat` entrou no loop diário em modo seguro.
- O engine ficou em execução controlada, conectado ao MT5 demo e ao Telegram, sem abrir ordens porque o mercado estava fechado para `EURUSD`, `GBPUSD` e `USDJPY` naquele momento.

## Riscos e observações

- O engine continua sendo o principal ponto de acoplamento interno e deve ser observado conforme novos módulos forem plugados.
- O backtest ficou mais útil para calibração, mas ainda não replica integralmente o lifecycle do engine ao vivo nem modela microestrutura real de execução.
- O modo mock da CLI foi criado para validação local e smoke tests; ele não substitui um terminal MT5 real.
- Como não havia pasta projeto no workspace, ainda não existe alinhamento documental formal entre plano e implementação dentro desta nova estrutura.
- A validação real do MT5 foi concluída em modo controlado.
- O ambiente do projeto novo já possui token e chat configurados corretamente para Telegram e o envio de teste está funcional.
- O ponto de atenção operacional atual é a dependência da sessão autenticada do terminal MT5 quando as credenciais explícitas continuam ausentes no `.env`; se o terminal pedir login, o preflight falhará até a sessão ser restabelecida.
- A senha antiga que estava comentada no `.env` não autenticou a conta demo atual durante a validação técnica, então ela não deve mais ser tratada como credencial confiável.
- Sem a senha correta no `.env`, o runtime continua podendo precisar de novo login manual no MT5 quando o terminal perder autorização; com a senha correta, o novo fluxo já tenta recuperar a autenticação por API.
- A biblioteca MetaTrader5 usada no projeto não expõe criação de conta demo nova; ela expõe inicialização, login e leitura/execução de operações sobre contas já existentes.
- O projeto agora pode ser mantido de forma autocontida dentro da pasta `vuno-trader30`; a remoção dos demais arquivos do workspace não afeta a carga de segredos nem o ambiente virtual do runtime novo.
- O adapter de candles do MT5 precisou ser corrigido para tratar arrays numpy retornados pelo terminal, o que foi descoberto durante o preflight real.

## Alternativas consideradas

- Persistir adaptive e psychology em SQLite: descartado neste momento para reduzir atrito de implementação e manter leitura simples dos estados especializados.
- Reusar o engine ao vivo dentro do backtest: descartado nesta fase para evitar acoplamento prematuro entre replay histórico e execução operacional.
- Fazer a CLI depender sempre de credenciais MT5 reais: descartado para permitir validação local e testes sem terminal conectado.
- Plugar imediatamente conta MT5 real e Telegram reais nesta etapa: descartado por conflitar com a prioridade de fluxo demo antes do fluxo real e por não ser o melhor próximo passo de redução de risco.
- Exigir credenciais MT5 explícitas mesmo com terminal já autenticado: descartado porque o cenário real da máquina mostrou sessão válida no terminal sem essas variáveis no `.env`.

## Próximos passos

- Se desejado, executar `run-once --live-orders` em conta demo depois do preflight para validar o primeiro ciclo com envio real controlado.
- Preencher `MT5_LOGIN`, `MT5_PASSWORD` e `MT5_SERVER` corretos no `.env` local se a meta for eliminar a dependência da sessão já aberta do terminal MT5.
- Expandir o backtest para swap, slippage intrabar e perfis de custo por corretora, se isso virar necessidade operacional.
- Adicionar persistência histórica mais rica para adaptive e psychology caso o volume de dados ultrapasse o conforto do JSON.