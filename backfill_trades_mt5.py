"""
Backfill — importa trades fechadas do histórico MT5 para a tabela trade_metrics.

Uso:
    python backfill_trades_mt5.py [--days 7]
"""

import sys
import sqlite3
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

# --------------------------------------------------------------------------- #
# Imports MT5
# --------------------------------------------------------------------------- #
try:
    import MetaTrader5 as mt5
except ImportError:
    sys.exit("MetaTrader5 não instalado.")

DB_PATH = Path(__file__).parent / "data" / "metrics.sqlite3"

DEAL_ENTRY_IN  = 0  # deal de entrada
DEAL_ENTRY_OUT = 1  # deal de saída

DIRECTION_MAP = {0: "buy", 1: "sell"}  # mt5.DEAL_TYPE_BUY / DEAL_TYPE_SELL


def connect_mt5() -> None:
    if not mt5.initialize():
        sys.exit(f"Falha ao conectar MT5: {mt5.last_error()}")
    info = mt5.account_info()
    if info is None:
        sys.exit("Não foi possível obter infos da conta MT5.")
    print(f"MT5 conectado | conta {info.login} | balance {info.balance}")


def fetch_closed_positions(days: int) -> list[dict]:
    """Retorna lista de posições fechadas dos últimos `days` dias."""
    # +1 dia de buffer para cobrir diferença de fuso entre broker e máquina local
    since   = datetime.now() - timedelta(days=days)
    to_date = datetime.now() + timedelta(days=1)

    deals = mt5.history_deals_get(since, to_date)
    if deals is None:
        print("Nenhum deal retornado:", mt5.last_error())
        return []

    # Agrupa deals por position_id
    by_position: dict[int, list] = {}
    for d in deals:
        if d.position_id == 0:
            continue  # balance, credit etc.
        by_position.setdefault(d.position_id, []).append(d)

    positions = []
    for pos_id, pos_deals in by_position.items():
        entry_deals = [d for d in pos_deals if d.entry == DEAL_ENTRY_IN]
        exit_deals  = [d for d in pos_deals if d.entry == DEAL_ENTRY_OUT]

        if not entry_deals or not exit_deals:
            continue  # posição ainda aberta ou incompleta

        entry = entry_deals[0]
        exit_ = exit_deals[-1]  # último deal de saída

        entry_dt = datetime.fromtimestamp(entry.time, tz=timezone.utc)
        exit_dt  = datetime.fromtimestamp(exit_.time, tz=timezone.utc)
        duration = (exit_dt - entry_dt).total_seconds() / 60.0

        total_volume = sum(d.volume for d in entry_deals)
        total_pnl    = sum(d.profit for d in pos_deals)
        total_pnl_pct = (total_pnl / (entry.price * total_volume * 1)) if entry.price else 0.0

        # Motivo de saída (DEAL_REASON constants do MT5)
        exit_reason_map = {
            0: "client",
            1: "mobile",
            2: "web",
            3: "expert",
            4: "sl",
            5: "tp",
            6: "stop_out",
            7: "rollover",
            8: "vmargin",
            9: "split",
        }
        reason = exit_reason_map.get(getattr(exit_, "reason", -1), "unknown")

        positions.append({
            "symbol":           entry.symbol,
            "direction":        DIRECTION_MAP.get(entry.type, "unknown"),
            "lot_size":         round(total_volume, 2),
            "entry_price":      entry.price,
            "exit_price":       exit_.price,
            "pnl":              round(total_pnl, 4),
            "pnl_pct":          round(total_pnl_pct * 100, 4),
            "duration_minutes": round(duration, 2),
            "exit_reason":      reason,
            "cycle_id":         f"mt5_backfill_{pos_id}",
            "timestamp":        exit_dt.isoformat(),
        })

    return positions


def insert_trades(positions: list[dict]) -> int:
    """Insere trades na tabela trade_metrics. Retorna quantidade inserida."""
    if not DB_PATH.exists():
        sys.exit(f"Banco não encontrado: {DB_PATH}")

    inserted = 0
    with sqlite3.connect(DB_PATH) as conn:
        # Garante que a tabela existe
        conn.execute("""
            CREATE TABLE IF NOT EXISTS trade_metrics (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol           TEXT    NOT NULL,
                direction        TEXT    NOT NULL,
                lot_size         REAL    NOT NULL,
                entry_price      REAL    NOT NULL,
                exit_price       REAL    NOT NULL,
                pnl              REAL    NOT NULL,
                pnl_pct          REAL    NOT NULL,
                duration_minutes REAL    NOT NULL,
                exit_reason      TEXT    NOT NULL,
                cycle_id         TEXT    NOT NULL,
                timestamp        TEXT    NOT NULL
            )
        """)

        # Evita duplicar por cycle_id
        existing = {row[0] for row in conn.execute("SELECT cycle_id FROM trade_metrics").fetchall()}

        for p in positions:
            if p["cycle_id"] in existing:
                print(f"  skip (já existe): {p['symbol']} {p['cycle_id']}")
                continue
            conn.execute("""
                INSERT INTO trade_metrics
                  (symbol, direction, lot_size, entry_price, exit_price, pnl, pnl_pct,
                   duration_minutes, exit_reason, cycle_id, timestamp)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                p["symbol"], p["direction"], p["lot_size"],
                p["entry_price"], p["exit_price"], p["pnl"], p["pnl_pct"],
                p["duration_minutes"], p["exit_reason"], p["cycle_id"], p["timestamp"],
            ))
            print(f"  +inserido: {p['symbol']} {p['direction']} pnl={p['pnl']:+.2f} [{p['exit_reason']}] @ {p['timestamp'][:16]}")
            inserted += 1

    return inserted


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill de trades MT5 → trade_metrics")
    parser.add_argument("--days", type=int, default=7, help="Quantidade de dias de histórico (default: 7)")
    args = parser.parse_args()

    connect_mt5()
    print(f"\nBuscando posições fechadas dos últimos {args.days} dias...")
    positions = fetch_closed_positions(args.days)
    print(f"Encontradas: {len(positions)} posições fechadas\n")

    if not positions:
        print("Nada para importar.")
        mt5.shutdown()
        return

    for p in positions:
        print(f"  {p['symbol']} {p['direction']:4s} | entry {p['entry_price']} → exit {p['exit_price']} | pnl {p['pnl']:+.2f} | {p['duration_minutes']:.0f}min | {p['exit_reason']}")

    print()
    inserted = insert_trades(positions)
    print(f"\nTotal inserido: {inserted}/{len(positions)}")
    mt5.shutdown()


if __name__ == "__main__":
    main()
