# 2026-04-05 - gap legado soul x vuno-trader30

## Objetivo

Registrar o gap funcional entre o legado GHOST/Soul e a reescrita vuno-trader30, separando o que já foi portado, o que ainda vale portar e o que deve permanecer descartado.

## Contexto

- O rewrite já está operacional em modo seguro com MT5 demo autenticado, Telegram validado, preflight real e loop contínuo controlado.
- O legado contém recursos mistos: parte virou base estável do rewrite, parte eram experimentos úteis ainda não portados e parte era acoplamento operacional indesejado.

## O que já foi portado com melhoria

- Engine modular com análise, sinais, risco, sizing, execução, trailing e persistência desacoplados.
- Adaptive learning com memória de losses, perfis por ativo e inversão de sinais para ativos problemáticos.
- Psicologia operacional persistente com bloqueio por medo/overconfidence.
- Preflight real de MT5 e Telegram com gates de segurança para conta real e feed mínimo.
- CLI com run, run-once, backtest, preflight-live, summary e dashboard.
- Notificações operacionais por Telegram para preflight, ordem e resumo de sessão.
- Persistência rastreável em SQLite e JSON.

## Gaps que ainda valem portar

### 1. Assistência externa de IA orientada a contexto

- O legado tinha módulos explícitos para Kimi e SWE-1.5, usados como apoio de análise e otimização.
- No rewrite existem apenas chaves opcionais em secrets; não existe serviço de IA plugado no runtime nem no engine.
- Se esse eixo for retomado, deve entrar como serviço opcional de validação/contexto, nunca como dependência obrigatória do loop principal.

### 2. Telegram contextual e anti-spam

- O legado tinha um canal mais explicativo: mercado fechado, baixa liquidez, ativo parado, ausência de setup e alternativas sugeridas.
- O rewrite notifica eventos operacionais, mas ainda não explica contexto de não execução de forma amigável e recorrente.
- Vale portar como camada de observabilidade/comunicação, sem reintroduzir prints e sem acoplar decisão ao notificador.

### 3. Estratégias especializadas por ativo problemático

- O legado tinha tratamento dedicado para XAUUSD, USDCAD, AUDUSD e BTCUSD com estratégias específicas por perfil de perda.
- O rewrite atualmente resolve isso por perfil adaptativo simples, principalmente invertendo sinal e reduzindo lote.
- O próximo ganho real de qualidade é transformar esses ativos em estratégias especializadas selecionáveis por símbolo, em vez de depender só de inversão de sinal.

### 4. Operação 24/7 mais explícita para cripto

- O legado tratava explicitamente o modo Forex fechado com cripto ainda ativa, incluindo dashboard de espera e fluxo 24/7 claro.
- O rewrite já suporta símbolos cripto na configuração, mas o modo operacional atual foi validado principalmente no recorte Forex demo e ainda não expõe uma experiência 24/7 de monitoramento comparável ao legado.
- Vale portar a lógica de orquestração e status, mas com a arquitetura nova e sem console monolítico.

### 5. Dashboard mais rico para operação contínua

- O rewrite tem dashboard textual enxuto e correto para sessão, adaptive e psychology.
- O legado tinha dashboard de operação contínua com estado de mercado, reabertura Forex, cripto ativa e sensação de supervisão em tempo real.
- Vale evoluir o dashboard do rewrite para uma visão mais operacional, sem perder a simplicidade da CLI atual.

## Gaps que não valem portar como estão

- Prompts interativos no loop principal.
- Uso de input para ativar módulos durante a execução.
- Prints massivos e dashboard acoplado ao motor principal.
- Martingale como padrão operacional; o próprio legado documenta instabilidade e hoje ele deve continuar fora do caminho principal.
- Misturar debugging/programação automática dentro do runtime do trader.

## Priorização recomendada

1. Telegram contextual e anti-spam.
2. Estratégias especializadas por ativo problemático.
3. Dashboard operacional mais rico.
4. Fluxo 24/7 explícito para cripto e finais de semana.
5. IA externa opcional para contexto/validação/offline optimization.

## Arquivos de referência

- Legado central: ai_trader_agent_GHOST_v3.py
- IA externa legado: GHOST_KIMI_AI.py, GHOST_SWE15_AI.py
- Telegram contextual legado: GHOST_TELEGRAM_INTELLIGENTE.py
- Estratégias por ativo com loss: GHOST_STRATEGY_LOSS_ASSETS.py
- Rewrite atual: vuno-trader30/ghost/cli/runtime.py, vuno-trader30/ghost/cli/preflight.py, vuno-trader30/ghost/cli/dashboard.py, vuno-trader30/ghost/learning/adaptive.py

## Decisão

- O vuno-trader30 já substitui o legado no núcleo operacional seguro.
- O que falta agora não é refazer o motor, e sim recuperar recursos de produto e observabilidade que no legado eram úteis, porém estavam acoplados de forma ruim.
- O melhor caminho é portar apenas o valor de negócio desses módulos, e não copiar a implementação legada.

## Próximos passos

- Implementar um serviço de notificações contextuais desacoplado do engine.
- Introduzir seletor de estratégia por símbolo para ativos problemáticos.
- Evoluir o dashboard textual para exibir estado operacional de mercado e sessão 24/7.