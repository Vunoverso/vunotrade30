# 2026-04-05 — Fase 3: Estratégias Mais Maduras por Ativo e por Classe

## Data
2026-04-05

## Objetivo
Evoluir de regras isoladas por ativo para pacotes de estratégia bem definidos por classe de ativo, com políticas sistemáticas de entrada, stop, take profit, reentrada, trailing e bloqueio.

## Arquivos Impactados

| Arquivo | Tipo de mudança |
|---|---|
| `ghost/core/models.py` | Adição de `AssetClass` (enum), `AssetClassStrategyProfile` (frozen dataclass), `StrategyMetrics` (mutable dataclass) |
| `ghost/config/settings.py` | 42 novas constantes para os 4 perfis de classe |
| `ghost/core/strategy_profiles.py` | **Novo arquivo** — 4 perfis + PADRAO + `classify_symbol` + `get_class_profile` |
| `ghost/core/specialized_strategy.py` | Adição de `StrategyPolicyEngine`; atualização de `SpecializedStrategyService` para integrar classe policy |
| `ghost/tests/test_fase3_strategy_profiles.py` | **Novo arquivo** — 62 testes de contrato |

## Decisão Arquitetural

### Camadas de especialização
O pipeline de estratégia agora tem duas camadas ordenadas:

1. **Camada de símbolo** (`SpecializedStrategyService._apply_*`): regras específicas por símbolo (XAUUSD, USDCAD, AUDUSD, crypto). Pode bloquear ou alterar o sinal.
2. **Camada de classe** (`StrategyPolicyEngine.apply_class_policy`): políticas sistemáticas por classe de ativo aplicadas sobre o resultado da camada de símbolo.

Se a camada de símbolo bloqueia (NEUTRAL), a camada de classe apenas enriquece os metadados sem re-avaliar. Se a camada de símbolo passa o sinal, a camada de classe aplica os filtros de entrada da classe.

### Classificação de ativos
`classify_symbol(symbol, asset_type, trend) -> AssetClass`:
- Símbolo em `METAIS_SYMBOLS` → `METAIS`
- `asset_type == CRYPTO` → `CRYPTO_MOMENTUM`
- `trend == "ranging"` → `FOREX_LATERAL`
- `asset_type == FOREX` → `FOREX_DIRECIONAL`
- else → `PADRAO`

## Os 4 Perfis de Classe

### FOREX_DIRECIONAL
- lot=1.0, sl=1.0, tp=1.25
- Bloqueia em RSI neutro (45–55)
- Não exige volume spike nem rejeição estrutural
- Reentrada: 1 permitida (0.80× lote)
- Confiança mínima: 62

### FOREX_LATERAL
- lot=0.75, sl=0.90, tp=1.10
- Exige rejeição estrutural (candle de reversão no nível)
- Sem bloco de RSI neutro
- Sem reentrada
- Confiança mínima: 58

### CRYPTO_MOMENTUM
- lot=0.50, sl=1.25, tp=1.80
- Exige volume spike OU whale
- Trailing ATR factor: 1.5
- Reentrada: 1 permitida (0.50× lote)
- Confiança mínima: 65

### METAIS
- lot=0.50, sl=1.15, tp=1.35
- Exige rejeição estrutural
- Bloqueia em RSI neutro (40–60)
- Sem reentrada
- Confiança mínima: 60

## Métricas por Estratégia e por Ativo
`StrategyMetrics(strategy_family, symbol)` acumula:
- `applied_count`: toda vez que `apply_class_policy` é chamado
- `blocked_count`: sinal bloqueado (seja upstream ou pela classe)
- `confirmed_count`: sinal confirmado pela classe

`StrategyPolicyEngine.get_metrics_snapshot()` expõe a lista por `(strategy_family, symbol)`.

## Resultado do Suite de Testes
- Antes da Fase 3: **172 testes** passando
- Após a Fase 3: **234 testes** passando (+62)
- Zero regressões

## Alternativas Não Adotadas

### Substituição total da lógica por símbolo
Opção: remover `_apply_xauusd`, `_apply_usdcad`, etc. e deixar apenas a camada de classe.
Motivo de não adoção: as regras por símbolo têm condições mais específicas (XAUUSD com RSI extremo, USDCAD com pressão de breakout) que superam o que a classe genérica captura. Ficou como primeira camada.

### Perfis mutáveis (sobrescrita em runtime)
Opção: perfis como dicts mutáveis para permitir ajuste dinâmico.
Motivo de não adoção: perfis frozen garantem auditabilidade; ajuste dinâmico pertence à Fase 5 (calibração offline com governança).

## Próximos Passos
- Fase 4: Camada de dados reproduzível (trilha de decisões, features por decisão, rótulos limpos)
- Fase 5: Aprendizado offline com governança (treino, validação, promoção de modelo)
