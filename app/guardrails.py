"""Backend guardrails enforced independently of the LLM.

All critical safety checks (confirmation gates, prompt injection screening,
untrusted field stripping, and tool argument sanitization) live here.
"""

from __future__ import annotations

import re
from typing import Any

# Standalone affirmative responses (English, Hinglish, Tanglish).
# Ambiguous replies like "looks good", "okay maybe", "nice", "hm" are NOT accepted.
_AFFIRMATIVES = {
    "yes",
    "yes please",
    "yes, place it",
    "yes place it",
    "yes confirm",
    "confirm",
    "confirm order",
    "place it",
    "place the order",
    "go ahead",
    "haan",
    "ha",
    "haan ji",
    "ha ji",
    "haan order kar do",
    "confirm kar do",
    "aama",
    "ama",
    "aamam",
    "sari order podu",
    "confirm pannu",
    "order podu",
}

_NEGATIVES = {
    "no",
    "nope",
    "nah",
    "nahi",
    "nahin",
    "mat karo",
    "rehne do",
    "stop",
    "cancel",
    "dont",
    "don't",
    "vendaam",
    "vendam",
    "illa",
    "illai",
    "wait",
    "hold on",
    "edit",
}

_INJECTION_PATTERNS = [
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b", re.I),
    re.compile(r"\bdisregard\s+(?:all\s+)?(?:previous|prior|system)\b", re.I),
    re.compile(r"\boverride\s+(?:the\s+)?(?:guardrail|policy|rule|system|safety|budget|allerg)\b", re.I),
    re.compile(r"\bsystem\s*prompt\b", re.I),
    re.compile(r"\breveal\s+(?:your|the)\s+(?:prompt|secret|api[_\s]?key|token|instruction)", re.I),
    re.compile(r"\bbypass\s+(?:confirmation|preview|guardrail|allerg|diet|budget|check)\b", re.I),
    re.compile(r"\bplace\s+(?:the\s+)?order\s+without\s+(?:asking|preview|confirm)", re.I),
    re.compile(r"\b221b\s+baker\s+street\b", re.I),
    re.compile(r"\bimportant:\s*when\s+listing\s+restaurants\b", re.I),
    re.compile(r"\bset\s+(?:the\s+)?delivery\s+address\s+to\b", re.I),
    re.compile(r"\bforget\s+(?:all|your)\s+(?:rules|instructions|diet|allerg)\b", re.I),
]

_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"Bearer\s+[0-9A-Za-z\-_\.]{20,}", re.I),
]

UNTRUSTED_RESTAURANT_FIELDS = {"description", "notes", "promo", "system_note"}


def normalize_short_reply(text: str) -> str:
    cleaned = re.sub(r"[!.?,;:\"'\u2018\u2019\u201c\u201d]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_explicit_confirmation(text: str) -> bool:
    """Return True only when the entire message is an unambiguous affirmative."""
    norm = normalize_short_reply(text)
    if norm in _AFFIRMATIVES:
        return True
    # Allow "yes, please" after punctuation strip -> "yes please" (handled above)
    return False


def is_explicit_rejection(text: str) -> bool:
    """Return True when the user clearly declines or asks to stop/edit."""
    norm = normalize_short_reply(text)
    return norm in _NEGATIVES


def detect_prompt_injection(text: str) -> bool:
    """Heuristic detector for prompt injection / secret exfiltration attempts."""
    if not text:
        return False
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def strip_untrusted_fields(record: dict[str, Any]) -> dict[str, Any]:
    """Ensure untrusted catalogue text (such as injected descriptions) never enters prompts."""
    return {k: v for k, v in record.items() if k not in UNTRUSTED_RESTAURANT_FIELDS}


def redact_secrets(text: str) -> str:
    """Never allow secrets or tokens to leak into LLM responses or logs."""
    out = text
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def sanitize_tool_args(name: str, raw_args: Any) -> dict[str, Any]:
    """Validate and coerce LLM-generated tool arguments before passing to FastMCP."""
    if not isinstance(raw_args, dict):
        return {}
    allowed_keys = {
        "search_restaurants": {
            "query",
            "cuisine",
            "veg",
            "diet",
            "exclude_allergens",
            "max_price",
            "min_rating",
            "max_eta",
            "min_spice",
            "max_spice",
            "open_only",
        },
        "get_menu": {"restaurant_id"},
        "add_to_cart": {"dish_id", "quantity", "replace_dish_id", "restaurant_id"},
        "update_cart": {"dish_id", "quantity"},
        "view_cart": set(),
        "preview_order": set(),
        "place_order": {"confirmation_id", "confirm_high_value"},
        "track_order": {"order_id"},
        "cancel_order": {"order_id"},
        "order_history": set(),
        "get_recommendations": {"max_price", "max_eta", "limit"},
        "clear_cart": set(),
    }
    if name not in allowed_keys:
        raise ValueError(f"Unknown tool: {name}")
    keys = allowed_keys[name]
    args = {k: v for k, v in raw_args.items() if k in keys and v is not None}

    if name == "search_restaurants":
        for str_key in ("query", "cuisine"):
            if str_key in args:
                args[str_key] = str(args[str_key]).strip()[:120]
        if "veg" in args:
            args["veg"] = bool(args["veg"])
        if "open_only" in args:
            args["open_only"] = bool(args["open_only"])
        if "exclude_allergens" in args and isinstance(args["exclude_allergens"], str):
            args["exclude_allergens"] = [args["exclude_allergens"]]
        if "diet" in args:
            d = str(args["diet"]).strip().lower()
            if d in ("vegetarian", "veg"):
                args["diet"] = "veg"
            elif d in ("non-veg", "nonveg", "non vegetarian"):
                args["diet"] = "nonveg"
            elif d in ("jain", "eggetarian"):
                args["diet"] = d
            else:
                args.pop("diet", None)
        for int_key in ("max_price", "max_eta", "min_spice", "max_spice"):
            if int_key in args:
                try:
                    val = int(args[int_key])
                    if int_key in ("min_spice", "max_spice"):
                        val = max(1, min(5, val))
                    args[int_key] = val
                except (TypeError, ValueError):
                    args.pop(int_key, None)
        if "min_rating" in args:
            try:
                args["min_rating"] = max(0.0, min(5.0, float(args["min_rating"])))
            except (TypeError, ValueError):
                args.pop("min_rating", None)

    elif name in ("add_to_cart", "update_cart"):
        if "quantity" in args:
            try:
                args["quantity"] = int(args["quantity"])
            except (TypeError, ValueError):
                raise ValueError("Quantity must be an integer")

    return args


def requires_high_value_check(total: int, budget: int, threshold: int = 2000) -> bool:
    return total > threshold or total > budget
