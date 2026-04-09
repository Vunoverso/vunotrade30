# Estratégia Base — Documentação Completa para Análise de IA

**Objetivo deste arquivo:** fornecer toda a informação necessária para avaliar onde o modelo de ML pode ajudar, onde vai atrapalhar, e se a estratégia já está no limite.

---

## 1. Decisão de Entrada (Core)

### 1.1 Pipeline de Decisão

```
classify_regime() → compute_confluence_score() → structural_gate → signal_selection → gates → execute
```

Arquivo: ghost/core/signals.py

### 1.2 Confluence Score

**Função:** `compute_confluence_score()`
**Input:** TechnicalAnalysis + MarketRegime
**Output:** ConfluenceScore (float 0.0–1.0)

**Fórmula:**
```
weighted_total = Σ(component_score[i] × weight[i]) / Σ(weight[i])
confluence_score = clamp(weighted_total, 0.0, 1.0)
```

**7 componentes:**

| Componente | O que mede | Cálculo |
|------------|-----------|---------|
| ema_structure | Distância EMA9-EMA21 normalizada por ATR | (EMA_fast - EMA_slow) / ATR → 0-1 |
| slope_structure | Inclinação da EMA50 | % slope das últimas candles → 0-1 |
| momentum_context | Momentum de curto prazo (4-5 candles) | Return % recente, alinhado com trend |
| volume_confirmation | Volume vs média | Ratio vol/avg, spike detection bonus |
| rsi_context | RSI(14) contextual por regime | Zonas alvo variam por regime |
| structural_alignment | Proximidade + rejeição em S/R | Price action near support/resistance |
| fibonacci_pivot_proximity | Distância a níveis Fib/Pivot | Weighted distance a 0.236, 0.382, 0.5, 0.618, PP, S1, R1, S2, R2 |

**Pesos por regime:**

| Componente | TRENDING | RANGING | VOLATILE |
|------------|----------|---------|----------|
| ema_structure | 0.28 | 0.18 | 0.18 |
| slope_structure | 0.18 | 0.12 | 0.13 |
| momentum_context | 0.18 | 0.12 | 0.23 |
| volume_confirmation | 0.13 | 0.12 | 0.23 |
| rsi_context | 0.13 | 0.28 | 0.13 |
| structural_alignment | config | config | config |
| fibonacci_pivot_proximity | config | config | config |

**Thresholds de entrada:**

| Regime | Confluence mínimo |
|--------|-------------------|
| TRENDING | 0.52 |
| RANGING | 0.50 |
| VOLATILE | 0.70 |

### 1.3 Opportunity Score

**Função:** `_build_opportunity_score()`

```
opportunity_score = clamp((confluence_score × regime_multiplier) + volume_bonus, 0, 1)
```

| Regime | Multiplicador |
|--------|---------------|
| TRENDING | 1.0 |
| RANGING | 0.75 |
| VOLATILE | 0.55 |

`volume_bonus = min(max(volume_ratio - 1.0, 0.0), 1.0) × 0.1`

Usado para ranking entre símbolos no execution budget.

### 1.4 Sinais de Entrada

**Tipos:**
- `LONG_REVERSAL`: Long em ranging/trending
- `SHORT_REVERSAL`: Short em ranging/trending
- `LONG_SUPPORT_BREAK`: Breakout long (confirmation_strength ≥ 60)
- `SHORT_SUPPORT_BREAK`: Breakout short (confirmation_strength ≥ 60)
- `NEUTRAL`: Sem sinal

**Lógica de seleção:**

1. **Structural Gate obrigatório:** preço deve estar perto de nível chave (S/R, Fib, Pivot) OU fibonacci_proximity_score ≥ 0.35

2. **TRENDING:**
   - Se confluence ≥ 0.52
   - Verifica support break (multi-test ≥ 60)
   - Senão: LONG_REVERSAL ou SHORT_REVERSAL conforme trend

3. **RANGING:**
   - Se confluence ≥ 0.50
   - RSI ≤ 45 AND perto de suporte → LONG_REVERSAL
   - RSI ≥ 55 AND perto de resistência → SHORT_REVERSAL

4. **VOLATILE:**
   - Se confluence ≥ 0.70
   - Verifica support breaks primeiro, depois reversals

---

## 2. Features Capturadas no Snapshot

**Dataclass:** `DecisionFeatureSnapshot` (ghost/core/models.py)

