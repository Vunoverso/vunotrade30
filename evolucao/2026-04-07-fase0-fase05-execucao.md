# Fase 0 + 0.5 — Execução e Resultados

**Data:** 2026-04-07  
**Objetivo:** Validar sanidade dos dados (Fase 0) e provar edge da estratégia base (Fase 0.5) antes de qualquer implementação de ML.

---

## Fase 0 — Sanidade dos Dados

### Resultado: ✅ APROVADA (12/12 testes)

Arquivo: `ghost/tests/test_fase0_leakage.py`

| Teste | Status |
|-------|--------|
| Ordem temporal (canonical_trades) | ✅ PASS |
| Ordem temporal (trade_metrics legacy) | ✅ PASS |
| Features com valores coerentes | ✅ PASS |
| Snapshot não contém resultado do trade | ✅ PASS |
| captured_at usa datetime.now() | ✅ PASS |
| Snapshot é frozen (imutável) | ✅ PASS |
| Snapshots têm decision_id válido | ✅ PASS |
| Labels têm decision_id válido | ✅ PASS |
| Trades live têm snapshots (≥80%) | ✅ PASS |
| canonical_trades linkam a decisions | ✅ PASS |
| Features não contêm dados futuros | ✅ PASS |
| Schema version consistente | ✅ PASS |

**Conclusão:** Não há leakage temporal. Features são capturadas antes da execução. Dataset é íntegro para uso em ML.

---

## Diagnóstico de Linkage

### Problema Identificado
50% dos trades (35/70 via trade_metrics, 15/17 via canonical_trades) não tinham snapshot linkável.

### Causa-Raiz
Três fontes de trades com formatos de cycle_id diferentes:

| Fonte | Trades | cycle_id | Snapshots |
|-------|--------|----------|-----------|
| Live engine | 42 | `20260407T143025-a1b2c3d4` | ✅ Criados |
| mt5_import | 26 | `"mt5_import"` (constante) | ❌ Nunca passaram pelo pipeline |
| mt5_backfill | 4 | `"mt5_backfill_N"` | ❌ Import direto, sem decisão |

**Impacto:** Trades importados/backfill são irrecuperáveis para ML — nunca tiveram snapshot.  
**Cobertura real:** 35 pares snapshot↔trade utilizáveis de 72 totais (49%).

### Labeling Executado
`labeled_decisions` populada: 61.446 decisões rotuladas.
- 53.484 BLOQUEIO (neutral, sem trade)
- 7.947 OPORTUNIDADE_REJEITADA (sinal mas sem execução)
- 13 LOSS, 2 WIN (via canonical_trades)

---

## Fase 0.5 — Edge da Estratégia Base

### Métricas Gerais (72 trades)

| Métrica | Valor |
|---------|-------|
| **base_winrate** | **0.4722 (47.2%)** |
| Payoff ratio | 1.53 |
| Profit factor | 1.53 |
| Sharpe | 2.00 |
| Max drawdown | 906.69 |
| Expectancy | +9.25/trade |
| Total PnL | +856.68 |

### Subsets com Edge Identificável

| Subset | n | WR | Payoff | PF | Total PnL |
|--------|---|----|--------|----|-----------|
| **USDCHF** | 7 | 85.7% | 4.31 | 25.84 | +700.70 |
| **NY_overlap (13-17h UTC)** | 12 | 58.3% | 38.37 | 53.72 | +778.73 |
| ranging\|USDCHF | 5 | 80.0% | 3.61 | 14.45 | +379.46 |
| ranging\|USDJPY | 7 | 71.4% | 27.49 | 68.72 | +31.83 |
| London\|USDJPY | 5 | 60.0% | 19.57 | 58.72 | +23.09 |

### Subsets que Destroem Valor

