import sqlite3

db = sqlite3.connect("data/metrics.sqlite3")
db.row_factory = sqlite3.Row

# 1. Edge
r = db.execute("""
    SELECT COUNT(*) as t,
           SUM(CASE WHEN pnl > 0.0001 THEN 1 ELSE 0 END) as w,
           SUM(CASE WHEN pnl < -0.0001 THEN 1 ELSE 0 END) as l,
           AVG(pnl) as ap, SUM(pnl) as tp,
           AVG(CASE WHEN pnl > 0.0001 THEN pnl END) as aw,
           AVG(CASE WHEN pnl < -0.0001 THEN pnl END) as al
    FROM trade_metrics
""").fetchone()
print("=== EDGE ===")
print(f"Trades: {r['t']} | Wins: {r['w']} | Losses: {r['l']}")
if r["t"] > 0:
    print(f"WR: {r['w']/r['t']*100:.1f}% | AvgPnL: {r['ap']:.6f} | TotalPnL: {r['tp']:.6f}")
if r["aw"] and r["al"]:
    print(f"AvgWin: {r['aw']:.6f} | AvgLoss: {r['al']:.6f} | Payoff: {abs(r['aw']/r['al']):.2f}")

# 2. Por regime
print("\n=== POR REGIME ===")
rows = db.execute("""
    SELECT d.market_regime, COUNT(*) as n,
           SUM(CASE WHEN t.pnl > 0.0001 THEN 1 ELSE 0 END) as w,
           AVG(t.pnl) as avg
    FROM trade_metrics t
    LEFT JOIN canonical_decisions d ON t.cycle_id = d.cycle_id AND t.symbol = d.symbol
    GROUP BY d.market_regime
""").fetchall()
for r in rows:
    wr = r["w"] / r["n"] * 100 if r["n"] else 0
    print(f"  {r['market_regime']}: {r['n']} trades, WR={wr:.0f}%, avgPnL={r['avg']:.6f}")

# 3. Por symbol
print("\n=== POR SYMBOL ===")
rows = db.execute("""
    SELECT symbol, COUNT(*) as n,
           SUM(CASE WHEN pnl > 0.0001 THEN 1 ELSE 0 END) as w,
           AVG(pnl) as avg, SUM(pnl) as tot
    FROM trade_metrics GROUP BY symbol ORDER BY tot DESC
""").fetchall()
for r in rows:
    wr = r["w"] / r["n"] * 100 if r["n"] else 0
    print(f"  {r['symbol']}: {r['n']} trades, WR={wr:.0f}%, avgPnL={r['avg']:.6f}, totPnL={r['tot']:.6f}")

# 4. Linkage
print("\n=== LINKAGE ===")
linked = db.execute("SELECT COUNT(*) FROM trade_metrics WHERE cycle_id IS NOT NULL AND cycle_id != ''").fetchone()[0]
total_t = db.execute("SELECT COUNT(*) FROM trade_metrics").fetchone()[0]
print(f"Trades com cycle_id: {linked}/{total_t}")

snaps_w_trade = db.execute("""
    SELECT COUNT(DISTINCT s.cycle_id) FROM decision_feature_snapshots s
    INNER JOIN trade_metrics t ON s.cycle_id = t.cycle_id AND s.symbol = t.symbol
""").fetchone()[0]
print(f"Snapshots linkados a trade: {snaps_w_trade}")

# 5. Feature correlation: confluencia e outcome
print("\n=== FEATURES vs OUTCOME ===")
rows = db.execute("""
    SELECT s.confluence_score, s.rsi_value, s.volume_ratio, s.atr_pct,
           s.composite_rank_score, s.confidence, s.market_regime, t.pnl
    FROM decision_feature_snapshots s
    INNER JOIN trade_metrics t ON s.cycle_id = t.cycle_id AND s.symbol = t.symbol
    WHERE t.pnl IS NOT NULL
""").fetchall()
print(f"Snapshots linkados a trades: {len(rows)}")

features = ['confluence_score', 'rsi_value', 'volume_ratio', 'atr_pct', 'composite_rank_score', 'confidence']
for feat in features:
    wins = [r[feat] for r in rows if r['pnl'] > 0.0001 and r[feat] is not None]
    losses = [r[feat] for r in rows if r['pnl'] < -0.0001 and r[feat] is not None]
    if wins or losses:
        wm = sum(wins)/len(wins) if wins else 0
        lm = sum(losses)/len(losses) if losses else 0
        print(f"  {feat}: WIN avg={wm:.4f} (n={len(wins)}) | LOSS avg={lm:.4f} (n={len(losses)}) | delta={wm-lm:+.4f}")

# Regime breakdown from snapshots
print("\n=== REGIME (via snapshot) ===")
for regime in set(r['market_regime'] for r in rows if r['market_regime']):
    sub = [r for r in rows if r['market_regime'] == regime]
    w = sum(1 for r in sub if r['pnl'] > 0.0001)
    l = sum(1 for r in sub if r['pnl'] < -0.0001)
    n = len(sub)
    wr = w/n*100 if n else 0
    ap = sum(r['pnl'] for r in sub)/n if n else 0
    print(f"  {regime}: {n} trades, WR={wr:.0f}%, avgPnL={ap:.4f}")

db.close()
