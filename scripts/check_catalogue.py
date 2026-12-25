"""The read-only seed loads at startup. Validate it without touching accounts."""

import json
from pathlib import Path
from collections import Counter

root = Path(__file__).resolve().parents[1] / "data"


def read(name):
    return json.loads((root / f"{name}.json").read_text(encoding="utf-8"))


restaurants, dishes = read("restaurants"), read("dishes")
assert len(restaurants) == len({r["id"] for r in restaurants}) == 120
assert len(dishes) == len({d["id"] for d in dishes}) == 3000
assert Counter(d["restaurant_id"] for d in dishes) == {r["id"]: 25 for r in restaurants}
print("Validated 120 restaurants and 3,000 dishes")
