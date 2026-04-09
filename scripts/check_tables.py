import sqlite3

db = sqlite3.connect("data/metrics.sqlite3")
db.row_factory = sqlite3.Row

# List all tables
tables = [t[0] for t in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
print("Tables:", tables)

# Check canonical_trades
if "canonical_trades" in tables:
    ct_count = db.execute("SELECT COUNT(*) FROM canonical_trades").fetchone()[0]
    print(f"\ncanonical_trades: {ct_count}")
    ct_with_did = db.execute("SELECT COUNT(*) FROM canonical_trades WHERE decision_id IS NOT NULL AND decision_id != ''").fetchone()[0]
    print(f"  com decision_id: {ct_with_did}")
    sample = db.execute("SELECT decision_id, cycle_id, symbol, pnl FROM canonical_trades LIMIT 5").fetchall()
    for r in sample:
        print(f"  {dict(r)}")
else:
    print("\ncanonical_trades NAO EXISTE")

# Check canonical_orders
if "canonical_orders" in tables:
    co_count = db.execute("SELECT COUNT(*) FROM canonical_orders").fetchone()[0]
    print(f"\ncanonical_orders: {co_count}")
    co_with_did = db.execute("SELECT COUNT(*) FROM canonical_orders WHERE decision_id IS NOT NULL AND decision_id != ''").fetchone()[0]
    print(f"  com decision_id: {co_with_did}")

# Check labeled_decisions
ld_count = db.execute("SELECT COUNT(*) FROM labeled_decisions").fetchone()[0]
print(f"\nlabeled_decisions: {ld_count}")

# Check canonical_decisions com signal != neutral que tem trade
cd_with_trade = db.execute("""
    SELECT COUNT(DISTINCT cd.decision_id)
    FROM canonical_decisions cd
    INNER JOIN canonical_trades ct ON ct.decision_id = cd.decision_id
""").fetchone()[0] if "canonical_trades" in tables else "N/A"
print(f"canonical_decisions com trade vinculado: {cd_with_trade}")

# trade_metrics cycle_id breakdown
print("\n=== trade_metrics cycle_id patterns ===")
rows = db.execute("""
    SELECT 
        CASE 
            WHEN cycle_id = 'mt5_import' THEN 'mt5_import'
            WHEN cycle_id LIKE 'mt5_backfill_%' THEN 'mt5_backfill'
            ELSE 'live_engine'
        END as source,
        COUNT(*) as n
    FROM trade_metrics
    GROUP BY source
""").fetchall()
for r in rows:
    print(f"  {r['source']}: {r['n']}")

db.close()
