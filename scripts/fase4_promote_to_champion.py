"""Fase 4 — Promover modelo para CHAMPION.

Uso:
    python scripts/fase4_promote_to_champion.py [--model-id ID] [--dry-run]

Sem --model-id: usa o melhor modelo disponível (CHALLENGER com criteria_met=True).
Com --dry-run: exibe o que seria feito sem alterar o banco.

Pré-requisitos (conforme iatrade.md Fase 3 → critério de saída):
  - 2+ semanas de challenger_log sem piora vs heurística
  - Drawdown controlado
  - Consistência mantida
  - Aprovação humana explícita (este script é o ato de aprovação)

O registry exige criteria_met=True para aceitar a promoção a CHAMPION.
Se o modelo não tiver criteria_met=True, será necessário rodar fase2_run_promoter.py primeiro.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ghost.core.models import ModelArtifactStatus  # noqa: E402
from ghost.persistence.model_registry import SqliteModelRegistry  # noqa: E402


def _print_manifest(manifest: object) -> None:  # type: ignore[type-arg]
    print(f"  model_id      : {manifest.model_id}")        # type: ignore[attr-defined]
    print(f"  status        : {manifest.status.value}")    # type: ignore[attr-defined]
    print(f"  criteria_met  : {manifest.criteria_met}")    # type: ignore[attr-defined]
    print(f"  asset_class   : {manifest.asset_class}")     # type: ignore[attr-defined]
    print(f"  model_family  : {manifest.model_family.value}")  # type: ignore[attr-defined]
    print(f"  global_win_rate: {manifest.global_win_rate:.4f}")  # type: ignore[attr-defined]
    print(f"  n_labeled_decisions: {manifest.n_labeled_decisions}")  # type: ignore[attr-defined]


def main(model_id: str | None, dry_run: bool) -> None:
    data_dir = ROOT / "data"
    registry = SqliteModelRegistry(base_path=data_dir)

    # 1. Descobrir ou validar o modelo
    if model_id:
        manifest = registry.get_manifest(model_id)
        if manifest is None:
            print(f"ERRO: model_id={model_id!r} não encontrado no registry.")
            sys.exit(1)
    else:
        # tenta encontrar o melhor CHALLENGER com criteria_met=True
        from ghost.core.models import ModelFamily
        manifest = registry.get_best_available("FOREX", ModelFamily.SIGNAL_FILTER)
        if manifest is None:
            print("Nenhum modelo disponível no registry.")
            sys.exit(1)
        if manifest.status == ModelArtifactStatus.CHAMPION:
            print("Modelo já está como CHAMPION:")
            _print_manifest(manifest)
            sys.exit(0)
        if manifest.status != ModelArtifactStatus.CHALLENGER:
            print(f"Melhor modelo encontrado está como {manifest.status.value} (esperado: CHALLENGER).")
            print("Rode scripts/fase2_run_promoter.py para promover de SHADOW → CHALLENGER primeiro.")
            _print_manifest(manifest)
            sys.exit(1)

    print("=" * 60)
    print("Fase 4 — Promoção para CHAMPION")
    print("=" * 60)
    print("\nModelo candidato:")
    _print_manifest(manifest)

    # 2. Validações de pré-requisito
    if not manifest.criteria_met:
        print(
            "\nERRO: criteria_met=False. Não é possível promover a CHAMPION.\n"
            "Rode scripts/fase2_run_promoter.py para reavaliação de critérios."
        )
        sys.exit(1)

    if manifest.status not in {ModelArtifactStatus.CHALLENGER, ModelArtifactStatus.SHADOW}:
        print(f"\nERRO: status={manifest.status.value}. Promoção requer CHALLENGER ou SHADOW com criteria_met=True.")
        sys.exit(1)

    # 3. Exibir aviso de leitura humana
    print("\n" + "─" * 60)
    print("CHECKLIST HUMANO (conforme iatrade.md Fase 3 critério de saída):")
    print("  [ ] 2+ semanas de challenger_log sem piora vs heurística")
    print("  [ ] Drawdown controlado (verifique com fase4_champion_monitor.py)")
    print("  [ ] Winrate model-assisted ≥ winrate heurística")
    print("  [ ] Rollback guard configurado (4 triggers automáticos ativos)")
    print("─" * 60)

    if dry_run:
        print(f"\n[DRY RUN] Seria promovido: {manifest.model_id} → CHAMPION")
        print("[DRY RUN] Nenhuma alteração feita.")
        return

    # 4. Confirmar
    answer = input(f"\nConfirmar promoção de {manifest.model_id[:12]}... para CHAMPION? [s/N] ").strip().lower()
    if answer != "s":
        print("Promoção cancelada.")
        sys.exit(0)

    # 5. Promover
    registry.promote_to_champion(manifest.model_id)
    promoted = registry.get_manifest(manifest.model_id)
    print(f"\n✓ Modelo promovido para CHAMPION com sucesso.")
    print(f"  model_id : {promoted.model_id}")
    print(f"  status   : {promoted.status.value}")
    print()
    print("Próximos passos:")
    print("  1. Reiniciar o motor (INICIAR_VUNO_TRADER.bat) para ativar CHAMPION_K=0.5")
    print("  2. Monitorar: python scripts/fase4_champion_monitor.py")
    print("  3. Rollback automático ativo — qualquer trigger rebaixará o modelo")
    print("  4. Counterfactual continua sendo logado em challenger_log")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fase 4: promover modelo para CHAMPION")
    parser.add_argument("--model-id", default=None, help="ID do modelo a promover (padrão: melhor CHALLENGER)")
    parser.add_argument("--dry-run", action="store_true", help="Simula sem fazer alterações")
    args = parser.parse_args()
    main(model_id=args.model_id, dry_run=args.dry_run)