| Subset | n | WR | PF | Total PnL |
|--------|---|----|----|----|
| **USDCAD** | 20 | 15.0% | 0.30 | -189.23 |
| **NZDUSD** | 8 | 25.0% | 0.04 | -125.00 |
| **Sessão Asia** | 27 | 48.1% | 0.59 | -385.01 |
| support_level (exit) | 12 | 8.3% | 0.03 | -84.61 |

### Features vs Outcome (n=35 com linkage)

| Feature | WIN avg | LOSS avg | Delta | Sinal |
|---------|---------|----------|-------|-------|
| confluence_score | 0.587 | 0.660 | -0.073 | ❌ Invertido |
| confidence | 88.5 | 90.9 | -2.46 | ❌ Invertido |
| composite_rank | 0.390 | 0.446 | -0.056 | ❌ Invertido |
| volume_ratio | 0.497 | 0.650 | -0.153 | ❌ Invertido |
| rsi_value | 47.5 | 47.1 | +0.38 | ≈ Neutro |
| atr_pct | 0.0011 | 0.0010 | +0.0001 | ≈ Neutro |

**Features anti-preditivas:** scores mais altos correlacionam com LOSS, não WIN. Com n=35 não é definitivo, mas é preocupante.

### Regime
- 100% dos trades com snapshot caíram em `ranging` — trending **nunca executou**.
- 36 trades sem regime conhecido (import/backfill).

### Observações Importantes
- 89% dos trades ocorreram na segunda-feira (64/72) — possível viés amostral de operação concentrada
- Exit reason `support_level` tem WR 8.3% → saída precoce em suporte está destruindo valor
- Exit reason `GHOST_CLOSE_resi` tem WR 100% em 3 trades → lógica correta mas amostra pequena
- **USDCHF responde por 82% do lucro total** → concentração extrema

---

## Conclusões

### ✅ O que funciona
1. **Gestão de risco via payoff** — avgWin/avgLoss = 1.53 gera lucro mesmo com WR < 50%
2. **NY_overlap é edge real** — sessão com volume e liquidez, resultado consistente
3. **Pipeline de dados é íntegro** — sem leakage, snapshots corretos

### ❌ O que não funciona
1. **Score não discrimina** — confluence, confidence e rank são anti-preditivos (n=35)
2. **Diversificação de ativos falha** — USDCAD e NZDUSD são dreno constante
3. **Exit por support_level** — WR 8.3% indica saída prematura que corta winners
4. **Concentração temporal** — 89% segunda-feira não permite validar edge em outros dias

### 🚧 Bloqueante para ML
1. Apenas 35 pares snapshot↔trade (insuficiente para treino)
2. Features anti-preditivas com n=35 (pode ser ruído mas sugere que model vai aprender lixo)
3. Nenhum trade em regime trending (viés de regime)
4. Base_winrate = 47.2% — edge vem do payoff, não da seleção

### Próximos passos
1. **Acumular volume** — mínimo 200+ trades live com snapshots antes de qualquer ML
2. **Investigar exit support_level** — pode ser bug ou parametrização incorreta
3. **Considerar filtro de USDCAD/NZDUSD** — ou investigar por que performance é tão ruim
4. **Diversificar dias** — operar além de segunda-feira para validar edge
5. **Monitorar features** — à medida que n cresce, revisitar correlação score↔outcome

---

## Arquivos Criados/Modificados

| Arquivo | Propósito |
|---------|-----------|
| `ghost/tests/test_fase0_leakage.py` | 12 testes pytest de sanidade e leakage |
| `scripts/fase05_edge_metrics.py` | Script de métricas completas da Fase 0.5 |
| `scripts/data_check.py` | Script auxiliar de diagnóstico rápido |
| `scripts/check_tables.py` | Script auxiliar de verificação de tabelas |
| `scripts/run_labeling.py` | Script para executar pipeline de labeling |

---

## Decisão

**ML fica pausado.** Fundação validada. Sistema precisa acumular dados antes do próximo passo.  
**Base_winrate oficial: 0.4722** — este valor será usado em toda fórmula futura do modelo (Fase 3+).
