"""Servidor do dashboard web do Vuno Trader 30.

Serve uma API JSON lida dos repositórios SQLite e JSON locais,
mais os arquivos estáticos do painel HTML.

Dependências: fastapi, uvicorn
Uso:
    python -m ghost.dashboard.server --data-dir data/ --port 8080
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="Vuno Trader Dashboard", docs_url=None, redoc_url=None)

_DATA_DIR: Path = Path(__file__).parent.parent.parent / "data"
_STATIC_DIR: Path = Path(__file__).parent / "static"

# ---------------------------------------------------------------------------
# Controle do processo do bot
# ---------------------------------------------------------------------------

_bot_proc: subprocess.Popen | None = None
_bot_lock = threading.Lock()


def _bot_running() -> bool:
    """Retorna True se o bot estiver rodando — seja como subprocesso gerenciado ou externo.

    Detecta bot externo pela data de atualização do status.json: se foi atualizado
    nos últimos 60 segundos, considera que há um processo rodando.
    """
    global _bot_proc
    # 1. Subprocesso gerenciado pelo próprio dashboard
    if _bot_proc is not None and _bot_proc.poll() is None:
        return True
    # 2. Bot externo — detecta via timestamp do status.json
    try:
        status_file = _DATA_DIR / "status.json"
        if status_file.exists():
            mtime = datetime.fromtimestamp(status_file.stat().st_mtime, tz=UTC)
            if (datetime.now(tz=UTC) - mtime).total_seconds() < 60:
                return True
    except Exception:
        pass
    return False


def _bot_symbols() -> list[str]:
    """Retorna os símbolos a operar: lê ACTIVE_SYMBOLS do config_override.json primeiro."""
    override = _read_config_override()
    active = override.get("ACTIVE_SYMBOLS")
    if isinstance(active, list) and active:
        return [str(s).strip() for s in active if str(s).strip()]
    return ["EURUSD", "GBPUSD", "USDJPY"]


def configure(data_dir: Path) -> None:
    """Aponta o servidor para o diretório de dados do projeto."""
    global _DATA_DIR
    _DATA_DIR = data_dir


# ---------------------------------------------------------------------------
# Helpers — leitura direta de arquivos (sem importar o engine em produção)
# ---------------------------------------------------------------------------

def _read_state() -> dict[str, Any]:
    p = _DATA_DIR / "state.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_status() -> dict[str, Any]:
    p = _DATA_DIR / "status.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _db_path() -> Path:
    return _DATA_DIR / "metrics.sqlite3"


def _session_summary(session_date: date) -> dict[str, Any]:
    db = _db_path()
    if not db.exists():
        return {}
    date_prefix = session_date.isoformat()
    try:
        with sqlite3.connect(db) as conn:
            t = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_trades,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                    COALESCE(SUM(pnl), 0.0) AS total_pnl,
                    COALESCE(AVG(pnl), 0.0) AS avg_pnl,
                    COALESCE(AVG(duration_minutes), 0.0) AS avg_dur
                FROM trade_metrics WHERE timestamp LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
            c = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_cycles,
                    COALESCE(SUM(executed_orders), 0) AS executed_orders
                FROM cycle_metrics WHERE timestamp LIKE ?
                """,
                (f"{date_prefix}%",),
            ).fetchone()
        total = int(t[0] or 0)
        wins = int(t[1] or 0)
        win_rate = round((wins / total * 100.0) if total > 0 else 0.0, 1)
        return {
            "session_date": date_prefix,
            "total_trades": total,
            "wins": wins,
            "losses": int(t[2] or 0),
            "win_rate_pct": win_rate,
            "total_pnl": round(float(t[3] or 0.0), 2),
            "avg_pnl": round(float(t[4] or 0.0), 2),
            "avg_duration_minutes": round(float(t[5] or 0.0), 1),
            "total_cycles": int(c[0] or 0),
            "executed_orders": int(c[1] or 0),
        }
    except Exception:
        return {}


def _trades_today(session_date: date, limit: int = 100) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT symbol, direction, lot_size, entry_price, exit_price,
                       pnl, duration_minutes, exit_reason, timestamp
                FROM trade_metrics
                WHERE timestamp LIKE ?
                ORDER BY timestamp DESC LIMIT ?
                """,
                (f"{session_date.isoformat()}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _trades_since(since_iso: str, limit: int = 200) -> list[dict[str, Any]]:
    """Retorna trades com timestamp >= since_iso (ISO-8601)."""
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT symbol, direction, lot_size, entry_price, exit_price,
                       pnl, duration_minutes, exit_reason, timestamp
                FROM trade_metrics
                WHERE timestamp >= ?
                ORDER BY timestamp DESC LIMIT ?
                """,
                (since_iso, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _session_summary_since(since_iso: str) -> dict[str, Any]:
    """Resume trades com timestamp >= since_iso."""
    db = _db_path()
    if not db.exists():
        return {}
    try:
        with sqlite3.connect(db) as conn:
            t = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_trades,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                    COALESCE(SUM(pnl), 0.0) AS total_pnl,
                    COALESCE(AVG(pnl), 0.0) AS avg_pnl,
                    COALESCE(AVG(duration_minutes), 0.0) AS avg_dur
                FROM trade_metrics WHERE timestamp >= ?
                """,
                (since_iso,),
            ).fetchone()
            c = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_cycles,
                    COALESCE(SUM(executed_orders), 0) AS executed_orders
                FROM cycle_metrics WHERE timestamp >= ?
                """,
                (since_iso,),
            ).fetchone()
        total = int(t[0] or 0)
        wins = int(t[1] or 0)
        win_rate = round((wins / total * 100.0) if total > 0 else 0.0, 1)
        return {
            "session_date": since_iso[:10],
            "total_trades": total,
            "wins": wins,
            "losses": int(t[2] or 0),
            "win_rate_pct": win_rate,
            "total_pnl": round(float(t[3] or 0.0), 2),
            "avg_pnl": round(float(t[4] or 0.0), 2),
            "avg_duration_minutes": round(float(t[5] or 0.0), 1),
            "total_cycles": int(c[0] or 0),
            "executed_orders": int(c[1] or 0),
        }
    except Exception:
        return {}


def _runtime_events(limit: int = 60) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT event_type, timestamp, cycle_id, symbol, payload
                FROM runtime_events
                ORDER BY timestamp DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        result = []
        for r in rows:
            payload = {}
            try:
                payload = json.loads(r["payload"] or "{}")
            except Exception:
                pass
            result.append({
                "event_type": r["event_type"],
                "timestamp": r["timestamp"],
                "cycle_id": r["cycle_id"],
                "symbol": r["symbol"],
                "payload": payload,
            })
        return result
    except Exception:
        return []


def _open_positions() -> list[dict[str, Any]]:
    """Lê posições abertas do banco de estado SQLite."""
    db = _DATA_DIR / "memory.sqlite3"
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM open_trades ORDER BY opened_at DESC"
            ).fetchall()
        result = []
        for r in rows:
            row_dict = dict(r)
            # Compatibilidade: coluna current_profit pode não existir em DBs antigos
            row_dict.setdefault("current_profit", 0.0)
            result.append(row_dict)
        return result
    except Exception:
        return []