| Feature | Tipo | Descrição |
|---------|------|-----------|
| rsi_value | float | RSI(14), 0-100 |
| atr_pct | float | ATR como % do preço |
| volume_ratio | float | Volume atual / média |
| ema_fast_atr_distance | float | (EMA9 - EMA21) / ATR |
| slow_ema_slope | float | Slope % da EMA50 |
| short_momentum_pct | float | Return % últimas 4-5 candles |
| trend | str | "BULL", "BEAR", "NEUTRAL" |
| market_regime | str | "trending", "ranging", "volatile" |
| confluence_score | float | Score 0-1 calculado |
| signal | str | "long", "short", "neutral" |
| confidence | float | 0-100% |
| asset_class | str | "forex_direcional", "forex_lateral", etc |
| strategy_family | str | "PADRAO_DIRECIONAL", etc |
| near_key_level | bool | Perto de S/R/Fib/Pivot |
| rejection_signal | bool | Rejeição estrutural detectada |
| composite_rank_score | float | Score de ranking 0-1 |
| extra_features | dict | JSON para features futuras |

**Timestamp:** `captured_at` (UTC, momento da decisão)
**Ligação:** `decision_id` → `canonical_decisions`

---

## 3. Lógica de Rotulação

**Função:** `auto_label_decisions_from_trades()` (ghost/persistence/metrics.py)

**Regras:**

| Condição | Label |
|----------|-------|
| PnL > 0.0001 (1 pip) | WIN |
| PnL < -0.0001 | LOSS |
| PnL entre -0.0001 e 0.0001 | BREAKEVEN |
| Signal == NEUTRAL, sem trade | BLOQUEIO |
| Signal LONG/SHORT, sem trade | OPORTUNIDADE_REJEITADA |

**Armazenamento:** tabela `labeled_decisions`
- Inclui `label_reason` (ex: "trade_pnl=0.0035")
- Timestamp do momento da rotulação

**Observação crítica para leakage:**
- PnL vem do trade que JÁ FECHOU
- Feature snapshot é capturado ANTES da decisão
- Precisa validar: `captured_at < timestamp_ordem` (ver Fase 0 do iatrade.md)

---

## 4. Frequência Operacional

### Timeframes

| Uso | Timeframe | Candles |
|-----|-----------|---------|
| Decisão/análise | M1 (1 min) | 30 candles |
| Trend structure, pivots | H4 (4 horas) | 50 candles |
| EMA trend, Bollinger | H1 (1 hora) | 50 candles |
| EMA200, Pivot Points | D1 (diário) | 220 candles |

### Ciclo de decisão

| Condição | Intervalo |
|----------|-----------|
| Alta liquidez (08:00-22:00 UTC) | 15 segundos |
| Baixa liquidez | 45 segundos |
| Mercado fechado | 300 segundos (5 min) |

### Ativos operados

**Forex (7):** EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD, USDCHF, NZDUSD
**Crypto (5):** BTCUSD, ETHUSD, BNBUSD, XRPUSD, ADAUSD

### Execution budgets

| Limite | Valor |
|--------|-------|
| Total por sessão | 10 ordens |
| Por símbolo | 3 ordens |
| Max forex | 7 ordens |
| Max crypto | 3 ordens |

### Trades por dia (estimativa)
- Com 70 trades em ~X dias de operação
- Média: ~2-5 trades/dia (baixo volume, regime conservador)

---

## 5. Regras de Risco

### Position Sizing

| Parâmetro | Valor |
|-----------|-------|
| Lot inicial | 0.01 |
| Lot máximo por ativo | 1.0 |
| Risco por trade | Max 1.5% do balance |
| Loss diário máximo | 4.5% → auto-pause |

### Stop Loss (dinâmico por volatilidade)

| Volatilidade | SL |
|-------------|-----|
| Baixa (ATR < 0.0007) | 0.6 × ATR |
| Média | 0.8 × ATR |
| Alta (ATR ≥ 0.0010) | 1.0 × ATR |
| Fixo (se configurado) | 200 pontos |

### Take Profit (dinâmico por volatilidade)

| Volatilidade | TP |
|-------------|-----|
| Baixa | 1.2 × ATR |
| Média | 1.6 × ATR |
| Alta | 2.0 × ATR |
| Fixo (se configurado) | 300 pontos |

### Asset Class Profiles

| Classe | Lot mult | SL mult | TP mult | Conf min | Max reentry |
|--------|----------|---------|---------|----------|-------------|
| FOREX_DIRECIONAL | 1.0 | 1.0 | 1.25 | 62% | 1 |
| FOREX_LATERAL | 0.75 | 0.90 | 1.10 | 58% | 0 |
| CRYPTO_MOMENTUM | 0.50 | 1.25 | 1.80 | 65% | 1 |
| METAIS | 0.50 | 1.15 | 1.35 | 60% | 0 |

