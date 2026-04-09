"""Fase 5 — Análise de eficácia do ranker ML.

Uso:
    python scripts/fase5_ranker_metrics.py [--data-dir data] [--limit 500]

Mostra:
    - Quantos candidatos tiveram rank alterado pelo ML vs heurística
    - Distribuição de posição original vs ml_rank
    - Blend ativo vs desativado
    - Diferença média de score opportunity vs ml_score
    - Frequência de blend_active por sessão
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fase 5 — análise de métricas do ranker")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()

    db_path = Path(args.data_dir) / "metrics.sqlite3"

    if not db_path.exists():
        print(f"ERRO: banco não encontrado: {db_path}")
        sys.exit(1)

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT * FROM ranker_log ORDER BY logged_at DESC LIMIT ?",
                (args.limit,),
            ).fetchall()
        except sqlite3.OperationalError:
            print("Tabela ranker_log não existe ainda (execute o engine ao menos uma vez).")
            sys.exit(0)

    if not rows:
        print("ranker_log vazio. Execute o engine com dados reais para popular.")
        return

    records = [dict(r) for r in rows]
    total = len(records)
    blend_active_count = sum(1 for r in records if r["blend_active"])
    rank_changed = sum(1 for r in records if r["original_rank"] != r["ml_rank"])
    avg_score_diff = sum(abs(r["ml_score"] - r["opportunity_score"]) for r in records) / total

    print(f"\n=== Fase 5 — Ranker Metrics ===")
    print(f"Registros analisados:      {total}")
    print(f"Blend ativo (ML usado):    {blend_active_count} ({blend_active_count/total*100:.1f}%)")
    print(f"Rank alterado pelo ML:     {rank_changed} ({rank_changed/total*100:.1f}%)")
    print(f"Delta médio score:         {avg_score_diff:.4f}")

    # Distribuição de rank original vs ml_rank
    print("\n--- Distribuição de original_rank ---")
    for rank, count in sorted(Counter(r["original_rank"] for r in records).items()):
        print(f"  original_rank={rank}: {count}")

    print("\n--- Distribuição de ml_rank ---")
    for rank, count in sorted(Counter(r["ml_rank"] for r in records).items()):
        print(f"  ml_rank={rank}: {count}")

    # Pares (original_rank -> ml_rank) com maior frequência
    flip_counter: Counter = Counter()
    for r in records:
        if r["original_rank"] != r["ml_rank"]:
            flip_counter[(r["original_rank"], r["ml_rank"])] += 1
    if flip_counter:
        print("\n--- Principais flips de rank (original → ml) ---")
        for (orig, ml), cnt in flip_counter.most_common(10):
            print(f"  {orig} → {ml}: {cnt}x")

    # Modelos utilizados
    print("\n--- model_version utilizados ---")
    for mv, count in Counter(r["model_version"] for r in records).most_common():
        print(f"  {mv}: {count}")


if __name__ == "__main__":
    main()
