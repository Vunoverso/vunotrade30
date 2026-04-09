# Indicadores Multi-Timeframe + AI Trade Monitor

**Data:** 2026-04-08  
**Objetivo:** Adicionar camada de análise multi-timeframe (D1/H4/H1) para Forex, configuração específica para WIN (Mini Índice), e monitor de IA para posições abertas com autoridade de fechar ou ajustar stops.

---

## Arquivos impactados

| Arquivo | Tipo de alteração |
|---|---|
| `ghost/config/settings.py` | ~50 novas constantes |
| `ghost/core/models.py` | 10 novos campos em `TechnicalAnalysis` + `SESSION_CLOSED` em `RiskFilterType` |
| `ghost/core/analysis.py` | 5 novas funções + `build_technical_analysis` estendido |
| `ghost/core/engine.py` | Fetches H4/macro, `TradeMonitorAI`, `run_cycle(now=)`, `_execute_candidate(now=)` |
| `ghost/core/signals.py` | Hard blocks EMA200 + Bollinger, helper `is_within_forex_session()` |
| `ghost/core/risk.py` | Filtro de sessão Forex (SESSION_CLOSED), `asset_type` em `evaluate_entry` |
| `ghost/ai/trade_monitor.py` | **NOVO** — 5 regras de monitoramento de trade aberto |
| `ghost/tests/test_engine.py` | `run_cycle(now=datetime(...10h...))` para burlar filtro de sessão |

---

## Decisões técnicas

### 1. Indicadores por camada de timeframe

**D1 (macro):**
- EMA200 como filtro direcional absoluto — nunca remover
- `MACRO_CANDLES = 220` para cobrir os 200 períodos + margem
- `ema200_direction` ∈ `{"BUY_ONLY", "SELL_ONLY", None}` — controla operações permitidas

**H4 (estrutura):**
- `MID_TIMEFRAME = "H4"`, `MID_CANDLES = 50` (~8 dias de estrutura)
- ATR(14) no H4 para dimensionamento de distância de stop do trade monitor
- Swing highs/lows por pivôs locais (janela de 3 candles, últimos `SWING_PIVOT_COUNT=3` pivôs)

**H1 (entrada):**
- EMA9 como trigger (calculado sobre candles lentos existentes)
- Bollinger Bands(20, 2) — squeeze bloqueia entrada (aguarda rompimento)
- RSI divergence (lookback de 5 candles) para fechamento antecipado pelo monitor

### 2. Separação de responsabilidades: sessão como filtro de risco

Tentativa inicial: filtro de sessão Forex em `signals.py/_check_entry_hard_blocks()`.  
**Problema:** quebrou 3 testes de `test_signals.py` — o pipeline de sinais é stateless e não deve depender de hora do sistema.

**Decisão:** filtro de sessão movido exclusivamente para `risk.py`:
- `SESSION_CLOSED = "session_closed"` adicionado ao enum `RiskFilterType`
- `should_allow_entry()` recebe `asset_type: AssetType | None = None`
- Lógica: se `asset_type == FOREX` e UTC atual fora de `[SESSION_FX_START_UTC_H, SESSION_FX_END_UTC_H)` → bloqueia com `SESSION_CLOSED`
- `SESSION_FX_START_UTC_H = 8` (05h BRT), `SESSION_FX_END_UTC_H = 22` (19h BRT)

**Alternativa descartada:** filtro no engine antes de `_analyze_symbol` — mais intrusivo e duplicaria lógica de risco.

### 3. Injeção de `now` no engine para testabilidade

O filtro de sessão usa `now.hour`. Para que testes de integração do engine não dependam do horário real de execução:
- `run_cycle(self, now: datetime | None = None)` — parâmetro opcional
- `_execute_candidate(..., now: datetime | None = None)` — propagado internamente
- `evaluate_entry(now=now_exec)` — recebe o tempo injetado
- Testes que testam execução de ordens Forex passam `now=datetime(2025, 1, 7, 10, 0, tzinfo=UTC)`