def _infer_pause_state(events: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Deriva estado de pausa a partir dos últimos runtime events.
    Se o evento mais recente type=operational_paused e o payload indica is_paused=True,
    o robô está pausado.
    """
    for ev in events:
        et = ev.get("event_type", "")
        p = ev.get("payload", {})
        if et == "operational_paused":
            return {
                "is_paused": p.get("is_paused", True),
                "pause_reason": p.get("pause_reason"),
                "detail": p.get("detail", ""),
                "auto_resume_after": p.get("auto_resume_after"),
                "total_pauses": p.get("total_pauses", 0),
            }
        # Se o evento mais recente é normal de trading: não está pausado
        if et in ("entry_blocked", "session_budget_blocked", "decision"):
            break
    return {"is_paused": False, "pause_reason": None, "detail": "", "auto_resume_after": None, "total_pauses": 0}


# ---------------------------------------------------------------------------
# API Endpoints — Controle do bot
# ---------------------------------------------------------------------------

@app.get("/api/control/status")
def bot_status() -> JSONResponse:
    """Retorna se o processo do bot está rodando."""
    running = _bot_running()
    pid = _bot_proc.pid if running and _bot_proc else None
    return JSONResponse({"running": running, "pid": pid})


@app.post("/api/control/start")
async def bot_start(request: Request) -> JSONResponse:
    """Inicia o bot como subprocesso. Aceita JSON body com live_orders (bool)."""
    global _bot_proc
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    live_orders: bool = bool(body.get("live_orders", False))
    with _bot_lock:
        if _bot_running():
            return JSONResponse({"ok": False, "message": "Bot já está rodando."})
        symbols = _bot_symbols()
        cmd = [
            sys.executable, "-m", "ghost.cli.main",
            "--log-level", "INFO",
            "run",
            "--symbols", *symbols,
        ]
        if live_orders:
            cmd.append("--live-orders")
        try:
            _bot_proc = subprocess.Popen(
                cmd,
                cwd=str(_DATA_DIR.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            mode = "LIVE-ORDERS" if live_orders else "SIMULAÇÃO (dry-run)"
            return JSONResponse({"ok": True, "message": f"Bot iniciado (PID {_bot_proc.pid}) — {mode} — símbolos: {', '.join(symbols)}"})
        except Exception as exc:
            return JSONResponse({"ok": False, "message": f"Falha ao iniciar: {exc}"})


@app.post("/api/control/stop")
def bot_stop() -> JSONResponse:
    """Para o processo do bot graciosamente (SIGTERM, depois SIGKILL após 5s)."""
    global _bot_proc
    with _bot_lock:
        if not _bot_running():
            return JSONResponse({"ok": False, "message": "Bot não está rodando."})
        try:
            if _bot_proc is not None and _bot_proc.poll() is None:
                _bot_proc.terminate()
                try:
                    _bot_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _bot_proc.kill()
                pid = _bot_proc.pid
                _bot_proc = None
                return JSONResponse({"ok": True, "message": f"Bot parado (PID {pid})."})
            else:
                # Bot externo — procura e mata processos ghost.cli.main run
                _bot_proc = None
                killed = _kill_external_bot()
                if killed:
                    return JSONResponse({"ok": True, "message": f"Bot externo parado (PIDs: {killed})."})
                return JSONResponse({"ok": False, "message": "Bot externo detectado mas não foi possível encontrar o processo."})
        except Exception as exc:
            return JSONResponse({"ok": False, "message": f"Falha ao parar: {exc}"})


def _kill_external_bot() -> list[int]:
    """Encontra e mata processos Python rodando 'ghost.cli.main ... run'."""
    killed: list[int] = []
    my_pid = os.getpid()
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if proc.info["pid"] == my_pid:
                    continue
                cmdline = proc.info.get("cmdline") or []
                cmd_str = " ".join(cmdline)
                if "ghost.cli.main" in cmd_str and "run" in cmd_str and "dashboard" not in cmd_str:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except psutil.TimeoutExpired:
                        proc.kill()
                    killed.append(proc.info["pid"])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except ImportError:
        # Fallback sem psutil: usa taskkill no Windows
        import platform
        if platform.system() == "Windows":
            try:
                result = subprocess.run(
                    ["wmic", "process", "where",
                     "commandline like '%ghost.cli.main%' and commandline like '%run%' and not commandline like '%dashboard%'",
                     "get", "processid"],
                    capture_output=True, text=True, timeout=10
                )
                for line in result.stdout.strip().splitlines():
                    line = line.strip()
                    if line.isdigit():
                        pid = int(line)
                        if pid != my_pid:
                            os.kill(pid, signal.SIGTERM)
                            killed.append(pid)
            except Exception:
                pass
    return killed


# ---------------------------------------------------------------------------
# API Endpoints — Parâmetros editáveis
# ---------------------------------------------------------------------------

_CONFIG_FILE_NAME = "config_override.json"

_CONFIG_SCHEMA: dict[str, dict] = {
    "INITIAL_LOT":                          {"label": "Lote inicial",               "type": "float",  "min": 0.01, "max": 100.0, "step": 0.01},
    "FIXED_SL_POINTS":                      {"label": "Stop Loss (pontos)",          "type": "int",    "min": 0,    "max": 10000, "step": 10},
    "FIXED_TP_POINTS":                      {"label": "Take Profit (pontos)",        "type": "int",    "min": 0,    "max": 10000, "step": 10},
    "MAX_RISK_PER_TRADE_PCT":               {"label": "Risco máx/trade (%)",         "type": "float",  "min": 0.1,  "max": 10.0,  "step": 0.1},
    "MAX_DAILY_LOSS_PCT":                   {"label": "Perda máx diária (%)",        "type": "float",  "min": 0.5,  "max": 20.0,  "step": 0.5},
    "MAX_CONCURRENT_POSITIONS":             {"label": "Posições simultâneas máx",    "type": "int",    "min": 1,    "max": 20,    "step": 1},
    "FOREX_DIRECIONAL_MIN_CONFIDENCE":      {"label": "Confiança mín Forex Direcional (%)", "type": "float", "min": 40.0, "max": 95.0, "step": 1.0},
    "FOREX_LATERAL_MIN_CONFIDENCE":         {"label": "Confiança mín Forex Lateral (%)",    "type": "float", "min": 40.0, "max": 95.0, "step": 1.0},
    "CRYPTO_MOMENTUM_MIN_CONFIDENCE":       {"label": "Confiança mín Crypto (%)",    "type": "float",  "min": 40.0, "max": 95.0,  "step": 1.0},
    "SESSION_BUDGET_MAX_EXECUTIONS_TOTAL":  {"label": "Budget total/sessão",         "type": "int",    "min": 1,    "max": 50,    "step": 1},
    "SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL": {"label": "Budget máx/símbolo",      "type": "int",    "min": 1,    "max": 20,    "step": 1},
    "SESSION_BUDGET_MAX_EXECUTIONS_FOREX":  {"label": "Budget Forex/sessão",         "type": "int",    "min": 1,    "max": 30,    "step": 1},
    "SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO": {"label": "Budget Crypto/sessão",        "type": "int",    "min": 0,    "max": 20,    "step": 1},
    "ACTIVE_SYMBOLS":                       {"label": "Símbolos ativos",             "type": "list"},
}


def _read_config_override() -> dict[str, Any]:
    path = _DATA_DIR / _CONFIG_FILE_NAME
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _effective_config() -> dict[str, Any]:
    """Retorna os valores efetivos: defaults do settings + overrides salvos."""
    from ghost.config import settings as _s
    defaults = {k: getattr(_s, k, v) for k, v in _s.EDITABLE_PARAMS.items()}
    overrides = _read_config_override()
    return {**defaults, **overrides}


@app.get("/api/config")
def get_config() -> JSONResponse:
    """Retorna os parâmetros editáveis com schema, valor atual e defaults."""
    from ghost.config import settings as _s
    effective = _effective_config()
    overrides = _read_config_override()
    result = {}
    for key, schema in _CONFIG_SCHEMA.items():
        default_val = _s.EDITABLE_PARAMS.get(key)
        result[key] = {
            **schema,
            "value": effective.get(key, default_val),
            "default": default_val,
            "overridden": key in overrides,
        }
    return JSONResponse(result)


@app.post("/api/config")
async def save_config(request: Request) -> JSONResponse:
    """Salva novos valores em config_override.json."""
    body = await request.json()
    # Filtra apenas chaves permitidas
    allowed = set(_CONFIG_SCHEMA.keys())
    clean: dict[str, Any] = {}
    for key, val in body.items():
        if key not in allowed:
            continue
        schema = _CONFIG_SCHEMA[key]
        if schema["type"] == "int":
            clean[key] = int(val)
        elif schema["type"] == "float":
            clean[key] = float(val)
        elif schema["type"] == "list":
            clean[key] = list(val) if isinstance(val, list) else str(val).split(",")
        else:
            clean[key] = val
    existing = _read_config_override()
    existing.update(clean)
    (_DATA_DIR / _CONFIG_FILE_NAME).write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    return JSONResponse({"ok": True, "message": "Salvo. Reinicie o bot para aplicar as mudanças."})


@app.post("/api/config/reset")
def reset_config() -> JSONResponse:
    """Remove o config_override.json, voltando ao padrão."""
    path = _DATA_DIR / _CONFIG_FILE_NAME
    if path.exists():
        path.unlink()
    return JSONResponse({"ok": True, "message": "Parâmetros resetados para o padrão."})


# ---------------------------------------------------------------------------
# API Endpoints — Estratégias por símbolo
# ---------------------------------------------------------------------------

_STRATEGY_FILE_NAME = "strategy_overrides.json"

# Defaults inteligentes: melhor estratégia inicial para cada ativo baseado em perfil e histórico
_DEFAULT_SYMBOL_STRATEGY: dict[str, list[str]] = {
    # Forex majors — tendência clara, boa liquidez
    "EURUSD":  ["FOREX_DIRECIONAL", "FIBONACCI_RETRACEMENT"],
    "GBPUSD":  ["FOREX_DIRECIONAL", "PRICE_ACTION"],
    "USDJPY":  ["FOREX_DIRECIONAL", "FOREX_LATERAL"],
    # Forex commodity — mais range, menos direção
    "AUDUSD":  ["FOREX_LATERAL", "BOLLINGER_SQUEEZE"],
    "USDCAD":  ["FOREX_LATERAL", "PRICE_ACTION"],
    # Forex safe-haven — performance histórica excelente em direcional
    "USDCHF":  ["FOREX_DIRECIONAL", "PRICE_ACTION"],
    # Forex minors — baixa liquidez, lateral seguro
    "NZDUSD":  ["FOREX_LATERAL"],
    # Crypto — alta volatilidade, momentum
    "BTCUSD":  ["CRYPTO_MOMENTUM"],
    "ETHUSD":  ["CRYPTO_MOMENTUM"],
    "BNBUSD":  ["CRYPTO_MOMENTUM"],
    "XRPUSD":  ["CRYPTO_MOMENTUM"],
    "ADAUSD":  ["CRYPTO_MOMENTUM"],
}

_STRATEGIES: list[dict[str, Any]] = [
    {
        "id": "FOREX_DIRECIONAL",
        "label": "Forex Direcional",
        "icon": "📈",
        "description": "Segue a tendência do mercado. Melhor quando o preço tem direção clara.",
        "how_it_works": "Entra a favor da tendência usando EMA200 + confluência de RSI e momentum. Stop e TP dinâmicos por ATR.",
        "entry": "EMA200 direcional + RSI favorável + confluência ≥ 62%",
        "exit": "Trailing stop por ATR, TP dinâmico, close em resistência/suporte",
        "asset_types": ["forex"],
        "auto_routed": True,
        "risk_level": "moderado",
        "best_for": "Mercados com tendência definida (EURUSD, GBPUSD, USDJPY)",
        "avoid_when": "Mercado lateral prolongado sem direção clara",
    },
    {
        "id": "FOREX_LATERAL",
        "label": "Forex Lateral / Range",
        "icon": "↔️",
        "description": "Opera bounces dentro de um canal de preço.",
        "how_it_works": "Compra em suporte, vende em resistência. Precisa de rejeição estrutural confirmada pelo RSI.",
        "entry": "Preço em suporte/resistência + rejeição + confluência ≥ 58%",
        "exit": "TP no extremo oposto do range, SL curto atrás do nível",
        "asset_types": ["forex"],
        "auto_routed": True,
        "risk_level": "conservador",
        "best_for": "Pares sem tendência forte (USDCHF, USDCAD, AUDUSD)",
        "avoid_when": "Breakout forte — pode acumular perdas contra o movimento",
    },
    {
        "id": "CRYPTO_MOMENTUM",
        "label": "Crypto Momentum",
        "icon": "⚡",
        "description": "Busca explosões de preço com confirmação de volume alto.",
        "how_it_works": "Entra quando cripto ganha momentum com spike de volume. Stop largo, TP agressivo.",
        "entry": "Volume spike + momentum forte + confluência ≥ 65%",
        "exit": "Trailing largo por ATR, TP agressivo 1.8x",
        "asset_types": ["crypto"],
        "auto_routed": True,
        "risk_level": "agressivo",
        "best_for": "BTCUSD, ETHUSD em momentos de alta volatilidade",
        "avoid_when": "Mercado flat com baixo volume — gera falsas entradas",
    },
    {
        "id": "METAIS",
        "label": "Metais Preciosos",
        "icon": "🥇",
        "description": "Conservadora para ouro, prata e platina. Exige rejeição de nível.",
        "how_it_works": "Só entra quando há rejeição clara de suporte/resistência estrutural. Opera pouco mas com alta qualidade.",
        "entry": "Rejeição de nível estrutural + RSI + confluência ≥ 60%",
        "exit": "TP em próximo nível, trailing moderado, bloqueia RSI neutro",
        "asset_types": ["metais"],
        "auto_routed": True,
        "risk_level": "conservador",
        "best_for": "XAUUSD, XAGUSD — ativos com níveis técnicos fortes",
        "avoid_when": "Sem estrutura de preço definida",
    },
    {
        "id": "FIBONACCI_RETRACEMENT",
        "label": "Fibonacci Retracement",
        "icon": "🌀",
        "description": "Entrada em retrações de Fibonacci. Busca reversões em 38.2%, 50% e 61.8%.",
        "how_it_works": "Calcula níveis de Fibonacci do swing anterior. Entra quando o preço retrai até um nível-chave e mostra rejeição.",
        "entry": "Preço em nível Fibonacci (38.2/50/61.8%) + confluência técnica",
        "exit": "TP no topo/fundo do swing, SL abaixo do nível seguinte de Fibonacci",
        "asset_types": ["forex", "crypto", "metais"],
        "auto_routed": False,
        "risk_level": "moderado",
        "best_for": "Qualquer ativo com swings bem definidos",
        "avoid_when": "Mercado sem swings claros ou em consolidação apertada",
    },
    {
        "id": "BOLLINGER_SQUEEZE",
        "label": "Bollinger Squeeze",
        "icon": "💥",
        "description": "Breakout após compressão de volatilidade. Captura movimentos explosivos.",
        "how_it_works": "Detecta quando Bollinger Bands se comprimem (volatilidade baixa). Entra no breakout com confirmação de volume.",
        "entry": "Squeeze detectado + breakout + spike de volume + confluência ≥ 65%",
        "exit": "Trailing agressivo, TP na expansão da banda oposta",
        "asset_types": ["forex", "crypto"],
        "auto_routed": False,
        "risk_level": "agressivo",
        "best_for": "Momentos de baixa volatilidade que precedem movimentos fortes",
        "avoid_when": "Volatilidade já está alta — o squeeze já passou",
    },
    {
        "id": "PRICE_ACTION",
        "label": "Price Action Puro",
        "icon": "🕯️",
        "description": "Puro price action. Sem indicadores — só estrutura de preço e rejeição.",
        "how_it_works": "Analisa padrões de candles e rejeição em níveis estruturais. Ignora RSI e indicadores — confia na leitura do mercado.",
        "entry": "Rejeição estrutural confirmada + padrão de candle",
        "exit": "Close em nível oposto, trailing por estrutura",
        "asset_types": ["forex", "crypto", "metais"],
        "auto_routed": False,
        "risk_level": "moderado",
        "best_for": "Traders que confiam em leitura de gráfico limpo",
        "avoid_when": "Mercado sem níveis claros de suporte/resistência",
    },
]

_STRATEGY_PARAM_SCHEMA: dict[str, dict[str, dict]] = {
    "FOREX_DIRECIONAL": {
        "lot_multiplier":       {"label": "Multiplicador de lote",      "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "sl_multiplier":        {"label": "Multiplicador de SL",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.0},
        "tp_multiplier":        {"label": "Multiplicador de TP",        "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.25},
        "min_confidence":       {"label": "Confiança mínima (%)",       "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 62},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",       "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "max_reentry_count":    {"label": "Reentradas máx",             "type": "int",   "min": 0,   "max": 5,    "step": 1,    "default": 1},
        "block_on_neutral_rsi": {"label": "Bloquear RSI neutro",        "type": "bool",  "default": True},
    },
    "FOREX_LATERAL": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 0.75},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 0.90},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.10},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 58},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 0.75},
        "max_reentry_count":    {"label": "Reentradas máx",              "type": "int",   "min": 0,   "max": 5,    "step": 1,    "default": 0},
    },
    "CRYPTO_MOMENTUM": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 0.50},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.25},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.80},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 65},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.50},
        "require_volume_spike": {"label": "Exigir spike de volume",      "type": "bool",  "default": True},
    },
    "METAIS": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 0.50},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.15},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.35},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 60},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.25},
        "block_on_neutral_rsi": {"label": "Bloquear RSI neutro",         "type": "bool",  "default": True},
    },
    "FIBONACCI_RETRACEMENT": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.10},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.30},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 60},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "max_reentry_count":    {"label": "Reentradas máx",              "type": "int",   "min": 0,   "max": 5,    "step": 1,    "default": 1},
    },
    "BOLLINGER_SQUEEZE": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 0.80},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.25},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.60},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 65},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.50},
        "require_volume_spike": {"label": "Exigir spike de volume",      "type": "bool",  "default": True},
    },
    "PRICE_ACTION": {
        "lot_multiplier":       {"label": "Multiplicador de lote",       "type": "float", "min": 0.1, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "sl_multiplier":        {"label": "Multiplicador de SL",         "type": "float", "min": 0.5, "max": 3.0,  "step": 0.05, "default": 1.0},
        "tp_multiplier":        {"label": "Multiplicador de TP",         "type": "float", "min": 0.5, "max": 5.0,  "step": 0.05, "default": 1.25},
        "min_confidence":       {"label": "Confiança mínima (%)",        "type": "float", "min": 40,  "max": 95,   "step": 1,    "default": 55},
        "trailing_atr_factor":  {"label": "Fator trailing (ATR)",        "type": "float", "min": 0.5, "max": 3.0,  "step": 0.1,  "default": 1.0},
        "max_reentry_count":    {"label": "Reentradas máx",              "type": "int",   "min": 0,   "max": 5,    "step": 1,    "default": 1},
    },
}


def _read_strategy_overrides() -> dict[str, Any]:
    path = _DATA_DIR / _STRATEGY_FILE_NAME
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _write_strategy_overrides(data: dict[str, Any]) -> None:
    (_DATA_DIR / _STRATEGY_FILE_NAME).write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _symbol_history_stats() -> dict[str, dict[str, Any]]:
    """Retorna estatísticas do histórico de trades agrupadas por símbolo."""
    db = _db_path()
    if not db.exists():
        return {}
    try:
        with sqlite3.connect(db) as conn:
            rows = conn.execute("""
                SELECT
                    symbol,
                    COUNT(*) as total,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                    SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) as losses,
                    ROUND(SUM(pnl), 2) as total_pnl,
                    ROUND(AVG(pnl), 2) as avg_pnl,
                    ROUND(AVG(duration_minutes), 1) as avg_dur,
                    ROUND(MAX(pnl), 2) as best_trade,
                    ROUND(MIN(pnl), 2) as worst_trade
                FROM trade_metrics
                GROUP BY symbol
            """).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for r in rows:
            sym = r[0]
            total = int(r[1] or 0)
            wins = int(r[2] or 0)
            wr = round((wins / total * 100) if total > 0 else 0, 1)
            result[sym] = {
                "total_trades": total,
                "wins": wins,
                "losses": int(r[3] or 0),
                "win_rate": wr,
                "total_pnl": float(r[4] or 0),
                "avg_pnl": float(r[5] or 0),
                "avg_duration_min": float(r[6] or 0),
                "best_trade": float(r[7] or 0),
                "worst_trade": float(r[8] or 0),
            }
        return result
    except Exception:
        return {}


@app.get("/api/strategies")
def get_strategies() -> JSONResponse:
    """Retorna as estratégias disponíveis, parâmetros e overrides salvos."""
    overrides = _read_strategy_overrides()
    symbol_strategy = overrides.get("symbol_strategy")
    # Se nunca salvou, usa defaults inteligentes por ativo
    if not symbol_strategy:
        symbol_strategy = dict(_DEFAULT_SYMBOL_STRATEGY)
    history = _symbol_history_stats()
    return JSONResponse({
        "strategies": _STRATEGIES,
        "param_schema": _STRATEGY_PARAM_SCHEMA,
        "symbol_strategy": symbol_strategy,
        "strategy_params": overrides.get("strategy_params", {}),
        "history": history,
    })


@app.post("/api/strategies")
async def save_strategies(request: Request) -> JSONResponse:
    """Salva overrides: {symbol_strategy: {EURUSD: [ids]}, strategy_params: {id: {param: val}}}."""
    body = await request.json()
    valid_ids = {s["id"] for s in _STRATEGIES}
    clean: dict[str, Any] = {"symbol_strategy": {}, "strategy_params": {}}

    sym_strat = body.get("symbol_strategy", {})
    if isinstance(sym_strat, dict):
        for sym, strats in sym_strat.items():
            if isinstance(strats, list):
                clean["symbol_strategy"][str(sym)] = [s for s in strats if s in valid_ids]

    strat_params = body.get("strategy_params", {})
    if isinstance(strat_params, dict):
        for strat_id, params in strat_params.items():
            if strat_id not in valid_ids or not isinstance(params, dict):
                continue
            schema = _STRATEGY_PARAM_SCHEMA.get(strat_id, {})
            clean_params: dict[str, Any] = {}
            for k, v in params.items():
                if k not in schema:
                    continue
                s = schema[k]
                if s["type"] == "bool":
                    clean_params[k] = bool(v)
                elif s["type"] == "int":
                    clean_params[k] = max(s.get("min", 0), min(s.get("max", 999), int(v)))
                elif s["type"] == "float":
                    clean_params[k] = max(s.get("min", 0), min(s.get("max", 999), float(v)))
            clean["strategy_params"][strat_id] = clean_params

    _write_strategy_overrides(clean)

    # Gerar avaliação automaticamente
    history = _symbol_history_stats()
    evaluations = _evaluate_strategy_config(clean["symbol_strategy"], clean["strategy_params"], history)
    return JSONResponse({
        "ok": True,
        "message": "Estratégias salvas. Reinicie o bot para aplicar.",
        "evaluations": evaluations,
    })


_CRYPTO_SYMBOLS = {"BTCUSD", "ETHUSD", "BNBUSD", "XRPUSD", "ADAUSD"}
_METALS_SYMBOLS = {"XAUUSD", "XAGUSD", "XPTUSD"}

_STRATEGY_ASSET_MAP = {
    "FOREX_DIRECIONAL": {"ideal": ["EURUSD", "GBPUSD", "USDJPY"], "types": ["forex"]},
    "FOREX_LATERAL": {"ideal": ["USDCHF", "USDCAD", "AUDUSD", "NZDUSD"], "types": ["forex"]},
    "CRYPTO_MOMENTUM": {"ideal": ["BTCUSD", "ETHUSD"], "types": ["crypto"]},
    "METAIS": {"ideal": ["XAUUSD", "XAGUSD"], "types": ["metais"]},
    "FIBONACCI_RETRACEMENT": {"ideal": ["EURUSD", "GBPUSD", "XAUUSD"], "types": ["forex", "crypto", "metais"]},
    "BOLLINGER_SQUEEZE": {"ideal": ["GBPUSD", "BTCUSD", "ETHUSD"], "types": ["forex", "crypto"]},
    "PRICE_ACTION": {"ideal": ["EURUSD", "GBPUSD", "XAUUSD"], "types": ["forex", "crypto", "metais"]},
}


def _classify_sym_type(sym: str) -> str:
    if sym in _CRYPTO_SYMBOLS:
        return "crypto"
    if sym in _METALS_SYMBOLS:
        return "metais"
    return "forex"


def _evaluate_strategy_config(
    sym_strat: dict, strat_params: dict, history: dict
) -> list[dict]:
    """Gera parecer inteligente para cada símbolo com base no histórico real."""
    strat_map = {s["id"]: s for s in _STRATEGIES}
    evaluations: list[dict] = []

    forced = {sym: ids for sym, ids in sym_strat.items() if ids}
    if not forced:
        total_trades = sum(h.get("total_trades", 0) for h in history.values())
        total_pnl = sum(h.get("total_pnl", 0) for h in history.values())
        evaluations.append({
            "type": "info",
            "icon": "🤖",
            "title": "Modo automático ativo",
            "rating": "recomendado",
            "text": (
                f"O robô escolhe a melhor estratégia sozinho a cada ciclo. "
                f"Com base em {total_trades} trades realizados (PnL: ${total_pnl:+.2f}), "
                f"o modo automático continua sendo a melhor opção para quem não tem uma tese específica."
            ),
        })
        return evaluations

    for sym, ids in forced.items():
        sym_hist = history.get(sym, {})
        sym_type = _classify_sym_type(sym)

        for strat_id in ids:
            strat = strat_map.get(strat_id)
            if not strat:
                continue
            asset_map = _STRATEGY_ASSET_MAP.get(strat_id, {})

            # Compatibilidade
            type_ok = sym_type in asset_map.get("types", [])
            is_ideal = sym in asset_map.get("ideal", [])

            # Análise do histórico real
            ht = sym_hist.get("total_trades", 0)
            hw = sym_hist.get("wins", 0)
            hwr = sym_hist.get("win_rate", 0)
            hpnl = sym_hist.get("total_pnl", 0)
            havg = sym_hist.get("avg_pnl", 0)
            hbest = sym_hist.get("best_trade", 0)
            hworst = sym_hist.get("worst_trade", 0)

            # Montar parecer
            lines: list[str] = []

            # 1. Compatibilidade
            if not type_ok:
                rating = "arriscado"
                icon = "🔴"
                lines.append(f"⚠️ INCOMPATÍVEL: {strat['label']} é para {', '.join(asset_map.get('types', []))} — {sym} é {sym_type}.")
                lines.append("Usar esta estratégia neste ativo vai gerar sinais incorretos e provavelmente perdas.")
            elif is_ideal:
                rating = "excelente"
                icon = "🟢"
                lines.append(f"✅ COMBINAÇÃO IDEAL: {sym} é um dos melhores ativos para {strat['label']}.")
            else:
                rating = "bom"
                icon = "🟡"
                lines.append(f"👍 COMPATÍVEL: {strat['label']} funciona em {sym_type}, mas {sym} não é o ativo ideal.")

            # 2. Histórico real
            if ht > 0:
                lines.append("")
                lines.append(f"📊 HISTÓRICO REAL de {sym} ({ht} trades):")
                pnl_color = "positivo" if hpnl >= 0 else "negativo"
                lines.append(f"  • Win rate: {hwr}% ({hw}/{ht})")
                lines.append(f"  • PnL total: ${hpnl:+.2f} ({pnl_color})")
                lines.append(f"  • PnL médio por trade: ${havg:+.2f}")
                lines.append(f"  • Melhor trade: ${hbest:+.2f} | Pior: ${hworst:+.2f}")

                # Parecer inteligente baseado nos dados
                lines.append("")
                if hpnl > 0 and hwr >= 55:
                    lines.append(f"🧠 ANÁLISE: {sym} está performando bem (WR {hwr}%, PnL +${hpnl:.2f}). "
                                 f"A estratégia {strat['label']} pode manter ou melhorar esses resultados.")
                elif hpnl > 0 and hwr < 55:
                    lines.append(f"🧠 ANÁLISE: {sym} tem PnL positivo mas win rate baixo ({hwr}%). "
                                 f"Os ganhos dependem de poucos trades grandes. {strat['label']} pode ajudar a estabilizar.")
                elif hpnl <= 0 and hwr >= 45:
                    lines.append(f"🧠 ANÁLISE: {sym} tem win rate razoável ({hwr}%) mas PnL negativo (${hpnl:.2f}). "
                                 f"O problema pode estar no tamanho dos losses. {strat['label']} com stops mais curtos pode ajudar.")
                else:
                    lines.append(f"🧠 ANÁLISE: {sym} está com dificuldade (WR {hwr}%, PnL ${hpnl:.2f}). "
                                 f"Considere não forçar estratégia neste par e deixar o modo automático decidir.")
                    if rating != "arriscado":
                        rating = "atenção"
                        icon = "🟠"
            else:
                lines.append("")
                lines.append(f"📊 Sem histórico de trades para {sym}. "
                             "A avaliação é baseada apenas na compatibilidade técnica.")

            # 3. Como funciona
            lines.append("")
            lines.append(f"⚙️ COMO FUNCIONA: {strat.get('how_it_works', '')}")
            lines.append(f"  • Entrada: {strat.get('entry', '—')}")
            lines.append(f"  • Saída: {strat.get('exit', '—')}")

            # 4. Parâmetros customizados
            schema = _STRATEGY_PARAM_SCHEMA.get(strat_id, {})
            params = strat_params.get(strat_id, {})
            param_notes = []
            for k, s in schema.items():
                val = params.get(k, s["default"])
                if val != s["default"]:
                    param_notes.append(f"{s['label']}: {val} (padrão: {s['default']})")
            if param_notes:
                lines.append("")
                lines.append("🔧 AJUSTES PERSONALIZADOS:")
                for pn in param_notes:
                    lines.append(f"  • {pn}")

            evaluations.append({
                "type": "evaluation",
                "icon": icon,
                "symbol": sym,
                "strategy": strat["label"],
                "strategy_id": strat_id,
                "title": f"{sym} → {strat['label']}",
                "rating": rating,
                "risk_level": strat.get("risk_level", "moderado"),
                "asset_compatible": type_ok,
                "text": "\n".join(lines),
                "history": sym_hist if ht > 0 else None,
            })

    return evaluations


@app.post("/api/strategies/evaluate")
async def evaluate_strategies(request: Request) -> JSONResponse:
    """Avalia a configuração de estratégias e retorna parecer de performance."""
    body = await request.json()
    sym_strat = body.get("symbol_strategy", {})
    strat_params = body.get("strategy_params", {})
    history = _symbol_history_stats()
    evaluations = _evaluate_strategy_config(sym_strat, strat_params, history)
    return JSONResponse({"ok": True, "evaluations": evaluations})


@app.post("/api/strategies/reset")
def reset_strategies() -> JSONResponse:
    path = _DATA_DIR / _STRATEGY_FILE_NAME
    if path.exists():
        path.unlink()
    return JSONResponse({"ok": True, "message": "Estratégias resetadas para automático."})



@app.get("/api/snapshot")
def get_snapshot() -> JSONResponse:
    """Retorna tudo que o dashboard precisa em uma única chamada."""
    now = datetime.now(tz=UTC)
    # Usar janela de 24h para capturar toda a sessão de trading independente do fuso
    since = (now - timedelta(hours=24)).isoformat()

    state = _read_state()
    status = _read_status()
    last_snapshot = state.get("last_status_snapshot") or status or {}
    session_start = state.get("session_start_balance")
    current_balance = last_snapshot.get("balance", 0.0)

    # PnL de sessão calculado do saldo atual vs início
    session_pnl = round(current_balance - float(session_start or current_balance), 2)

    summary = _session_summary_since(since)
    events = _runtime_events(60)
    trades = _trades_since(since, 200)
    open_pos = _open_positions()
    pause_state = _infer_pause_state(events)

    # Último cycle_id registrado nos eventos para inferir se o bot está vivo
    last_event_ts = events[0]["timestamp"] if events else None

    return JSONResponse({
        "generated_at": now.isoformat(),
        "operational": {
            "cycle_counter": last_snapshot.get("cycle_counter", 0),
            "balance": current_balance,
            "equity": last_snapshot.get("equity", current_balance),
            "profit_floating": last_snapshot.get("profit", 0.0),
            "session_start_balance": session_start,
            "session_pnl": session_pnl,
            "open_positions": last_snapshot.get("open_positions", len(open_pos)),
            "last_event_ts": last_event_ts,
        },
        "session": summary,
        "pause": pause_state,
        "open_positions": open_pos,
        "trades": trades,
        "events": events[:40],
    })


@app.get("/api/trades")
def get_trades(limit: int = 200) -> JSONResponse:
    since = (datetime.now(tz=UTC) - timedelta(hours=24)).isoformat()
    return JSONResponse({"trades": _trades_since(since, limit)})





@app.get("/api/events")
def get_events(limit: int = 60) -> JSONResponse:
    return JSONResponse({"events": _runtime_events(limit)})


# ---------------------------------------------------------------------------
# Relatório Inteligente
# ---------------------------------------------------------------------------

def _report_trades_in_range(since_iso: str, until_iso: str) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT symbol, direction, lot_size, entry_price, exit_price,
                          pnl, pnl_pct, duration_minutes, exit_reason, timestamp
                   FROM trade_metrics WHERE timestamp >= ? AND timestamp < ?
                   ORDER BY timestamp""",
                (since_iso, until_iso),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _report_decisions_in_range(since_iso: str, until_iso: str) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT symbol, signal, reason, opportunity_score, market_status,
                          strategy_name, decided_at, market_regime
                   FROM canonical_decisions WHERE decided_at >= ? AND decided_at < ?""",
                (since_iso, until_iso),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _report_features_in_range(since_iso: str, until_iso: str) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT symbol, rsi_value, atr_pct, volume_ratio, trend,
                          market_regime, confluence_score, signal, confidence,
                          near_key_level, rejection_signal, captured_at
                   FROM decision_feature_snapshots WHERE captured_at >= ? AND captured_at < ?""",
                (since_iso, until_iso),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _report_events_in_range(since_iso: str, until_iso: str) -> list[dict[str, Any]]:
    db = _db_path()
    if not db.exists():
        return []
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT event_type, timestamp, symbol, payload
                   FROM runtime_events WHERE timestamp >= ? AND timestamp < ?
                   ORDER BY timestamp""",
                (since_iso, until_iso),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _build_report(period: str) -> dict[str, Any]:
    """Monta relatório completo para o período solicitado."""
    now = datetime.now(tz=UTC)
    until = now.isoformat()

    period_map = {
        "today": timedelta(hours=24),
        "week": timedelta(days=7),
        "month": timedelta(days=30),
        "total": timedelta(days=365 * 5),
    }
    delta = period_map.get(period, timedelta(hours=24))
    since = (now - delta).isoformat()

    # Período anterior (mesma duração) para comparação
    prev_since = (now - delta * 2).isoformat()
    prev_until = since

    trades = _report_trades_in_range(since, until)
    prev_trades = _report_trades_in_range(prev_since, prev_until)
    decisions = _report_decisions_in_range(since, until)
    features = _report_features_in_range(since, until)
    events = _report_events_in_range(since, until)

    report: dict[str, Any] = {
        "period": period,
        "generated_at": now.isoformat(),
        "range": {"since": since, "until": until},
    }

    # ── 1) Performance ────────────────────────────────────────────────
    report["performance"] = _calc_performance(trades)
    report["prev_performance"] = _calc_performance(prev_trades)

    # ── 2) Performance por símbolo ────────────────────────────────────
    report["by_symbol"] = _calc_by_symbol(trades)

    # ── 3) Mapa de calor por horário ──────────────────────────────────
    report["heatmap"] = _calc_heatmap(trades)

    # ── 4) O que está aprendendo ──────────────────────────────────────
    report["learning"] = _calc_learning(trades, decisions, features, events)

    # ── 5) Recomendações ──────────────────────────────────────────────
    report["recommendations"] = _calc_recommendations(trades, decisions, features, report)

    # ── 6) Comparação ─────────────────────────────────────────────────
    report["comparison"] = _calc_comparison(report["performance"], report["prev_performance"])

    # ── 7) Salvar relatório ───────────────────────────────────────────
    _save_report(report)

    return report


def _calc_performance(trades: list[dict]) -> dict[str, Any]:
    if not trades:
        return {
            "total_trades": 0, "pnl": 0, "avg_pnl": 0, "profit_factor": 0,
            "avg_rr": 0, "best_trade": 0, "worst_trade": 0,
            "max_win_streak": 0, "max_loss_streak": 0,
            "avg_duration": 0, "win_rate": 0, "wins": 0, "losses": 0,
            "total_gained": 0, "total_lost": 0,
        }
    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    total_gained = sum(wins) if wins else 0
    total_lost = abs(sum(losses)) if losses else 0
    profit_factor = round(total_gained / max(total_lost, 0.01), 2)
    avg_win = (sum(wins) / len(wins)) if wins else 0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0
    avg_rr = round(avg_win / max(avg_loss, 0.01), 2)

    # Streaks
    max_win = max_loss = cur_win = cur_loss = 0
    for p in pnls:
        if p > 0:
            cur_win += 1; cur_loss = 0
            max_win = max(max_win, cur_win)
        else:
            cur_loss += 1; cur_win = 0
            max_loss = max(max_loss, cur_loss)

    durations = [t["duration_minutes"] for t in trades if t.get("duration_minutes")]
    return {
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / max(len(trades), 1) * 100, 1),
        "pnl": round(sum(pnls), 2),
        "avg_pnl": round(sum(pnls) / len(pnls), 2),
        "profit_factor": profit_factor,
        "avg_rr": avg_rr,
        "best_trade": round(max(pnls), 2),
        "worst_trade": round(min(pnls), 2),
        "max_win_streak": max_win,
        "max_loss_streak": max_loss,
        "avg_duration": round(sum(durations) / max(len(durations), 1), 1),
        "total_gained": round(total_gained, 2),
        "total_lost": round(total_lost, 2),
    }


def _calc_by_symbol(trades: list[dict]) -> list[dict[str, Any]]:
    from collections import defaultdict
    buckets: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        buckets[t["symbol"]].append(t["pnl"])
    result = []
    for sym, pnls in sorted(buckets.items(), key=lambda x: sum(x[1]), reverse=True):
        wins = [p for p in pnls if p > 0]
        result.append({
            "symbol": sym,
            "trades": len(pnls),
            "pnl": round(sum(pnls), 2),
            "win_rate": round(len(wins) / max(len(pnls), 1) * 100, 1),
            "best": round(max(pnls), 2),
            "worst": round(min(pnls), 2),
            "avg_pnl": round(sum(pnls) / len(pnls), 2),
        })
    return result


def _calc_heatmap(trades: list[dict]) -> dict[str, Any]:
    """PnL por hora UTC."""
    hours: dict[int, list[float]] = {h: [] for h in range(24)}
    for t in trades:
        try:
            ts = datetime.fromisoformat(str(t["timestamp"]))
            hours[ts.hour].append(t["pnl"])
        except Exception:
            pass
    result = {}
    for h, pnls in hours.items():
        if pnls:
            result[str(h)] = {
                "trades": len(pnls),
                "pnl": round(sum(pnls), 2),
                "win_rate": round(len([p for p in pnls if p > 0]) / len(pnls) * 100, 1),
            }
    return result


# ── Tradução de termos internos para linguagem amigável ─────────────
_REGIME_LABELS = {
    "ranging": "Lateral", "trending": "Tendência", "volatile": "Volátil",
    "unknown": "Indefinido",
}

_EXIT_LABELS = {
    "support_level": "Nível de suporte",
    "resistance_level": "Nível de resistência",
    "trailing_stop": "Stop móvel",
    "sl": "Stop loss",
    "tp": "Take profit",
    "GHOST_CLOSE_supp": "Fechamento em suporte",
    "GHOST_CLOSE_resi": "Fechamento em resistência",
    "GHOST_CLOSE_trai": "Fechamento por stop móvel",
}

_GATE_LABELS = {
    "deterioracao": "Proteção por queda de desempenho",
    "exposicao_correlacionada": "Limite de exposição correlacionada",
    "orcamento_sessao": "Orçamento da sessão esgotado",
    "orcamento": "Orçamento esgotado",
    "setup": "Estratégia em cooldown",
    "limite de posições por símbolo atingido": "Limite de posições por ativo",
    "mercado fechado para o símbolo": "Mercado fechado",
}


def _humanize_exit(raw: str) -> str:
    for code, label in _EXIT_LABELS.items():
        if raw.startswith(code) or raw.startswith(f"[{code.lower()}"):
            return label
    if raw.startswith("["):
        inner = raw.strip("[]").split()[0]
        return _EXIT_LABELS.get(inner, inner.replace("_", " ").capitalize())
    return raw.replace("_", " ").capitalize()


def _humanize_gate(raw: str) -> str:
    for code, label in _GATE_LABELS.items():
        if raw.startswith(code):
            return label
    return raw.replace("_", " ").capitalize()


def _humanize_regime(raw: str) -> str:
    return _REGIME_LABELS.get(raw, raw.replace("_", " ").capitalize())


def _calc_learning(
    trades: list[dict],
    decisions: list[dict],
    features: list[dict],
    events: list[dict],
) -> list[dict[str, Any]]:
    """Extrai insights do que o bot está aprendendo."""
    insights = []

    # 1) Análise de regimes de mercado detectados
    regime_counts: dict[str, int] = {}
    for d in decisions:
        r = d.get("market_regime") or "unknown"
        regime_counts[r] = regime_counts.get(r, 0) + 1
    total_decisions = len(decisions) or 1
    if regime_counts:
        dominant = max(regime_counts, key=regime_counts.get)  # type: ignore[arg-type]
        dominant_pct = round(regime_counts[dominant] / total_decisions * 100, 1)
        regime_text = ", ".join(f"{_humanize_regime(k)}: {round(v / total_decisions * 100)}%" for k, v in sorted(regime_counts.items(), key=lambda x: -x[1])[:4])
        insights.append({
            "icon": "🧭",
            "title": "Regimes de mercado detectados",
            "text": f"Regime dominante: {_humanize_regime(dominant)} ({dominant_pct}%). Distribuição: {regime_text}.",
            "category": "regime",
        })

    # 2) Sinais que viraram trade vs rejeitados
    signal_counts: dict[str, int] = {}
    for d in decisions:
        s = d.get("signal") or "neutral"
        signal_counts[s] = signal_counts.get(s, 0) + 1
    neutral_pct = round(signal_counts.get("neutral", 0) / total_decisions * 100, 1)
    buy_pct = round(signal_counts.get("buy", 0) / total_decisions * 100, 1)
    sell_pct = round(signal_counts.get("sell", 0) / total_decisions * 100, 1)
    insights.append({
        "icon": "📡",
        "title": "Distribuição de sinais",
        "text": f"Neutro: {neutral_pct}% | Compra: {buy_pct}% | Venda: {sell_pct}%. "
                f"O bot analisou {total_decisions:,} decisões no período e executou {len(trades)} trades.",
        "category": "signals",
    })

    # 3) Motivos de saída dominantes
    exit_counts: dict[str, int] = {}
    for t in trades:
        reason = t.get("exit_reason") or "unknown"
        exit_counts[reason] = exit_counts.get(reason, 0) + 1
    if exit_counts:
        exit_sorted = sorted(exit_counts.items(), key=lambda x: -x[1])[:5]
        exit_text = ", ".join(f"{_humanize_exit(k)} ({v}x)" for k, v in exit_sorted)
        insights.append({
            "icon": "🚪",
            "title": "Motivos de saída mais frequentes",
            "text": exit_text,
            "category": "exits",
        })

    # 4) Confiança média dos sinais executados vs rejeitados
    conf_exec = [f["confidence"] for f in features if f.get("signal") in ("buy", "sell") and f.get("confidence")]
    conf_all = [f["confidence"] for f in features if f.get("confidence")]
    if conf_exec and conf_all:
        insights.append({
            "icon": "🎯",
            "title": "Nível de confiança",
            "text": f"Confiança média geral: {round(sum(conf_all) / len(conf_all), 1)}. "
                    f"Confiança média dos sinais ativos: {round(sum(conf_exec) / len(conf_exec), 1)}. "
                    f"O bot está sendo {'seletivo' if sum(conf_exec) / len(conf_exec) > 55 else 'agressivo'} na filtragem.",
            "category": "confidence",
        })

    # 5) Gates/bloqueios mais acionados
    block_counts: dict[str, int] = {}
    for ev in events:
        if ev.get("event_type") == "entry_blocked":
            try:
                payload = json.loads(ev["payload"]) if isinstance(ev["payload"], str) else (ev["payload"] or {})
                reason = payload.get("reason", "unknown")
                block_counts[reason] = block_counts.get(reason, 0) + 1
            except Exception:
                pass
    if block_counts:
        block_sorted = sorted(block_counts.items(), key=lambda x: -x[1])[:5]
        block_text = ", ".join(f"{_humanize_gate(k)} ({v}x)" for k, v in block_sorted)
        insights.append({
            "icon": "🛡️",
            "title": "Proteções mais acionadas",
            "text": f"{block_text}. A camada de risco está funcionando corretamente.",
            "category": "gates",
        })

    # 6) Análise de volatilidade média (ATR)
    atr_vals = [f["atr_pct"] for f in features if f.get("atr_pct") and f["atr_pct"] > 0]
    if atr_vals:
        avg_atr = round(sum(atr_vals) / len(atr_vals), 4)
        insights.append({
            "icon": "📊",
            "title": "Volatilidade média do mercado",
            "text": f"ATR médio: {avg_atr}%. "
                    f"{'Alta volatilidade — bom para tendências, cuidado com stops curtos.' if avg_atr > 0.5 else 'Volatilidade moderada — bom para ranges e scalping.'}",
            "category": "volatility",
        })

    return insights


def _calc_recommendations(
    trades: list[dict],
    decisions: list[dict],
    features: list[dict],
    report: dict,
) -> list[dict[str, Any]]:
    """Gera recomendações acionáveis baseadas nos dados."""
    recs = []
    perf = report.get("performance", {})
    by_sym = report.get("by_symbol", [])

    # 1) Win rate baixo
    wr = perf.get("win_rate", 0)
    if wr < 45 and perf.get("total_trades", 0) >= 5:
        recs.append({
            "icon": "⚠️",
            "priority": "alta",
            "title": "Win rate abaixo de 45%",
            "text": f"Win rate atual: {wr}%. Sugestão: aumentar a exigência de confiança do bot ou restringir os filtros de entrada.",
        })
    elif wr >= 55:
        recs.append({
            "icon": "✅",
            "priority": "info",
            "title": "Win rate saudável",
            "text": f"Win rate de {wr}% está acima da média. Mantenha a configuração atual.",
        })

    # 2) Profit factor
    pf = perf.get("profit_factor", 0)
    if pf < 1.0 and perf.get("total_trades", 0) >= 5:
        recs.append({
            "icon": "🔴",
            "priority": "alta",
            "title": "Profit factor abaixo de 1",
            "text": f"Profit factor: {pf}. O bot está perdendo mais do que ganha. Revise os níveis de proteção e alvos de lucro.",
        })
    elif pf >= 1.5:
        recs.append({
            "icon": "💰",
            "priority": "info",
            "title": "Profit factor excelente",
            "text": f"Profit factor: {pf}. Para cada $1 perdido, o bot ganha ${pf:.2f}.",
        })

    # 3) Sequência de perdas
    max_loss_streak = perf.get("max_loss_streak", 0)
    if max_loss_streak >= 4:
        recs.append({
            "icon": "🔥",
            "priority": "média",
            "title": f"Sequência de {max_loss_streak} perdas seguidas",
            "text": "Isso indica possível desalinhamento com o mercado. Recomendado pausar operações após 3 perdas consecutivas.",
        })

    # 4) Símbolos com prejuízo
    losers = [s for s in by_sym if s["pnl"] < -20 and s["trades"] >= 3]
    for l_sym in losers:
        recs.append({
            "icon": "📉",
            "priority": "média",
            "title": f"{l_sym['symbol']} está negativo (${l_sym['pnl']:.0f})",
            "text": f"{l_sym['trades']} operações com taxa de acerto de {l_sym['win_rate']}%. Considere desativar esse ativo ou trocar a estratégia utilizada.",
        })

    # 5) Duração média muito curta (scalping forçado)
    avg_dur = perf.get("avg_duration", 0)
    if avg_dur < 2 and perf.get("total_trades", 0) >= 5:
        recs.append({
            "icon": "⏱️",
            "priority": "média",
            "title": "Trades muito curtos (scalping involuntário)",
            "text": f"Duração média: {avg_dur:.1f} min. Pode indicar que os níveis de proteção estão muito próximos do ponto de entrada.",
        })

    # 6) Horários ruins
    heatmap = report.get("heatmap", {})
    bad_hours = [h for h, v in heatmap.items() if v["pnl"] < -30 and v["trades"] >= 3]
    if bad_hours:
        hours_str = ", ".join(f"{h}h UTC" for h in sorted(bad_hours))
        recs.append({
            "icon": "🕐",
            "priority": "média",
            "title": "Horários com prejuízo recorrente",
            "text": f"Horários com mais perdas: {hours_str}. Considere evitar operar nesses horários ou restringir os ativos nessas janelas.",
        })

    if not recs:
        recs.append({
            "icon": "👍",
            "priority": "info",
            "title": "Sem alertas críticos",
            "text": "Os indicadores estão dentro de faixas aceitáveis. Continue monitorando.",
        })

    return recs


def _calc_comparison(current: dict, previous: dict) -> list[dict[str, Any]]:
    """Compara performance atual vs período anterior."""
    comparisons = []
    if not previous.get("total_trades"):
        comparisons.append({
            "metric": "first_period",
            "label": "Primeiro relatório",
            "text": "Sem dados do período anterior para comparação.",
            "direction": "neutral",
        })
        return comparisons

    metrics = [
        ("pnl", "PnL Total", "$", True),
        ("win_rate", "Win Rate", "%", True),
        ("profit_factor", "Profit Factor", "x", True),
        ("avg_rr", "Risk:Reward Médio", "x", True),
        ("avg_duration", "Duração Média", " min", False),
        ("max_loss_streak", "Maior Sequência de Perdas", "", False),
    ]

    for key, label, suffix, higher_better in metrics:
        curr_val = current.get(key, 0)
        prev_val = previous.get(key, 0)
        diff = curr_val - prev_val
        if abs(diff) < 0.01:
            direction = "neutral"
        elif (diff > 0 and higher_better) or (diff < 0 and not higher_better):
            direction = "improved"
        else:
            direction = "worsened"
        comparisons.append({
            "metric": key,
            "label": label,
            "current": curr_val,
            "previous": prev_val,
            "diff": round(diff, 2),
            "suffix": suffix,
            "direction": direction,
        })

    return comparisons


def _save_report(report: dict) -> None:
    """Salva relatório em data/reports/ se o último do mesmo período tiver mais de 5 min."""
    reports_dir = _DATA_DIR / "reports"
    reports_dir.mkdir(exist_ok=True)
    period = report.get("period", "today")
    existing = sorted(reports_dir.glob(f"report_{period}_*.json"), reverse=True)
    if existing:
        try:
            last_data = json.loads(existing[0].read_text(encoding="utf-8"))
            last_ts = datetime.fromisoformat(last_data["generated_at"])
            if (datetime.now(tz=UTC) - last_ts) < timedelta(minutes=5):
                return  # muito recente, não salvar duplicata
        except Exception:
            pass
    filename = f"report_{period}_{datetime.now(tz=UTC).strftime('%Y%m%d_%H%M%S')}.json"
    (reports_dir / filename).write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def _get_last_report(period: str) -> dict[str, Any] | None:
    """Retorna o último relatório salvo do mesmo período."""
    reports_dir = _DATA_DIR / "reports"
    if not reports_dir.exists():
        return None
    files = sorted(reports_dir.glob(f"report_{period}_*.json"), reverse=True)
    if not files:
        return None
    try:
        return json.loads(files[0].read_text(encoding="utf-8"))
    except Exception:
        return None


@app.get("/api/report")
def get_report(period: str = "today") -> JSONResponse:
    """Gera relatório inteligente do período."""
    if period not in ("today", "week", "month", "total"):
        period = "today"
    report = _build_report(period)
    last = _get_last_report(period)
    report["has_previous_report"] = last is not None
    # Recalcula comparação usando último relatório salvo (se existir)
    if last and last.get("performance", {}).get("total_trades"):
        report["comparison"] = _calc_comparison(report["performance"], last["performance"])
    return JSONResponse(report)


@app.get("/api/reports/history")
def get_reports_history() -> JSONResponse:
    """Lista todos os relatórios salvos."""
    reports_dir = _DATA_DIR / "reports"
    if not reports_dir.exists():
        return JSONResponse([])
    items = []
    for f in sorted(reports_dir.glob("report_*.json"), reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            perf = data.get("performance", {})
            items.append({
                "filename": f.name,
                "period": data.get("period", "?"),
                "generated_at": data.get("generated_at", ""),
                "total_trades": perf.get("total_trades", 0),
                "pnl": perf.get("pnl", 0),
                "win_rate": perf.get("win_rate", 0),
            })
        except Exception:
            pass
    return JSONResponse(items)


@app.get("/api/reports/download/{filename}")
def download_report(filename: str) -> JSONResponse:
    """Retorna o conteúdo completo de um relatório salvo."""
    import re as _re
    if not _re.match(r'^report_[a-z]+_\d{8}_\d{6}\.json$', filename):
        return JSONResponse({"error": "nome inválido"}, status_code=400)
    path = _DATA_DIR / "reports" / filename
    if not path.exists():
        return JSONResponse({"error": "não encontrado"}, status_code=404)
    data = json.loads(path.read_text(encoding="utf-8"))
    return JSONResponse(data)


@app.delete("/api/reports/{filename}")
def delete_report(filename: str) -> JSONResponse:
    """Exclui um relatório salvo."""
    import re as _re
    if not _re.match(r'^report_[a-z]+_\d{8}_\d{6}\.json$', filename):
        return JSONResponse({"error": "nome inválido"}, status_code=400)
    path = _DATA_DIR / "reports" / filename
    if not path.exists():
        return JSONResponse({"error": "não encontrado"}, status_code=404)
    path.unlink()
    return JSONResponse({"ok": True, "message": "Relatório excluído."})


# ---------------------------------------------------------------------------
# Static files e SPA fallback
# ---------------------------------------------------------------------------

@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Entrypoint standalone
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="Vuno Trader Dashboard")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).parent.parent.parent / "data", help="Diretório de dados do projeto")
    parser.add_argument("--host", default="127.0.0.1", help="Interface de escuta")
    parser.add_argument("--port", type=int, default=8080, help="Porta de escuta")
    args = parser.parse_args()

    configure(args.data_dir)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
