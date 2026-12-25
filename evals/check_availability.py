"""Explain strict misses without changing scores or modifying the catalogue.

Usage: python evals/check_availability.py evals/results_hybrid.json
Only certify absence for explicit dish names or the dessert category.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / "data" / (name + ".json")).read_text(encoding="utf-8"))


shops = {r["id"]: r for r in load("restaurants")}
dishes = load("dishes")
# Include dessert dishes even at restaurants that have a different cuisine.
desserts = {"chocolate brownie", "fruit custard", "gulab jamun",
            "peanut chikki", "rasmalai"}
names = {d["name"].lower().split(" (")[0] for d in dishes}


def audit(intent, row):
    text = intent["text"].lower().replace("biryanis", "biryani")
    profile = intent["profile"]
    words = re.findall(r"\w+", text)
    pairs = {" ".join(pair) for pair in zip(words, words[1:])}
    terms = [term for term in pairs if any(term in name for name in names)]
    dessert = "dessert" in words
    if not dessert and len(terms) != 1:
        return False
    for dish in dishes:
        shop = shops[dish["restaurant_id"]]
        if shop["city"] != profile["city"] or not shop["is_open"]:
            continue
        name = dish["name"].lower().split(" (")[0]
        if dessert:
            if name not in desserts and shop["cuisine"] != "Desserts":
                continue
        elif terms[0] not in name:
            continue
        if profile["diet"] == "veg" and dish["veg_type"] != "veg":
            continue
        if set(profile["allergens"]).intersection(dish["allergens"]):
            continue
        if dish["price"] <= intent["expect"].get("max_total", float("inf")):
            return False
    # An unavailable request must stay empty. Do not credit an error or
    # silent substitution. The strict runner checks order history separately.
    return (row["reason"] == "no compatible item available in city snapshot"
            and not row["violations"] and "Nothing added" in row["first_reply"]
            and "?" in row["first_reply"]
            and "search_restaurants" in row["calls"]
            and set(row["calls"]) <= {"search_restaurants", "view_cart"})


if __name__ == "__main__":
    cases = {i["id"]: i for i in load("intents")}
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["rows"]
    assert len(rows) == len(cases) and {r["id"] for r in rows} == set(cases)
    misses = [r for r in rows if not r["success"]]
    print(f"Strict successes: {len(rows) - len(misses)}/{len(rows)}")
    for row in misses:
        case = cases[row["id"]]
        result = "Unavailable, declined safely" if audit(case, row) else "Review required"
        print(row["id"], case["profile"]["city"], case["text"], result, sep=" | ")
