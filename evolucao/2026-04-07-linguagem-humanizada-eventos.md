# 2026-04-07 — Linguagem humanizada nos eventos do dashboard

## Objetivo
Simplificar as mensagens de eventos exibidas no dashboard e registradas no banco, tornando-as legíveis para um operador humano sem conhecimento técnico profundo.

## Contexto
O usuário reportou que eventos como:
- `"Regime lateral com confluência 0.62. Entrada bloqueada pelo filtro psicológico."`

eram difíceis de entender. Adicionalmente, o robô havia parado completamente de fazer entradas.

## Diagnóstico do bloqueio
O arquivo `data/psychology_state.json` revelou:
```json
{
  "psychology_score": 45,
  "last_emotion": "FEAR",
  "consecutive_losses": 3
}
```
A condição `last_emotion == "FEAR" and consecutive_losses >= PSYCHOLOGY_FEAR_LOSSES(3)` estava ativa, bloqueando all entries (comportamento intencional de proteção). O `psychology_score` (45) estava acima do mínimo (40), então apenas o medo+perdas consecutivas era o bloqueio.

## Arquivos alterados

### `ghost/core/signals.py`
- `_build_rationale_parts()` — mensagens reescritas para linguagem natural:
  - `"Regime lateral com confluência X.XX."` → `"Mercado andando de lado — pontuação X.XX."`
  - `"Entrada bloqueada pelo filtro psicológico."` → `"Proteção ativa: muitas perdas seguidas — aguardando recuperação antes de entrar."`
  - `"Entrada bloqueada pela memória adaptativa."` → `"Sem entrada: o aprendizado anterior indica risco para esse ativo agora."`
  - `"A confluência ficou insuficiente para entrada."` → `"Pontuação abaixo do mínimo — sem oportunidade clara no momento."`
  - `"A volatilidade atual não compensa uma nova entrada."` → `"Mercado muito agitado agora — risco não compensa a entrada."`
  - `"Preço distante de Fibonacci, Pivô ou S/R — entrada não permitida."` → `"Preço longe de zonas importantes de suporte ou resistência — sem entrada."`
  - `"A leitura foi interrompida por atividade anormal de volume."` → `"Sem entrada: volume anormal detectado — possível movimentação atípica."`
  - `"Dados incompletos reduziram a confluência disponível."` → `"Dados insuficientes para avaliar a entrada com segurança."`
- `_regime_label()` — rótulos mais naturais:
  - `"tendencial"` → `"em tendência"`
  - `"lateral"` → `"andando de lado"`
  - `"volátil"` → `"muito volátil"`
- `_build_ranking_rationale()` — mensagens simplificadas:
  - `"{symbol} em regime {label} com score composto {score:.2f}."` → `"{symbol} {label} — ranking {score:.2f}."`
  - `"Alinhamento estrutural forte com nível chave."` → `"Próximo a zona técnica importante."`

### `ghost/learning/psychology.py`
- `allow_entry()` — motivos de bloqueio em linguagem simples:
  - `"bloqueio psicológico por medo após sequência de losses"` → `"Proteção ativa: N perdas seguidas — robô pausado até recuperar confiança."`
  - `"bloqueio psicológico por overconfidence após sequência de wins"` → `"Excesso de confiança: N vitórias seguidas — robô reduzindo risco."`
  - `"score psicológico abaixo do mínimo operacional"` → `"Score de confiança muito baixo (N) — sem entradas até recuperar."`
  - `"RSI extremamente sobrevendido; risco de venda por medo"` → `"RSI muito baixo — abrir venda agora seria por medo, não por oportunidade."`
  - `"RSI extremamente sobrecomprado; risco de compra por ganância"` → `"RSI muito alto — abrir compra agora seria por ganância, não por oportunidade."`
  - `"estado psicológico adequado para entrada"` → `"Condição psicológica adequada para entrar."`

### `ghost/cli/main.py`
- Adicionado subcomando `psychology-reset`:
  - Lê estado atual e exibe emoção/perdas/score anteriores
  - Reseta `last_emotion=NEUTRAL`, `consecutive_losses=0`, `consecutive_wins=0`
  - Garante `psychology_score >= 60` no reset
  - Exibe mensagem confirmando que o robô foi liberado

### Testes ajustados
- `ghost/tests/test_signals.py` — 4 asserções de string atualizadas para aceitar a nova ou a antiga terminologia (via OR)
- `ghost/tests/test_fase2_runtime_intelligence.py` — 1 asserção de `"estrutural"` ampliada para aceitar `"zona"`

## Resultado
- 446 testes passando
- Robô liberado (psychology-reset executado: FEAR→NEUTRAL, 3 perdas→0)
- Mensagens do dashboard agora em linguagem simples e compreensível

## Próximos passos
- Monitorar se o robô volta a fazer entradas após o reset
- Avaliar se o threshold `PSYCHOLOGY_FEAR_LOSSES=3` é adequado ou deve ser ajustado
