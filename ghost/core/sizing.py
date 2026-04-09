"""Este módulo faz cálculo de lote e SOROS adaptativo e não acessa MT5 nem decide sinal de entrada.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ghost.config import settings as _cfg
from ghost.config.settings import (
    REENTRY_MAX_COUNT,
    REENTRY_MULTIPLIER,
    SOROS_ENABLED,
    get_symbol_settings,
)
from ghost.core.models import AssetType, SizingResult


@dataclass(frozen=True)
class SizingProfile:
    """Representa o perfil de sizing aplicável a um símbolo."""

    symbol: str
    asset_type: AssetType
    use_soros: bool
    soros_multiplier: float
    max_lot: float
    category: str


class AdaptiveSizingProtocol(Protocol):
    """Contrato mínimo do módulo adaptativo consumido pelo sizing."""

    def get_sizing_profile(self, symbol: str) -> SizingProfile: ...


class NoOpAdaptiveSizing:
    """Implementação neutra que usa somente a configuração estática do símbolo."""

    def get_sizing_profile(self, symbol: str) -> SizingProfile:
        """Retorna um perfil de sizing baseado apenas nas configurações estáticas.

        Parâmetros:
            symbol: Símbolo cujo perfil deve ser montado.

        Retorno:
            Um perfil de sizing seguro e sem adaptação dinâmica.
        """
        symbol_settings = get_symbol_settings(symbol)
        return SizingProfile(
            symbol=symbol,
            asset_type=symbol_settings.asset_type,
            use_soros=SOROS_ENABLED and symbol_settings.use_soros,
            soros_multiplier=1.2 if symbol_settings.use_soros else 1.0,
            max_lot=max(symbol_settings.max_lot, _cfg.INITIAL_LOT),
            category="default",
        )


def resolve_lot_from_tiers(account_balance: float) -> tuple[float, str]:
    """Seleciona o lote adequado para o saldo atual via tabela de camadas progressivas.

    Quando PROGRESSIVE_LOT_MODE=True, percorre LOT_TIERS do maior saldo para
    o menor e retorna o lote do primeiro tier cujo saldo_minimo <= account_balance.
    Quando False, retorna sempre INITIAL_LOT.

    Tabela padrão de camadas (editável via config_override.json):
        R$0–500      → 0.01 lot  (~R$3 de risco/trade com SL=60pts)
        R$500–1000   → 0.03 lot  (~R$9 de risco/trade)
        R$1000–2000  → 0.05 lot  (~R$15 de risco/trade)
        R$2000–5000  → 0.10 lot  (~R$30 de risco/trade)
        R$5000–10000 → 0.25 lot  (~R$75 de risco/trade)
        R$10000+     → 0.50 lot  (~R$150 de risco/trade)

    Parâmetros:
        account_balance: Saldo atual da conta em moeda local.

    Retorno:
        Tupla (lot_size, motivo) com o lote selecionado e descrição do tier ativo.
    """
    if not getattr(_cfg, "PROGRESSIVE_LOT_MODE", True):
        return _cfg.INITIAL_LOT, f"modo fixo ativo: lote={_cfg.INITIAL_LOT}"

    tiers: list[tuple[float, float]] = getattr(_cfg, "LOT_TIERS", [])
    if not tiers:
        return _cfg.INITIAL_LOT, "sem camadas configuradas; usando lote inicial"

    # Ordena decrescente por saldo mínimo — pega o tier mais alto elegível
    sorted_tiers = sorted(tiers, key=lambda t: t[0], reverse=True)
    for min_balance, lot in sorted_tiers:
        if account_balance >= min_balance:
            return lot, f"camada progressiva: saldo R${account_balance:.0f} → lote {lot}"

    # Fallback: usa o menor tier definido
    fallback_lot = sorted_tiers[-1][1]
    return fallback_lot, f"abaixo do menor tier; usando lote mínimo {fallback_lot}"


def estimate_contract_multiplier(symbol: str, asset_type: AssetType) -> float:
    """Estima o multiplicador do contrato para cálculo de risco.

    Parâmetros:
        symbol: Símbolo negociado.
        asset_type: Classe do ativo.

    Retorno:
        O multiplicador aproximado do contrato usado no cap de risco.
    """
    if asset_type == AssetType.CRYPTO or symbol.startswith("BTC"):
        return 1.0
    return 100000.0


def calculate_risk_capped_lot(
    account_balance: float,
    stop_distance: float,
    contract_multiplier: float,
    max_lot: float,
) -> float:
    """Calcula o lote máximo permitido pelo risco nominal do trade.

    Parâmetros:
        account_balance: Saldo atual da conta.
        stop_distance: Distância do stop em preço.
        contract_multiplier: Multiplicador do contrato do ativo.
        max_lot: Cap absoluto configurado para o símbolo.

    Retorno:
        O lote máximo permitido pela regra de risco configurada.
    """
    if account_balance <= 0 or stop_distance <= 0:
        return max_lot
    account_risk_value = account_balance * (_cfg.MAX_RISK_PER_TRADE_PCT / 100.0)
    raw_lot = account_risk_value / (stop_distance * contract_multiplier)
    return max(0.0, min(raw_lot, max_lot))


def calculate_lot_size(
    symbol: str,
    asset_type: AssetType,
    account_balance: float,
    stop_distance: float,
    accumulated_profit: float = 0.0,
    reentry_count: int = 0,
    adaptive_sizing: AdaptiveSizingProtocol | None = None,
) -> SizingResult:
    """Calcula o lote final respeitando camadas progressivas, reentrada, SOROS e cap de risco.

    Fluxo de decisão:
      1. Lote base via camadas progressivas de banca (LOT_TIERS) ou INITIAL_LOT fixo.
      2. Multiplica pelo nível de reentrada se reentry_count > 0.
      3. Aplica SOROS composto se habilitado e há lucro acumulado.
      4. Limita pelo cap do ativo (max_lot).
      5. Limita pelo cap de risco por trade (MAX_RISK_PER_TRADE_PCT).

    Parâmetros:
        symbol: Símbolo negociado.
        asset_type: Classe do ativo.
        account_balance: Saldo atual da conta.
        stop_distance: Distância do stop loss em preço.
        accumulated_profit: Lucro acumulado elegível para SOROS.
        reentry_count: Número de reentradas já executadas para o setup atual.
        adaptive_sizing: Implementação opcional do sizing adaptativo.

    Retorno:
        Um objeto SizingResult com o lote final e os motivos do cálculo.
    """
    adaptive_sizing = adaptive_sizing or NoOpAdaptiveSizing()
    profile = adaptive_sizing.get_sizing_profile(symbol)
    contract_multiplier = estimate_contract_multiplier(symbol, asset_type)
    risk_capped_lot = calculate_risk_capped_lot(
        account_balance=account_balance,
        stop_distance=stop_distance,
        contract_multiplier=contract_multiplier,
        max_lot=profile.max_lot,
    )

    # ── 1. Lote base: camada progressiva OU fixo ─────────────────────────────
    base_lot, tier_reason = resolve_lot_from_tiers(account_balance)

    soros_applied = False
    capped_by_asset = False
    reason = tier_reason
    lot_size = base_lot

    # ── 2. Reentrada ──────────────────────────────────────────────────────────
    if reentry_count > 0:
        safe_reentry_count = min(reentry_count, REENTRY_MAX_COUNT)
        lot_size = base_lot * (REENTRY_MULTIPLIER ** safe_reentry_count)
        reason = f"reentrada nível {safe_reentry_count} sobre base {base_lot}"

    # ── 3. SOROS composto ─────────────────────────────────────────────────────
    elif profile.use_soros and accumulated_profit > 0:
        soros_applied = True
        increment = accumulated_profit / 1000.0
        lot_size = base_lot + (increment * max(profile.soros_multiplier - 1.0, 0.0))
        reason = f"SOROS composto sobre {tier_reason}"

    # ── 4. Cap do ativo ───────────────────────────────────────────────────────
    if lot_size > profile.max_lot:
        lot_size = profile.max_lot
        capped_by_asset = True
        reason = f"limitado pelo cap do ativo ({profile.max_lot})"

    # ── 5. Cap de risco por trade ─────────────────────────────────────────────
    if risk_capped_lot > 0 and lot_size > risk_capped_lot:
        lot_size = risk_capped_lot
        capped_by_asset = True
        reason = f"limitado pelo cap de risco ({_cfg.MAX_RISK_PER_TRADE_PCT}%/trade)"

    return SizingResult(
        lot_size=round(max(lot_size, 0.0), 4),
        soros_applied=soros_applied,
        capped_by_asset=capped_by_asset,
        reason=reason,
        metadata={
            "symbol": symbol,
            "category": profile.category,
            "max_lot": profile.max_lot,
            "risk_capped_lot": round(risk_capped_lot, 4),
            "tier_lot": base_lot,
            "progressive_mode": getattr(_cfg, "PROGRESSIVE_LOT_MODE", True),
            "account_balance": round(account_balance, 2),
        },
    )
