"""Conversational orchestrator: LLM-powered MCP agent with clearly labelled deterministic fallback.

Supports English, Hinglish, and basic Tanglish. Only an explicit standalone confirmation
turn can place an order, enforced independently by backend confirmation IDs.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from .agent import _extract_dish_cards, run_llm_turn
from .commerce import mcp, restaurants
from .commerce import dishes as catalog_dishes
from .config import get_settings
from .guardrails import (
    detect_prompt_injection,
    is_explicit_confirmation,
    is_explicit_rejection,
)
from .providers.factory import get_provider_status
from .store import append_message, state

NAMES = sorted(
    {d["name"].split(" (")[0].lower() for d in catalog_dishes.values()},
    key=len,
    reverse=True,
)
CUISINES = {r["cuisine"].lower() for r in restaurants.values()}
WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "do": 2,
    "ek": 1,
    "teen": 3,
    "chaar": 4,
    "rendu": 2,
    "onnu": 1,
    "moonu": 3,
}
NUMBER = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|do|ek|teen|chaar|rendu|onnu|moonu)"


def amount(word):
    return WORDS.get(word) or int(word)


def find(text, pattern):
    m = re.search(pattern, text)
    return m.group(1) if m else None


def normalize_multilingual(text: str) -> str:
    """Normalize common Hinglish and basic Tanglish phrases into canonical search terms."""
    t = (
        text.lower()
        .strip()
        .rstrip("!.?")
        .replace("biryanis", "biryani")
        .replace("2,000", "2000")
        .replace("kam teekha", "mild")
        .replace("teekha", "spicy")
        .replace("teekhi", "spicy")
        .replace("do kar do", "make it two")
        .replace("bina moongfali", "no peanuts")
        .replace("moongfali", "peanut")
        .replace("kuch halka", "something mild")
        .replace("sasta", "cheaper")
        .replace("kam budget", "cheaper")
        # Basic Tanglish phrases
        .replace("konjam kaaram", "spicy")
        .replace("kaaram illa", "mild")
        .replace("kaaram", "spicy")
        .replace("kadalai illa", "no peanuts")
        .replace("kadalai", "peanut")
        .replace("saapadu", "meal")
        .replace("saapida", "meal")
        .replace("inippu", "dessert")
        .replace("rendu pannu", "make it two")
        .replace("rendu", "two")
        .replace("kammi vilai", "cheaper")
    )
    t = re.sub(
        r"(?:₹|rs\.? *)?(\d+) (?:rupaye |rupees |rs )?(?:ke (?:andar|neeche)|kulla|ukkul)",
        r"under \1",
        t,
    )
    return t


def constraints(t, prior):
    f = prior.copy()
    if re.search(r"\b(jain|veg|vegetarian|eggetarian|saivam)\b", t) and not re.search(
        "non[ -]?veg", t
    ):
        f["diet"] = (
            "jain" if "jain" in t else "eggetarian" if "eggetarian" in t else "veg"
        )
    avoid = set(f.get("exclude_allergens", []))
    for a in [
        "peanut",
        "gluten",
        "dairy",
        "egg",
        "soy",
        "shellfish",
        "tree nut",
        "milk",
        "nuts",
    ]:
        if re.search(
            r"(?:without|avoid|no|allerg\w* to|exclude|bina|illa)\s+[^,.]{0,22}?\b"
            + a
            + r"s?\b|\b"
            + a
            + r"s?[ -]free",
            t,
        ):
            avoid.update(
                {"milk": ["dairy"], "nuts": ["tree_nut", "peanut"]}.get(
                    a, [a.replace(" ", "_")]
                )
            )
    f["exclude_allergens"] = sorted(avoid)
    money = find(
        t,
        r"(?:under|below|within|budget(?: of| is)?|up to|max|less than)\s*(?:₹|rs\.?)?\s*(\d+)",
    )
    eta = find(t, r"(\d+)\s*(?:min|minute)")
    if money and not re.search(r"\b" + money + r"\s*min", t):
        f["max_price"] = int(money)
    if eta:
        f["max_eta"] = int(eta)
    rating = find(t, r"(?:rating|rated|above)\s*(\d(?:\.\d)?)")
    if rating:
        f["min_rating"] = float(rating)
    if re.search("mild|not spicy|kam teekha|less spicy", t):
        f.pop("min_spice", None)
        f["max_spice"] = 2
    elif re.search("spicy|teekha|teekhi|hot food|more spicy", t):
        f.pop("max_spice", None)
        f["min_spice"] = 4
    return f


def subject(t):
    for name in NAMES:
        if name in t:
            return {"query": name}
    if "chicken biryani" in t:
        return {"query": "chicken biryani"}
    if "dessert" in t or "sweet" in t or "meetha" in t:
        return {"cuisine": "Desserts"}
    for cuisine in sorted(CUISINES):
        if cuisine in t:
            return {"cuisine": cuisine}
    for word in [
        "dosa",
        "paneer",
        "salad",
        "chicken",
        "noodles",
        "rice",
        "idli",
        "prawn",
        "biryani",
        "dal",
        "egg",
        "brownie",
        "mutton",
        "vada",
        "fish",
        "thali",
        "roti",
        "pizza",
        "burger",
        "pasta",
        "sushi",
        "chaat",
        "khichdi",
    ]:
        if re.search(r"\b" + word + r"\b", t):
            return {"query": word}
    return {}


async def _fallback_respond(text, emit):
    async def call(name, **args):
        t0 = time.perf_counter()
        _, result = await mcp.call_tool(name, args)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        await emit(
            "tool",
            {
                "name": name,
                "args": {k: v for k, v in args.items() if k != "confirmation_id"},
                "ms": ms,
                "ok": True,
            },
        )
        return result

    if detect_prompt_injection(text):
        return (
            "I can only help with food ordering in your profile city using your saved "
            "safety settings. What dish or cuisine would you like?"
        )

    s = state()
    t = normalize_multilingual(text)
    suggestion = s.pop("suggestion", None)
    pending = s.pop("code", None)
    second = s.pop("second", False)
    state(s)

    async def preview():
        p = await call("preview_order")
        s["code"] = p["confirmation_id"]
        state(s)
        await emit(
            "preview", {k: v for k, v in p.items() if k != "confirmation_id"}
        )
        lines = ", ".join(f"{d['quantity']} × {d['name']}" for d in p["items"])
        warning = (
            " A second approval will be needed."
            if p["requires_extra_confirmation"]
            else ""
        )
        return (
            f"{lines} from {p['restaurant']} · ₹{p['total']} · {p['eta_minutes']} min "
            f"to {p['address']}.{warning} Place this order? Reply yes."
        )

    if is_explicit_confirmation(text):
        if not pending:
            return "Please review the cart first. Shall I show the preview? Type “preview”."
        res = await call(
            "place_order", confirmation_id=pending, confirm_high_value=second
        )
        if res["requires_extra_confirmation"]:
            state(dict(s, code=pending, second=True))
            return res["message"] + " Reply yes."
        state({})
        await emit("order", res["order"])
        return "Order placed. I’ll post delivery updates here."

    if is_explicit_rejection(text):
        return "No order placed. You can still edit your cart."

    cart = await call("view_cart")
    items = cart["items"]

    if t == "try that":
        if not suggestion or items:
            return "Which dish do you want to try?"
        await call("add_to_cart", **suggestion)
        return await preview()

    if re.search(r"\b(track|status|usual|reorder|cancel order|cancel my order)\b", t):
        history = (await call("order_history"))["result"]
        if not history:
            return "You have no recent orders."
        last = history[0]
        if "usual" in t or "reorder" in t:
            old = next((o for o in history if o["status"] != "CANCELLED"), None)
            if not old or items:
                return "I need an empty cart and a previous order to reorder."
            if len(old["cart"]["items"]) != 1:
                return "Which dish from your last order would you like?"
            d = old["cart"]["items"][0]
            await call("add_to_cart", dish_id=d["id"], quantity=d["quantity"])
            return await preview()
        o = await call(
            "cancel_order" if "cancel" in t else "track_order",
            order_id=last["order_id"],
        )
        await emit("order", o)
        return "Your latest order is " + o["status"].replace("_", " ").lower() + "."

    if t in (
        "preview",
        "checkout",
        "view cart",
        "show cart",
        "place order",
        "order now",
        "review order",
    ):
        return await preview() if items else "Your cart is empty. What would you like?"

    if t in ("clear cart", "empty cart"):
        await call("clear_cart")
        state({})
        return "Cart cleared."

    # Handle "Actually, my budget is ₹250" or "similar but cheaper"
    budget_update = find(
        t, r"^(?:actually,?\s*)?(?:my\s+)?budget\s+(?:is\s+)?(?:₹|rs\.?)?\s*(\d+)"
    )
    if budget_update and items:
        new_cap = int(budget_update)
        old = items[0]
        updated_filters = {**s.get("filters", {}), "max_price": new_cap}
        if cart["total"] <= new_cap:
            s["filters"] = updated_filters
            state(s)
            return await preview()
        per_unit = new_cap // max(1, old["quantity"])
        results = (
            await call("search_restaurants", **{**updated_filters, "max_price": per_unit})
        )["restaurants"]
        cards = _extract_dish_cards("search_restaurants", {"restaurants": results})
        if cards:
            await emit("dishes", cards)
        candidates = [
            d
            for r in results
            for d in r["matches"]
            if d["id"] != old["id"] and d["price"] * old["quantity"] <= new_cap
        ]
        if candidates:
            alt = min(candidates, key=lambda d: (-d["rating"], d["price"]))
            await call(
                "add_to_cart",
                dish_id=alt["id"],
                quantity=old["quantity"],
                replace_dish_id=old["id"],
            )
            s = {"filters": updated_filters}
            return await preview()
        state(dict(s, filters=updated_filters, clarify=True))
        return f"I couldn’t find a compatible option under ₹{new_cap}. Nothing changed in your cart."

    if "similar" in t and "cheaper" in t and items:
        old = items[0]
        cheaper_cap = max(1, old["price"] - 1)
        results = (
            await call(
                "search_restaurants",
                **{**s.get("filters", {}), "max_price": cheaper_cap},
            )
        )["restaurants"]
        cards = _extract_dish_cards("search_restaurants", {"restaurants": results})
        if cards:
            await emit("dishes", cards)
        candidates = [
            d
            for r in results
            for d in r["matches"]
            if d["id"] != old["id"] and d["price"] < old["price"]
        ]
        if candidates:
            alt = min(candidates, key=lambda d: (d["price"], -d["rating"]))
            state(
                dict(
                    s,
                    suggestion={"dish_id": alt["id"], "quantity": old["quantity"]},
                )
            )
            return (
                f"Here's a cheaper option: {alt['name']} for ₹{alt['price']} "
                f"(vs ₹{old['price']}). Want me to swap it? Reply with “replace with {alt['name'].split(' (')[0].lower()}”."
            )
        return "No cheaper compatible option is available right now."

    # Open-ended personalized recommendations (skip if user named a restaurant via "from ...")
    if (
        re.search(r"\b(recommend|surprise me|what should i eat|popular|picks?)\b", t)
        and not subject(t)
        and not re.search(r"\bfrom\s+", t)
    ):
        recs = await call("get_recommendations", limit=6)
        cards = _extract_dish_cards("get_recommendations", recs)
        if cards:
            await emit("dishes", cards)
            top = cards[0]
            return (
                f"Top {recs['meal_period'].lower()} picks for you include "
                f"{top['name']} from {top['restaurant_name']} (₹{top['price']}, {top['eta_minutes']} min). "
                "Tap Add on any card or tell me which one to preview."
            )

    edit = find(
        t,
        r"^(make it|change it to|set quantity to|remove|swap|replace|less spicy|double it)\b",
    )
    if edit:
        if not items:
            return "Which dish would you like me to start with?"
        target = [
            d
            for d in items
            if any(w in t.split() for w in d["name"].lower().split() if len(w) > 3)
        ]
        if len(items) > 1 and len(target) != 1:
            return "Which cart item do you mean?"
        old = (target or items)[0]
        n = find(t, r"\b" + NUMBER + r"\b")
        if edit == "remove" or n or edit == "double it":
            qty = (
                0
                if edit == "remove"
                else old["quantity"] * 2
                if edit == "double it"
                else amount(n)
            )
            cap = s.get("filters", {}).get("max_price")
            if (
                qty
                and cap
                and cart["total"] + (qty - old["quantity"]) * old["price"] > cap
            ):
                return f"That would exceed ₹{cap}. What budget should I use?"
            changed = await call("update_cart", dish_id=old["id"], quantity=qty)
            return await preview() if changed["items"] else "Your cart is now empty."
        if not re.search("less spicy|mild|swap|replace|spicy", t):
            return "How many portions would you like?"
        t = re.split(r"\b(?:for|with)\b", t)[-1]

    prior = s.get("filters", {}) if items or s.get("clarify") else {}
    filters = constraints(t, prior)
    if edit and "less spicy" in t:
        filters["max_spice"] = max(1, old["spice_level"] - 1)
    named = find(t, r"\bfrom (.+?)(?:,|$)")
    dish_text = t.replace("from " + named, "") if named else t
    dish_text = re.sub(r"\b(?:no|without|avoid) eggs?\b|\begg[- ]free\b", "", dish_text)
    spec = subject(dish_text)
    requested_dish = spec.get("query")
    if named:
        known = next(
            (r for r in restaurants.values() if r["name"].lower() == named), None
        )
        if not known:
            return "I couldn’t match that restaurant. Which restaurant did you mean?"
        spec = {"query": known["name"]}
    if (
        not spec
        and not edit
        and not named
        and not re.search(
            "spicy|teekha|lunch|dinner|breakfast|light|mild|jain|surprise|recommend|under|meal|vegetarian|veg food|khana",
            t,
        )
    ):
        state(dict(s, clarify=True, filters=filters))
        return "What dish or cuisine are you in the mood for?"
    n = find(t, r"\bfor " + NUMBER + r"\b") or find(
        t, r"^(?:(?:order|add|get me|please|mujhe) )?" + NUMBER + r"\b"
    )
    qty = old["quantity"] if edit else amount(n) if n else 1
    if not 1 <= qty <= 100:
        return "How many portions, from 1 to 100?"
    spent = cart["total"] - (old["price"] * qty if edit else 0)
    args = {**spec, **filters}
    if "max_price" in filters:
        args["max_price"] = (filters["max_price"] - spent) // qty
    results = (await call("search_restaurants", **args))["restaurants"]
    options = [
        d
        for r in results
        for d in r["matches"]
        if (
            not items
            or (edit and len(items) == 1)
            or r["id"] == items[0]["restaurant_id"]
        )
        and (not named or r["id"] == known["id"])
        and (not requested_dish or requested_dish in d["name"].lower())
        and (not edit or d["id"] != old["id"])
    ]
    if not options:
        state(dict(s, filters=filters, clarify=True))
        if spec and not items:
            alternatives = (
                await call(
                    "search_restaurants",
                    **{k: v for k, v in args.items() if k not in ("query", "cuisine")},
                )
            )["restaurants"]
            cards = _extract_dish_cards(
                "search_restaurants", {"restaurants": alternatives}
            )
            if cards:
                await emit("dishes", cards[:4])
            candidates = [d for r in alternatives for d in r["matches"]]
            if candidates:
                alt = min(
                    candidates,
                    key=lambda d: (
                        d["price"] * qty > cart["budget"],
                        -d["rating"],
                        d["price"],
                    ),
                )
                state(
                    dict(
                        s,
                        filters=filters,
                        suggestion={"dish_id": alt["id"], "quantity": qty},
                    )
                )
                return (
                    f"No compatible match. Nothing added. How about {qty} × "
                    f"{alt['name']} for ₹{qty * alt['price']} instead? Say “try that” for a preview."
                )
        return "I couldn’t find a compatible match at an open restaurant. Nothing added. Would you like a different dish?"

    cards = _extract_dish_cards("search_restaurants", {"restaurants": results})
    if cards:
        await emit("dishes", cards[:6])

    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    favourites = (
        ("idli", "dosa", "upma")
        if 5 <= hour < 11
        else ("chaat", "vada pav", "puri")
        if 15 <= hour < 18
        else ("rice", "thali", "biryani")
    )

    def rank(d):
        return (
            spent + d["price"] * qty > cart["budget"],
            d["spice_level"] if "light" in t else 0,
            0
            if spec or "recommend" not in t
            else int(not any(x in d["name"].lower() for x in favourites)),
            -d["rating"],
            d["eta_minutes"],
            d["price"],
        )

    choice = min(options, key=rank)
    await call(
        "add_to_cart",
        dish_id=choice["id"],
        quantity=qty,
        replace_dish_id=old["id"] if edit else None,
    )
    s = {"filters": filters}
    return await preview()


async def respond(text, emit):
    """Run LLM agent when configured; fall back transparently to rule-based parser."""
    cfg = get_settings()
    llm_result = await run_llm_turn(text, emit, cfg)
    if llm_result is not None:
        return llm_result["reply"]

    # Clearly advertise fallback status (only if run_llm_turn didn't already emit a failure meta)
    status = get_provider_status(cfg)
    if status["is_fallback"]:
        await emit(
            "meta",
            {
                "provider": "fallback",
                "model": "deterministic-rule-parser",
                "fallback": True,
                "fallback_reason": status["fallback_reason"],
                "usage": {"input_tokens": 0, "output_tokens": 0},
                "cost_usd": 0.0,
            },
        )
    reply = await _fallback_respond(text, emit)
    append_message("user", text)
    append_message("assistant", reply)
    return reply
