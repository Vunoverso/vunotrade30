"""Roda o labeling pipeline e verifica resultado."""
from pathlib import Path
from ghost.persistence.dataset import DatasetExporter
from ghost.persistence.metrics import SqliteMetricsRepository

repo = SqliteMetricsRepository(base_path=Path("data"))
exporter = DatasetExporter(repo)
n = exporter.label_all_from_trades(breakeven_threshold=0.0001)
print(f"Labeled {n} decisions")

import sqlite3
db = sqlite3.connect("data/metrics.sqlite3")
db.row_factory = sqlite3.Row
total = db.execute("SELECT COUNT(*) FROM labeled_decisions").fetchone()[0]
print(f"Total labeled: {total}")
rows = db.execute("SELECT label, COUNT(*) as n FROM labeled_decisions GROUP BY label").fetchall()
for r in rows:
    print(f"  {r['label']}: {r['n']}")
db.close()
