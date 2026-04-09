# 2026-04-05 - operação contextual, estratégias por ativo e IA opcional

## Objetivo

Evoluir o rewrite vuno-trader30 com bootstrap enxuto, validação opcional por live-orders na demo, Telegram contextual, estratégias especializadas por ativo, dashboard operacional 24/7 e IA externa fora do loop principal.

## Arquivos impactados

- vuno-trader30/_BOOTSTRAP_VUNO_TRADER.bat
- vuno-trader30/INICIAR_VUNO_TRADER.bat
- vuno-trader30/VALIDAR_ORDENS_DEMO_VUNO.bat
- vuno-trader30/README.md
- vuno-trader30/ghost/config/settings.py
- vuno-trader30/ghost/config/secrets.py
- vuno-trader30/ghost/core/engine.py
- vuno-trader30/ghost/core/execution.py
- vuno-trader30/ghost/core/specialized_strategy.py
- vuno-trader30/ghost/notifications/telegram.py
- vuno-trader30/ghost/notifications/formatter.py
- vuno-trader30/ghost/cli/dashboard.py
- vuno-trader30/ghost/cli/runtime.py
- vuno-trader30/ghost/cli/main.py
- vuno-trader30/ghost/ai/advisory.py
- vuno-trader30/ghost/tests/test_notifications.py
- vuno-trader30/ghost/tests/test_secrets.py
- vuno-trader30/ghost/tests/test_specialized_strategy.py
- vuno-trader30/ghost/tests/test_ai_advisory.py

## Decisões tomadas

- O bootstrap passou a pular reinstalação de dependências quando a `.venv` já está provisionada e o `pyproject.toml` não mudou.
- A validação com live-orders permaneceu opcional e explícita, via script dedicado ou `INICIAR_VUNO_TRADER.bat --live-demo`, preservando o caminho seguro como padrão.
- Telegram contextual foi implementado como evento separado com throttle, para explicar ausência de entradas, janela reduzida e modo cripto 24/7 sem gerar spam.
- Estratégias especializadas por ativo passaram a ajustar sinal ou bloquear entrada em XAUUSD, USDCAD, AUDUSD e cripto com perfis próprios de execução.
- O dashboard textual passou a mostrar modo operacional, resumo de mercado, cripto 24/7, próxima abertura Forex e últimas decisões por símbolo.
- A IA externa foi mantida fora do loop principal, acessível apenas pelo comando `ai-advice`, com suporte prático a `OPENAI_API_KEY` e `KIMI_API_KEY`.

## Riscos e observações

- A validação com live-orders na demo ainda depende de mercado aberto e de setup permitido pelo motor; em mercado fechado o fluxo valida o caminho sem necessariamente abrir ordem.
- O provedor SWE15 continua somente como espaço reservado; não há endpoint estável implementado nesta versão.
- As estratégias especializadas atuais são um primeiro recorte operacional e ainda podem ser refinadas com backtests dedicados por símbolo.

## Próximos passos

- Rodar a suíte de testes completa após a integração desses módulos.
- Executar `VALIDAR_ORDENS_DEMO_VUNO.bat` em janela de mercado aberta para confirmar o caminho de live-orders na conta demo.
- Refinar as estratégias especializadas com métricas por ativo e relatórios dedicados.