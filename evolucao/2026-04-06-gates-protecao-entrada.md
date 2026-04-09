# 2026-04-06 — Gates de proteção na entrada: sessão, spread, distância a S/R, posição duplicada

## Contexto

Análise pós-operação de 2026-04-06 revelou 3 problemas concretos que causaram -$709 em perdas evitáveis:

1. **NZDUSD sessão asiática (-$103)**: 5 operações perdedoras seguidas entre 00h-03h BRT. Todos fechados por `GHOST_CLOSE_supp` em minutos. Spread alto + volume mínimo.
2. **USDCAD entradas coladas no suporte (-$126)**: Pattern `GHOST_USDCADBREA` disparou 5x, todas fechadas em 16-17 segundos pelo `GHOST_CLOSE_supp`. O suporte já estava no preço de entrada.
3. **EURUSD entradas duplicadas (-$480)**: 1.2 lotes × 2 com 2-3 segundos de diferença no mesmo setup. Ambos stops bateram → -$240 × 2.

## Alterações realizadas

### 1. Filtro de sessão por símbolo (novo gate)

**Arquivo**: `ghost/config/settings.py`
- Nova constante `SESSION_BLOCKED_SYMBOLS` — mapa de símbolo → janela UTC bloqueada
- NZDUSD bloqueado 03h-09h UTC (00h-06h BRT) — sessão asiática sem liquidez
- AUDUSD bloqueado 03h-07h UTC (00h-04h BRT) — pré-Sydney

**Arquivo**: `ghost/core/risk.py`
- Nova função `is_symbol_session_blocked(symbol, now)` → checa se UTC hour está na janela bloqueada
- Integrada em `should_allow_entry()` antes dos demais gates

**Arquivo**: `ghost/core/models.py`
- Novo `RiskFilterType.SESSION_BLOCKED`

### 2. Filtro de spread máximo (novo gate)

**Arquivo**: `ghost/core/risk.py`
- Nova função `is_spread_too_high(technical_analysis, max_spread_pips)` 
- Converte spread absoluto para pips (JPY = /0.01, demais = /0.0001)
- Compara com `MAX_SPREAD_PIPS = 2.0` (já existia em settings, não era usado como gate)
- Log inclui spread atual vs limite

**Arquivo**: `ghost/core/models.py`
- Novo `RiskFilterType.SPREAD_TOO_HIGH`

### 3. Distância mínima entry-support (novo gate)

**Arquivo**: `ghost/config/settings.py`
- Nova constante `MIN_ENTRY_SUPPORT_ATR_FACTOR = 0.5` — exige 50% do ATR de distância entre preço e S/R

**Arquivo**: `ghost/core/risk.py`
- Nova função `is_entry_too_close_to_support(technical_analysis, signal, min_factor)`
- Para LONG: verifica distância ao suporte (nível de proteção)
- Para SHORT: verifica distância à resistência 
- Impede entradas onde o SL seria acionado quase instantaneamente (problema USDCAD)

**Arquivo**: `ghost/core/models.py`
- Novo `RiskFilterType.ENTRY_TOO_CLOSE_TO_SUPPORT`

### 4. Trava de posição duplicada

**Arquivo**: `ghost/config/settings.py`
- `MAX_POSITIONS_PER_SYMBOL` alterado de **2 para 1**
- Este gate já existia em `should_allow_entry()` mas permitia 2 posições simultâneas
- Resolve 100% o problema de EURUSD abrindo 2× no mesmo setup

### 5. Ajustes adicionais identificados na análise

**R:R invertido corrigido** (`settings.py`):
- `FIXED_TP_POINTS` de **100 para 300** (agora R:R = 1.5:1 em vez de 0.5:1)
- Com TP < SL, o sistema precisava acertar >66% para empatar — insustentável

**Hold mínimo de trailing** (`settings.py`):
- `TRAILING_MIN_HOLD_SECONDS` de **8 para 30**
- Evita que trailing feche posições antes do trade ter tempo de se desenvolver
- Contribuía para os fechamentos em 16 segundos no USDCAD

### 6. Passagem de TechnicalAnalysis para risk gates

**Arquivo**: `ghost/core/risk.py`
- `should_allow_entry()` agora aceita `technical_analysis: TechnicalAnalysis | None` (opcional, backward compatible)
- `RiskManager.evaluate_entry()` também aceita o novo parâmetro

**Arquivo**: `ghost/core/engine.py`
- Chamada a `risk_manager.evaluate_entry()` agora passa `technical_analysis=candidate.technical_analysis`

## Arquivos impactados

| Arquivo | Tipo |
|---------|------|
| `ghost/config/settings.py` | Novas constantes + correções |
| `ghost/core/models.py` | 3 novos RiskFilterType |
| `ghost/core/risk.py` | 3 novas funções gate + should_allow_entry expandido |
| `ghost/core/engine.py` | Passagem de technical_analysis |
| `ghost/tests/test_trailing.py` | Ajuste hold_time para 45s |

## Testes

446 testes passando, 0 falhas.

## Impacto esperado

- **NZDUSD**: Zero operações na sessão asiática — economia estimada de $100-200/semana
- **USDCAD/BREA**: Entradas coladas ao suporte bloqueadas pelo gate ATR×0.5
- **EURUSD**: Impossível abrir 2 posições simultâneas no mesmo símbolo
- **Spread**: Ativos com spread > 2 pips serão ignorados automaticamente
- **R:R**: TP agora 50% maior que SL (era metade) — melhora matemática significativa na expectativa

## Observações positivas (não alterados)

- USDCHF: +$479, 0 stops — desempenho impecável, sem necessidade de ajuste
- `GHOST_CLOSE_resi`: Funcionando muito bem como exit inteligente
- Longs no horário London-NY: consistentes — lógica de saída melhor que a de entrada

## Próximos passos

- Monitorar se `MIN_ENTRY_SUPPORT_ATR_FACTOR = 0.5` não é restritivo demais (pode reduzir para 0.3 se bloquear sinais legítimos)
- Avaliar se `TRAILING_MIN_HOLD_SECONDS = 30` está adequado após 1 semana de operação
- Considerar filtro de sessão para USDCAD também se padrão persistir fora do London-NY
- Migrar `FIXED_SL_POINTS/FIXED_TP_POINTS` para 0 (dinâmico por ATR) quando houver confiança suficiente nos dados