**Alternativas descartadas:**
- `freezegun` / `monkeypatch` — dependência externa desnecessária
- Flag `_session_filter_enabled: bool` em `RiskManager` — código de teste vazando para produção
- Subclasse `SessionlessRiskManager` — acoplamento nos testes

### 4. TradeMonitorAI — 5 regras ordenadas

Arquivo: `ghost/ai/trade_monitor.py`

```
1. EMA200 inverteu contra a posição → fechar
2. RSI divergência contra a posição → fechar  
3. Preço em swing H/L mais próximo com lucro > 0 → fechar (tolerância = 0.3 × ATR_H4)
4. Lucro ≥ 1×ATR_H4 → mover SL para breakeven
5. Lucro ≥ 2×ATR_H4 → mover SL = entry + 50% do percurso
```

O monitor roda APÓS o `TrailingManager`. Se o trailing já agiu, o monitor é ignorado naquele ciclo. Isso evita conflito entre as duas camadas de proteção.

### 5. Configuração WIN (Mini Índice)

Adicionado em `settings.py`:
```python
WIN_SYMBOLS = ("WIN$N", "WINM25", "WINJ25")
WIN_MACRO_TIMEFRAME = "D1"
WIN_MID_TIMEFRAME = "H1"
WIN_FAST_TIMEFRAME = "M5"
WIN_MACRO_CANDLES = 220
WIN_MID_CANDLES = 50
WIN_FAST_CANDLES = 100
WIN_EMA_FAST = 9
WIN_EMA_MID = 50
WIN_STOP_ATR_MULT = 1.5
WIN_TP_ATR_MULT = 3.0
WIN_SESSION_START_UTC_H = 12
WIN_SESSION_END_UTC_H = 20
```

**Status:** constantes declaradas. Integração na strategy/análise é próximo passo.

---

## Campos adicionados em `TechnicalAnalysis`

```python
ema200_value: float | None = field(default=None)
ema200_direction: str | None = field(default=None)   # "BUY_ONLY" | "SELL_ONLY" | None
swing_highs: tuple[float, ...] = field(default=())
swing_lows: tuple[float, ...] = field(default=())
bollinger_upper: float | None = field(default=None)
bollinger_lower: float | None = field(default=None)
bollinger_mid: float | None = field(default=None)
bollinger_squeeze: bool = field(default=False)
rsi_divergence: str | None = field(default=None)     # "bullish" | "bearish" | None
atr_h4: float | None = field(default=None)
```

Todos com valores padrão — compatibilidade retroativa garantida.

---

## Status da suite de testes

- **Antes:** 446 passando
- **Durante:** 3 falhas em `test_signals.py` (filtro de sessão em lugar errado)
- **Durante:** 3 falhas em `test_engine.py` (filtro de sessão bloqueando fora de horário)
- **Após correções:** **446 passando** — sem regressão

---

## Riscos e observações

1. **EMA200 com poucos dados:** `calculate_ema200()` requer ≥200 candles D1. Se `MACRO_CANDLES < 200`, retorna `None` e o filtro direcional não atua. Considerar log de aviso.
2. **Swing detection simplificada:** usa janela de 3 candles adjacentes. Pode gerar falsos pivôs em mercados muito voláteis. Revisar com lookback maior se necessário.
3. **TradeMonitorAI + TrailingManager:** se o trailing não agiu mas o monitor age, o stop pode ficar agressivo demais dependendo do ATR_H4. Monitorar em produção.
4. **WIN não integrado ao pipeline principal:** constantes existem mas a análise/strategy para WIN ainda usa o pipeline padrão. Próximo passo.

---

## Próximos passos

- [ ] Integrar WIN ao pipeline de análise com timeframes específicos (M5/H1/D1)
- [ ] Adicionar log explícito quando EMA200 não disponível por falta de dados
- [ ] Testar `TradeMonitorAI` em backtests para calibrar os multiplicadores ATR
- [ ] Revisar `detect_swing_levels()` com lookback configurável
