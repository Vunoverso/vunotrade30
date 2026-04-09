# 2026-04-07 — Relatório Inteligente no Dashboard

## Objetivo
Criar sistema de relatório inteligente acessível pelo dashboard web, com análises profundas, comparação entre períodos e recomendações acionáveis.

## O que foi implementado

### Backend (`ghost/dashboard/server.py`)
- Endpoint `GET /api/report?period=today|week|month|total`
- Funções de coleta: `_report_trades_in_range()`, `_report_decisions_in_range()`, `_report_features_in_range()`, `_report_events_in_range()`
- Orquestrador: `_build_report(period)` — monta relatório completo
- Analytics:
  - `_calc_performance()` — PnL, profit factor, R:R, streaks, duração, win rate
  - `_calc_by_symbol()` — ranking de ativos por PnL com detalhes individuais
  - `_calc_heatmap()` — PnL por hora UTC (mapa de calor)
  - `_calc_learning()` — 6 tipos de insight: regimes, sinais, exits, confiança, gates, volatilidade
  - `_calc_recommendations()` — 6 tipos de recomendação: win rate, profit factor, loss streaks, símbolos negativos, duração curta, horários ruins
  - `_calc_comparison()` — compara período atual vs anterior (6 métricas com direção)
- Persistência: `_save_report()` salva em `data/reports/`, `_get_last_report()` recupera anterior

### Frontend HTML (`ghost/dashboard/static/index.html`)
- Menu "📑 Relatório" na sidebar
- Seção completa com: seletor de período, spinner de loading, grid KPIs, painel de comparação, tabela de símbolos, heatmap, insights de aprendizado, recomendações

### Frontend JS (`ghost/dashboard/static/app.js`)
- `selectReportPeriod()` — alterna período e recarrega
- `fetchReport()` — chama API com loading state
- `renderReport()` — orquestra sub-renderers
- `renderReportKpis()` — grid de 10 KPIs coloridos
- `renderReportComparison()` — cards com direção (melhorou/piorou)
- `renderReportSymbols()` — tabela com medalhas (🥇🥈🥉)
- `renderReportHeatmap()` — grid 24h com intensidade por cor
- `renderReportLearning()` — cards de insight com ícone/título/texto
- `renderReportRecommendations()` — cards com prioridade colorida

### Frontend CSS (`ghost/dashboard/static/style.css`)
- Estilos completos para: período selector, KPI grid, comparação, tabela de símbolos, heatmap cells, insight cards, recommendation cards, loading spinner

## Arquivos impactados
- `ghost/dashboard/server.py` — ~400 linhas adicionadas
- `ghost/dashboard/static/index.html` — seção HTML do relatório
- `ghost/dashboard/static/app.js` — ~200 linhas de renderers
- `ghost/dashboard/static/style.css` — ~200 linhas de estilos

## Dados usados
- `trade_metrics` (70 trades) — performance, PnL, duração
- `canonical_decisions` (52.700+ rows) — regimes, sinais
- `decision_feature_snapshots` (52.100+ rows) — confiança, ATR, RSI
- `runtime_events` (64.600+ rows) — bloqueios, gates

## Validação
- API testada: retorna 4.4KB de JSON com todas as seções populadas
- Exemplo: 70 trades, PnL $861.85, profit factor 1.53x, regime dominante ranging (96.6%)
- Recomendações geradas automaticamente: NZDUSD negativo, USDCAD negativo, sequência de 5 perdas

## Próximos passos
- Adicionar exportação PDF/CSV do relatório
- Histórico de relatórios anteriores para comparação visual
- Gráfico de evolução do PnL ao longo do tempo
