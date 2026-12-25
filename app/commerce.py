"""The only path from an authenticated principal to a cart or order."""

import json
import math
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from .guardrails import requires_high_value_check, strip_untrusted_fields
from .store import ALLERGY, CENTRES, DIET, db, invalidate, profile, uid

mcp = FastMCP(
    "Twiggy",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def load(name):
    return {
        r["id"]: r
        for r in json.loads(
            (Path(__file__).parents[1] / "data" / f"{name}.json").read_text(
                encoding="utf-8"
            )
        )
    }


restaurants = {rid: strip_untrusted_fields(r) for rid, r in load("restaurants").items()}
dishes = load("dishes")
menus = {
    rid: [d for d in dishes.values() if d["restaurant_id"] == rid]
    for rid in restaurants
}


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    travel_minutes: int
    eta_minutes: int
    min_price: int
    matches: list[Dish]


class Search(BaseModel):
    restaurants: list[Restaurant]


class Line(Dish):
    quantity: int


class Cart(BaseModel):
    items: list[Line]
    total: int
    restaurant: str | None
    eta_minutes: int
    budget: int
    over_budget: bool
    address: str


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_extra_confirmation: bool


class Order(BaseModel):
    order_id: str
    status: str
    cart: Cart
    created: float


class Checkout(BaseModel):
    order_id: str | None = None
    order: Order | None = None
    requires_extra_confirmation: bool = False
    message: str


class RecommendationItem(BaseModel):
    dish: Dish
    restaurant_name: str
    cuisine: str
    restaurant_rating: float
    reason: str


class Recommendations(BaseModel):
    meal_period: str
    items: list[RecommendationItem]


def allowed(d, diet, avoid):
    if set(d["allergens"]).intersection(avoid):
        return False
    if diet == "jain":
        return d["jain_friendly"] and d["veg_type"] == "veg"
    if diet == "veg":
        return d["veg_type"] == "veg"
    return diet == "nonveg" or d["veg_type"] != "nonveg"


def travel(r, p):
    a, b = CENTRES[p.city] if p.lat is None or p.lng is None else (p.lat, p.lng)
    distance = 111.195 * math.hypot(
        a - r["lat"], (b - r["lng"]) * math.cos(math.radians(a))
    )
    return math.ceil(distance * 60 / 24)


def menu(r, p, **f):
    minutes = travel(r, p)
    options = []
    for d in menus[r["id"]]:
        if not allowed(d, p.diet, p.allergens) or not allowed(
            d, f.get("diet") or "nonveg", f.get("exclude_allergens") or []
        ):
            continue
        eta = minutes + d["prep_minutes"]
        if f.get("veg") and d["veg_type"] != "veg":
            continue
        if any(
            f.get(k) is not None and val > f[k]
            for k, val in [
                ("max_price", d["price"]),
                ("max_eta", eta),
                ("max_spice", d["spice_level"]),
            ]
        ):
            continue
        if d["spice_level"] < f.get("min_spice", 1):
            continue
        if f.get("query") and not any(
            all(word in field.lower() for word in f["query"].lower().split())
            for field in [d["name"], r["name"], r["cuisine"]]
        ):
            continue
        options.append(Dish(**d, eta_minutes=eta))
    options.sort(key=lambda x: (-x.rating, x.price))
    return Restaurant(
        **r,
        travel_minutes=minutes,
        eta_minutes=min((x.eta_minutes for x in options), default=0),
        min_price=min((x.price for x in options), default=0),
        matches=options,
    )


@mcp.tool()
def search_restaurants(
    query: str = "",
    cuisine: str = "",
    veg: bool = False,
    diet: DIET | None = None,
    exclude_allergens: list[ALLERGY] | None = None,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta: int | None = None,
    min_spice: int = 1,
    max_spice: int = 5,
    open_only: bool = True,
) -> Search:
    """Search open restaurants and safe matching dishes in the user's city.

    - query: dish, restaurant, or cuisine keywords (all words must match one field).
    - cuisine: Biryani, Chinese, Desserts, Healthy, North Indian, Seafood, South Indian, or Street Food.
    - max_price: maximum INR per single portion (divide total budget by quantity before calling).
    - max_eta: maximum delivery time in minutes (prep + distance travel).
    - min_spice / max_spice: 1 (mild) to 5 (very spicy).
    - Saved profile diet and allergen restrictions are ALWAYS enforced automatically.
    """
    filters = locals().copy()
    with db() as c:
        p = profile(c)
    found = []
    for r in restaurants.values():
        if (
            r["city"] != p.city
            or (open_only and not r["is_open"])
            or r["rating"] < min_rating
            or cuisine.lower() not in r["cuisine"].lower()
        ):
            continue
        result = menu(r, p, **filters)
        if result.matches:
            found.append(result)
    return Search(restaurants=sorted(found, key=lambda x: -x.rating))


@mcp.tool()
def get_menu(restaurant_id: str) -> Restaurant:
    """List diet- and allergy-compatible dishes, prices, spice levels, and ETAs for a restaurant in the user's city."""
    with db() as c:
        p = profile(c)
    if restaurant_id not in restaurants or restaurants[restaurant_id]["city"] != p.city:
        raise ValueError("Restaurant unavailable in your city")
    return menu(restaurants[restaurant_id], p)


def check(d, p):
    if not d:
        raise ValueError("Unknown dish")
    r = restaurants[d["restaurant_id"]]
    if r["city"] != p.city or not r["is_open"]:
        raise ValueError("Restaurant closed or outside your city")
    if not allowed(d, p.diet, p.allergens):
        raise ValueError("Blocked by diet or allergy settings")
    return r


def cart(c):
    p = profile(c)
    lines = []
    name = None
    for row in c.execute(
        "SELECT * FROM cart WHERE user=? ORDER BY dish", (uid.get(),)
    ):
        d = dishes[row["dish"]]
        r = check(d, p)
        name = r["name"]
        lines.append(
            Line(**d, quantity=row["qty"], eta_minutes=d["prep_minutes"] + travel(r, p))
        )
    total = sum(x.price * x.quantity for x in lines)
    return Cart(
        items=lines,
        total=total,
        restaurant=name,
        eta_minutes=max((x.eta_minutes for x in lines), default=0),
        budget=p.budget,
        over_budget=total > p.budget,
        address=f"{p.address}, {p.city}",
    )


@mcp.tool()
def view_cart() -> Cart:
    """Read the user's current cart, item quantities, ETA, budget status, and total in INR."""
    with db() as c:
        return cart(c)


@mcp.tool()
def add_to_cart(
    dish_id: str,
    quantity: Annotated[int, Field(ge=1, le=100)] = 1,
    replace_dish_id: str | None = None,
    restaurant_id: str | None = None,
) -> Cart:
    """Add portions of a dish to the cart, or atomically swap an existing cart line via replace_dish_id.

    Only one restaurant is allowed per cart. Rejects closed restaurants, wrong city, diet/allergen violations,
    and quantities exceeding 100 per line. Invalidates any previous preview confirmation ID.
    """
    with db() as c:
        r = check(dishes.get(dish_id), profile(c))
        if restaurant_id and restaurant_id != r["id"]:
            raise ValueError("Wrong restaurant")
        if (
            replace_dish_id
            and not c.execute(
                "DELETE FROM cart WHERE user=? AND dish=?", (uid.get(), replace_dish_id)
            ).rowcount
        ):
            raise ValueError("Item missing")
        current = cart(c)
        if current.items and current.items[0].restaurant_id != r["id"]:
            raise ValueError("Choose items from one restaurant")
        existing = c.execute(
            "SELECT qty FROM cart WHERE user=? AND dish=?", (uid.get(), dish_id)
        ).fetchone()
        new_qty = (existing["qty"] if existing else 0) + quantity
        if new_qty > 100:
            raise ValueError("Maximum 100 portions per dish")
        c.execute(
            "INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user,dish) DO UPDATE SET qty=?",
            (uid.get(), dish_id, quantity, new_qty),
        )
        invalidate(c)
        return cart(c)


@mcp.tool()
def update_cart(dish_id: str, quantity: Annotated[int, Field(ge=0, le=100)]) -> Cart:
    """Set the absolute quantity for a dish already in the cart. Pass quantity=0 to remove the item."""
    with db() as c:
        q = (
            "UPDATE cart SET qty=? WHERE user=? AND dish=?"
            if quantity
            else "DELETE FROM cart WHERE user=? AND dish=?"
        )
        if not c.execute(
            q, ([quantity] if quantity else []) + [uid.get(), dish_id]
        ).rowcount:
            raise ValueError("Item missing")
        invalidate(c)
        return cart(c)


@mcp.tool()
def clear_cart() -> Cart:
    """Remove all items from the user's cart and invalidate any pending order preview."""
    with db() as c:
        c.execute("DELETE FROM cart WHERE user=?", (uid.get(),))
        invalidate(c)
        return cart(c)


@mcp.tool()
def preview_order() -> Preview:
    """Generate a single-use, 5-minute confirmation_id for the exact current cart.

    Always show the full preview (items, restaurant, total, ETA, address) to the user and wait for
    explicit confirmation before calling place_order.
    """
    with db() as c:
        current = cart(c)
        if not current.items:
            raise ValueError("Your cart is empty")
        code = secrets.token_urlsafe(24)
        expires = time.time() + 300
        c.execute(
            "INSERT INTO previews(user,code,expires,snapshot,asked) VALUES(?,?,?,?,0) ON CONFLICT(user) DO UPDATE SET code=excluded.code,expires=excluded.expires,snapshot=excluded.snapshot,asked=0",
            (uid.get(), code, expires, current.model_dump_json()),
        )
        return Preview(
            **current.model_dump(),
            confirmation_id=code,
            expires_at=expires,
            requires_extra_confirmation=requires_high_value_check(
                current.total, current.budget
            ),
        )


STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def read_order(row):
    if not row:
        raise ValueError("Order not found")
    elapsed = max(0, time.time() - row["created"])
    stage = STAGES[min(4, int(elapsed / max(1, int(os.getenv("STAGE_SECONDS", "30")))))]
    return Order(
        order_id=row["id"],
        created=row["created"],
        cart=Cart.model_validate_json(row["snapshot"]),
        status="CANCELLED" if row["cancelled"] else stage,
    )


def lookup(c, oid):
    return read_order(
        c.execute(
            "SELECT * FROM orders WHERE id=? AND user=?", (oid, uid.get())
        ).fetchone()
    )


@mcp.tool()
def place_order(confirmation_id: str, confirm_high_value: bool = False) -> Checkout:
    """Place an order using a valid, unexpired confirmation_id from preview_order.

    NEVER call without explicit user approval. If total exceeds ₹2,000 or the user's saved budget,
    the first call returns requires_extra_confirmation=true and asks for a second explicit confirmation
    before retrying with the same confirmation_id and confirm_high_value=true.
    """
    with db() as c:
        row = c.execute(
            "SELECT * FROM previews WHERE user=? AND code=? AND expires>?",
            (uid.get(), confirmation_id, time.time()),
        ).fetchone()
        current = cart(c)
        if not row or not current.items or row["snapshot"] != current.model_dump_json():
            raise ValueError("Invalid or expired confirmation. Preview again.")
        if requires_high_value_check(current.total, current.budget) and not (
            row["asked"] and confirm_high_value
        ):
            c.execute("UPDATE previews SET asked=1 WHERE user=?", (uid.get(),))
            return Checkout(
                requires_extra_confirmation=True,
                message=f"₹{current.total} exceeds your budget or ₹2,000. Confirm this amount again?",
            )
        oid = secrets.token_hex(8)
        c.execute(
            "INSERT INTO orders VALUES(?,?,?,?,0)",
            (oid, uid.get(), time.time(), row["snapshot"]),
        )
        invalidate(c)
        c.execute("DELETE FROM cart WHERE user=?", (uid.get(),))
        return Checkout(order_id=oid, order=lookup(c, oid), message="Order placed")


@mcp.tool()
def track_order(order_id: str) -> Order:
    """Read the current simulated lifecycle status (PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, or CANCELLED) of an order."""
    with db() as c:
        return lookup(c, order_id)


@mcp.tool()
def cancel_order(order_id: str) -> Order:
    """Cancel an order only while it is PLACED or ACCEPTED (before PREPARING begins)."""
    with db() as c:
        if lookup(c, order_id).status not in STAGES[:2]:
            raise ValueError("Cancellation window closed")
        c.execute(
            "UPDATE orders SET cancelled=1 WHERE id=? AND user=?", (order_id, uid.get())
        )
        return lookup(c, order_id)


@mcp.tool()
def order_history() -> list[Order]:
    """Return the user's last ten orders, most recent first."""
    with db() as c:
        return [
            read_order(x)
            for x in c.execute(
                "SELECT * FROM orders WHERE user=? ORDER BY created DESC LIMIT 10",
                (uid.get(),),
            )
        ]


@mcp.tool()
def get_recommendations(
    max_price: int | None = None,
    max_eta: int | None = None,
    limit: Annotated[int, Field(ge=1, le=12)] = 6,
) -> Recommendations:
    """Suggest safe, open-restaurant dishes personalized by India time-of-day and past order history."""
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    if 5 <= hour < 11:
        period = "Breakfast"
        keywords = ("idli", "dosa", "upma", "poha", "paratha", "vada")
    elif 11 <= hour < 15:
        period = "Lunch"
        keywords = ("thali", "biryani", "rice", "khichdi", "bowl", "dal")
    elif 15 <= hour < 18:
        period = "Evening Snacks"
        keywords = ("chaat", "vada pav", "puri", "dabeli", "samosa", "bhaji", "jamun")
    elif 18 <= hour < 23:
        period = "Dinner"
        keywords = ("biryani", "paneer", "curry", "noodles", "thali", "dosa", "tikka")
    else:
        period = "Late Night"
        keywords = ("biryani", "noodles", "khichdi", "paratha", "dosa", "brownie")

    with db() as c:
        p = profile(c)
        past_rows = c.execute(
            "SELECT snapshot FROM orders WHERE user=? AND cancelled=0 ORDER BY created DESC LIMIT 10",
            (uid.get(),),
        ).fetchall()

    past_dishes: dict[str, int] = {}
    past_cuisines: dict[str, int] = {}
    for row in past_rows:
        try:
            past_cart = Cart.model_validate_json(row["snapshot"])
        except Exception:
            continue
        for line in past_cart.items:
            past_dishes[line.id] = past_dishes.get(line.id, 0) + line.quantity
            r = restaurants.get(line.restaurant_id)
            if r:
                past_cuisines[r["cuisine"]] = past_cuisines.get(r["cuisine"], 0) + 1

    cap = max_price if max_price is not None else p.budget
    candidates: list[tuple[tuple, RecommendationItem]] = []
    for r in restaurants.values():
        if r["city"] != p.city or not r["is_open"]:
            continue
        res = menu(r, p, max_price=cap, max_eta=max_eta)
        for d in res.matches:
            is_fav_dish = d.id in past_dishes
            is_fav_cuisine = r["cuisine"] in past_cuisines
            is_period = any(k in d.name.lower() for k in keywords)
            reason = (
                "Previously ordered"
                if is_fav_dish
                else f"Matches your {r['cuisine']} preference"
                if is_fav_cuisine
                else f"Popular {period.lower()} pick"
                if is_period
                else f"Top-rated in {p.city}"
            )
            score = (
                0 if is_fav_dish else 1 if is_fav_cuisine else 2 if is_period else 3,
                -d.rating,
                -r["rating"],
                d.eta_minutes,
                d.price,
            )
            candidates.append(
                (
                    score,
                    RecommendationItem(
                        dish=d,
                        restaurant_name=r["name"],
                        cuisine=r["cuisine"],
                        restaurant_rating=r["rating"],
                        reason=reason,
                    ),
                )
            )
    candidates.sort(key=lambda x: x[0])
    # Deduplicate by dish name prefix for variety
    seen_names: set[str] = set()
    picked: list[RecommendationItem] = []
    for _, item in candidates:
        base = item.dish.name.split(" (")[0].lower()
        if base in seen_names:
            continue
        seen_names.add(base)
        picked.append(item)
        if len(picked) >= limit:
            break
    return Recommendations(meal_period=period, items=picked)
