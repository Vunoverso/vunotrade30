"""Aplica decay retroativo de 9 horas no psychology_state e ajusta adaptive_state timestamps."""
import json
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path

DATA = Path("data")

# --- Psychology decay retroativo ---
psy_path = DATA / "psychology_state.json"
with psy_path.open("r") as f:
    psy = json.load(f)

hours = 9
factor = 0.85 ** hours  # ~0.232

for key in psy["emotional_patterns"]:
    psy["emotional_patterns"][key] = max(0, math.floor(psy["emotional_patterns"][key] * factor))

psy["consecutive_losses"] = max(0, psy["consecutive_losses"] - (hours // 2))

for sym in psy.get("losses_by_symbol", {}):
    psy["losses_by_symbol"][sym] = max(0, psy["losses_by_symbol"][sym] - (hours // 4))

if psy["consecutive_losses"] < 5:
    psy["last_emotion"] = "NEUTRAL"

now = datetime.now(timezone.utc)
psy["last_decay_at"] = now.isoformat()

score = 75
emotional_total = sum(psy["emotional_patterns"].values())
score -= min(emotional_total * 2, 30)
score -= min(psy.get("discipline_violations", 0) * 5, 20)
score -= min(psy.get("hesitation_count", 0) * 3, 15)
psy["psychology_score"] = max(0, min(100, score))

with psy_path.open("w") as f:
    json.dump(psy, f, indent=2)

print("=== Psychology State (após decay) ===")
print(f"  Score: {psy['psychology_score']}")
print(f"  Emotion: {psy['last_emotion']}")
print(f"  Consecutive losses: {psy['consecutive_losses']}")
print(f"  Emotional patterns: {psy['emotional_patterns']}")
print(f"  Losses by symbol: {psy['losses_by_symbol']}")

# --- Adaptive state: ajustar timestamps para permitir decay mais cedo ---
adp_path = DATA / "adaptive_state.json"
with adp_path.open("r") as f:
    adp = json.load(f)

# Mover timestamps para 13h atrás para que o decay comece na próxima avaliação
old_time = (now - timedelta(hours=13)).isoformat()
changed = 0
for key, record in adp.get("patterns", {}).items():
    record["last_updated_at"] = old_time
    changed += 1

with adp_path.open("w") as f:
    json.dump(adp, f, indent=2)

print(f"\n=== Adaptive State ===")
print(f"  Patterns ajustados: {changed}")
print(f"  Timestamp movido para: {old_time}")
print("\nDone.")