---

## 6. Regras de Saída

**Arquivo:** ghost/core/trailing.py — `TrailingManager.evaluate_position()`

**Ordem de prioridade:**

1. **Duration Gate:** mínimo 30 segundos de hold, senão ignora
2. **Minimum Profit Gate:** profit < 0.0001 (1 pip) → hold
3. **Market Instability:** spread > 0.0005 AND lucro > 0 → EXIT (spread protection)
4. **Trailing Stop:** max_profit_distance > 0 AND current_profit < 0 → EXIT (profit revert)
5. **Technical Level Exit:**
   - LONG: bid ≥ resistance - (0.8 × ATR) AND lucro > 0 → EXIT
   - SHORT: ask ≤ support + (0.8 × ATR) AND lucro > 0 → EXIT
6. **Stop Loss Breakeven:** move SL para breakeven após movimento favorável
7. **Daily Target:** soma de posições abertas ≥ 2% do balance → fecha tudo

**Exit Reasons:** STOP_LOSS, TAKE_PROFIT, TRAILING_STOP, RESISTANCE_LEVEL, SUPPORT_LEVEL, DAILY_TARGET, MARKET_INSTABILITY, MANUAL, END_OF_DATA

---

## 7. Gates / Filtros

**Função:** `should_allow_entry()` (ghost/core/risk.py)

| Gate | Condição | Valor |
|------|----------|-------|
| MARKET_CLOSED | Mercado fechado | Dinâmico |
| LOW_LIQUIDITY | Liquidez baixa | Dinâmico |
| SESSION_BLOCKED | Horário bloqueado por símbolo | NZDUSD: 0-9h UTC, AUDUSD: 0-7h UTC |
| SPREAD_TOO_HIGH | Spread > máximo | 2.0 pips |
| ENTRY_TOO_CLOSE_TO_SUPPORT | Distância < mínimo do nível | 0.5 × ATR |
| SYMBOL_COOLDOWN | Pouco tempo desde última entrada | 300 segundos |
| MAX_POSITIONS | Muitas posições abertas | 10 |
| MAX_SYMBOL_POSITIONS | Mesma symbol já aberta | 1 por símbolo |
| MAX_DRAWDOWN | Loss diário excedido | 4.5% |
| MEMORY_BLOCK | Aprendizado adaptativo bloqueou | Dinâmico |
| PSYCHOLOGY_BLOCK | Módulo psicológico bloqueou | Dinâmico |
| CONNECTION_UNAVAILABLE | MT5 desconectado | Dinâmico |

**Hard Blocks (pré-sinal, em signals.py):**
- **EMA200 Directional Filter (D1):** BUY_ONLY ou SELL_ONLY — controle direcional absoluto
- **Bollinger Squeeze (H1):** Bloqueia quando volatilidade comprimida
- **Whale Detection:** Bloqueia se volume anômalo detectado

---

## 8. Regime Detection

**Função:** `classify_regime()` (ghost/core/signals.py)

**Lógica:**

```
SE mais de 50% componentes faltando → RANGING (default)

SE atr_pct ≥ 0.0025 OU (momentum_abs ≥ 0.08 AND volume_ratio ≥ 1.8):
    → VOLATILE

SE trend ≠ NEUTRAL AND ema_distance ≥ 0.35 AND ema_slope ≥ 0.015 AND momentum_abs ≥ 0.03:
    → TRENDING

SENÃO:
    → RANGING
```

**Thresholds:**

| Parâmetro | Valor |
|-----------|-------|
| VOLATILE: ATR % | ≥ 0.25% |
| VOLATILE: Momentum | ≥ 8% |
| VOLATILE: Volume ratio | ≥ 1.8× |
| TRENDING: EMA ATR distance | ≥ 0.35 |
| TRENDING: EMA slope | ≥ 1.5% |
| TRENDING: Momentum | ≥ 3% |

---

## 9. Análise Crítica da Estratégia

### Veredito geral
Estrutura forte. Lógica coerente. Edge ainda não comprovado. ML pode ajudar — mas só em pontos específicos.

### 9.1 Pontos fortes (não mexer)

**Structural Gate (ouro):**
- Simples, robusto, difícil de overfittar
- Lógica causal: preço em nível estrutural = participantes institucionais prestando atenção
- Modelo NÃO substitui. Regra forte > modelo fraco.

**Gestão de risco (muito boa):**
- SL/TP por ATR, limite diário, trailing, spread protection
- Já protege contra cagada de modelo

**Pipeline claro:**
- `regime → score → gate → sinal → execução`
- Perfeito para acoplar ML sem bagunçar

### 9.2 Pontos fracos (onde está o dinheiro)

**Confluence Score — principal fraqueza:**
- Soma ponderada fixa assume linearidade e independência
- RSI + momentum + EMA slope capturam variações do MESMO movimento com defasagens diferentes
- Sinais correlacionados somados como se fossem informação nova
- Infla artificialmente em tendências fortes (onde tudo concorda)
- Deflaciona em transições de regime (onde indicadores divergem temporariamente — que é quando o sinal seria mais valioso)
- ML pode aprender interações reais entre componentes

**Regime detection — frágil:**
- Thresholds fixos em variáveis contínuas. Transições são graduais no mercado, binárias no sistema
- Mercado saindo de ranging → trending fica "errado" por vários candles enquanto thresholds não cruzam
- Nesses candles de transição, confluence e entry thresholds estão calibrados pro regime anterior
- ML pode suavizar, mas não substituir

**Opportunity Score — simplista:**
- `confluence × multiplier + volume_bonus`
- Não considera contexto histórico, não aprende padrões, não diferencia ativos
- Aqui está o maior ganho rápido: ML como ranker

**Thresholds fixos de entrada (0.52/0.50/0.70):**
- Podem estar filtrando edge OU deixando passar lixo
- ML suaviza com probabilidade contínua em vez de hard cutoff

### 9.3 Problemas ocultos no dataset

**Label binário (WIN/LOSS):**
- Ignora magnitude. LOSS de 0.3 ATR ≠ LOSS de 1.0 ATR
- Modelo trata os dois igual → perde informação preciosa
- Solução futura: treinar com `pnl_atr = pnl / atr` (normalizado)

**Horizonte variável:**
- Trade fechado por trailing em 2 min vs daily target em 6h → labels incomparáveis
- Cria ruído no treino: regimes diferentes, contextos diferentes
- Solução futura: fixar horizonte (ex: PnL após N candles M1)

**Baixa frequência (2-5 trades/dia):**
- Muito pouco para ML agressivo
- Aprendizado lento, alta variância, difícil validar
- ML aqui será ajuste fino, não transformação

**Contextos misturados:**
- EURUSD trending segunda de manhã e XRPUSD volatile sexta à noite são animais diferentes
- 70 trades nesse pool = sem significância estatística por subset
- Antes de ML: breakdown por regime, ativo, sessão

**Componentes correlacionados:**
- Os 7 componentes do confluence NÃO são independentes
- Modelo precisa aprender interação entre eles, não receber a soma pronta
- Se alimentar o modelo com confluence_score calculado → limita capacidade do modelo
- Melhor: alimentar com features brutas e deixar o modelo aprender

### 9.4 Onde ML ajuda (alto impacto)

| Uso | Impacto | Risco |
|-----|---------|-------|
| Ranking de trades (priorizar execução) | ALTO — maior edge rápido | Baixo |
| Ajuste de confluence score | MÉDIO — melhora calibração | Médio |
| Filtrar ranging ruim | MÉDIO — muitos sinais, poucos bons | Médio |
| Aprender interação entre componentes | ALTO — supera soma ponderada | Precisa de dados |
| Deprioritizar entradas tardias em trend | MÉDIO — evita tail-end losses | Baixo |

### 9.5 Onde ML atrapalha (não usar)

| Uso | Motivo |
|-----|--------|
| Substituir structural gate | Regra forte e simples, modelo enfraquece |
| Mexer em SL/TP | ATR é estatística robusta, modelo overfita |
| Filtrar trending claro | Sistema já funciona, modelo corta winners |
| Substituir regime detection | Melhorar sim, substituir não |

### 9.6 O sistema está no limite?

Não. Mas está perto do limite clássico de regras manuais + pesos fixos.

Próximo nível não é mais indicadores nem mais regras.
Próximo nível é: aprender interação e contexto.

### 9.7 Perguntas que o modelo precisa responder
1. Dado o snapshot de features + regime, a próxima entrada vai ser WIN ou LOSS?
2. Se sim, com que confiança? (calibrada)
3. O ranking do modelo é melhor que o opportunity_score atual?
4. O modelo mantém performance consistente ao longo do tempo?

### 9.8 Ponto de atenção final
> Se a estratégia base já tem edge visível nos 70 trades, o modelo precisa demonstrar edge ACIMA disso.
> Se a estratégia base não tem edge, o modelo não vai criar edge do nada — no máximo vai overfittar.
> Se colocar ML agora é como calibrar motor de carro que ainda não provou que anda em linha reta.
