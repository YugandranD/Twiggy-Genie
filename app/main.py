import asyncio
import json
import logging
import mimetypes
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

# Ensure Windows serves .js with an executable MIME type when nosniff is enabled
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import store as st
from .commerce import dishes, mcp, restaurants
from .config import get_settings
from .genie import respond
from .providers.base import ProviderError
from .providers.factory import get_provider_status

transport = mcp.streamable_http_app()
_cfg = get_settings()


@asynccontextmanager
async def lifespan(app):
    st.init()
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        st.postgres.close()


app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_cfg.allowed_hosts)
locks = [asyncio.Lock() for _ in range(64)]

PUBLIC_API_PATHS = {
    "/api/login",
    "/api/signup",
    "/api/eval/token",
    "/api/health",
    "/api/status",
}


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    is_group_public = path.startswith("/api/group/") and (
        request.method == "GET" or path.endswith("/items")
    )
    if (
        (path.startswith("/mcp") or path.startswith("/api/"))
        and path not in PUBLIC_API_PATHS
        and not is_group_public
    ):
        raw = request.headers.get("authorization", "")
        user = await asyncio.to_thread(st.identify,raw[7:]) if raw.lower().startswith("bearer ") else None
        if not user:
            return JSONResponse(
                {"detail": "Sign in again"}, 401, headers={"WWW-Authenticate": "Bearer"}
            )
        st.uid.set(user)
    if (
        path.startswith("/mcp")
        and request.headers.get("origin")
        and request.headers["origin"]
        not in [
            "https://" + request.headers["host"],
            "http://" + request.headers["host"],
        ]
    ):
        return JSONResponse({"detail": "Origin rejected"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
        "object-src 'none'; base-uri 'none'"
    )
    return response


@app.get("/api/health")
def health():
    try:
        with st.db() as c:
            c.execute("SELECT 1 FROM users LIMIT 0")
    except Exception:
        raise HTTPException(503,"Database unavailable")
    return {
        "storage":"postgresql" if os.getenv("DATABASE_URL") else "sqlite",
        "ok": True,
        "restaurants": len(restaurants),
        "dishes": len(dishes),
    }


@app.get("/api/status")
def status():
    info = get_provider_status()
    return {
        **info,
        "restaurants": len(restaurants),
        "dishes": len(dishes),
    }


@app.post("/api/eval/token")
def evaluate(profile: st.Profile):
    return st.issue(profile)


@app.post("/api/signup")
def signup(body: st.Signup):
    return st.issue(body.profile, body)


@app.post("/api/login")
def login(body: st.Login):
    return st.issue(login=body)


@app.post("/api/logout")
def logout(request: Request):
    with st.db() as c:
        if isinstance(c,st.postgres.Statements):
            c.execute("SELECT set_config('twiggy.token',?,true)",(st.digest(request.headers["authorization"][7:]),))
        c.execute(
            "DELETE FROM sessions WHERE hash=?",
            (st.digest(request.headers["authorization"][7:]),),
        )
    return {"ok": True}


@app.get("/api/profile")
def profile():
    with st.db() as c:
        return st.profile(c)


@app.put("/api/profile")
def save(p: st.Profile):
    with st.db() as c:
        c.execute(
            "UPDATE users SET profile=? WHERE id=?", (p.model_dump_json(), st.uid.get())
        )
        for table in ("cart", "previews", "chat", "messages"):
            c.execute(f"DELETE FROM {table} WHERE user=?", (st.uid.get(),))
    return p


@app.post("/api/chat/reset")
def reset_chat():
    with st.db() as c:
        c.execute("DELETE FROM chat WHERE user=?", (st.uid.get(),))
        c.execute("DELETE FROM messages WHERE user=?", (st.uid.get(),))
    return {"ok": True}


async def invoke(name, args):
    try:
        _, data = await mcp.call_tool(name, args)
        return data
    except ToolError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/tools/{name}")
async def tool(name: str, args: dict):
    return await invoke(name, args)


class Turn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def event(kind, value):
    return "data: " + json.dumps({"type": kind, "value": value}) + "\n\n"


@app.post("/api/chat")
async def chat(turn: Turn):
    async def stream():
        q = asyncio.Queue()

        async def emit(kind, value):
            await q.put(event(kind, value))
            await asyncio.sleep(0)

        async def run():
            try:
                async with locks[st.uid.get() % len(locks)]:
                    with st.turn_lease() as acquired:
                        if not acquired:
                            await emit("error","Another message is in progress. Please retry shortly.")
                            return
                        reply = await asyncio.wait_for(respond(turn.text, emit),timeout=100)
                delay = float(os.getenv("WORD_DELAY", str(get_settings().word_delay)))
                for word in reply.split(" "):
                    await emit("text", word + " ")
                    if delay > 0:
                        await asyncio.sleep(delay)
            except ToolError as exc:
                await emit("error", str(exc))
            except ProviderError as exc:
                await emit("error", f"AI provider unavailable: {exc}")
            except Exception:
                logging.exception("Chat error")
                await emit(
                    "error",
                    "Could not complete the request. Check your cart and orders.",
                )
            finally:
                await q.put(None)

        task = asyncio.create_task(run())
        try:
            while (chunk := await q.get()) is not None:
                yield chunk
        finally:
            await task

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/api/live/{order_id}")
async def live(order_id: str):
    async def stream():
        prev = None
        deadline = time.monotonic()+42
        while time.monotonic()<deadline:
            try:
                o = await invoke("track_order", {"order_id": order_id})
            except HTTPException:
                return
            if o["status"] != prev:
                yield event("order", o)
            else:
                yield ": heartbeat\n\n"
            prev = o["status"]
            if prev in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(3)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


# --- Group Ordering (Bonus Feature: secure shared invitation links) ---

class GroupCreate(BaseModel):
    title: str = Field(default="Team lunch", min_length=1, max_length=80)


class GroupItemAdd(BaseModel):
    member: str = Field(min_length=1, max_length=40)
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)


class GroupItemRemove(BaseModel):
    member: str = Field(min_length=1, max_length=40)
    dish_id: str


def _serialize_group(c, code: str):
    g = c.execute(
        "SELECT * FROM groups WHERE code=? AND expires>?", (code, time.time())
    ).fetchone()
    if not g:
        raise HTTPException(404, "Group order link expired or not found")
    rows = c.execute(
        "SELECT member, dish, qty FROM group_items WHERE code=? ORDER BY member,dish",
        (code,),
    ).fetchall()
    items = []
    total = 0
    for row in rows:
        d = dishes.get(row["dish"])
        if not d:
            continue
        r = restaurants.get(d["restaurant_id"])
        subtotal = d["price"] * row["qty"]
        total += subtotal
        items.append(
            {
                "member": row["member"],
                "dish_id": d["id"],
                "name": d["name"],
                "restaurant_id": d["restaurant_id"],
                "restaurant_name": r["name"] if r else "",
                "veg_type": d["veg_type"],
                "price": d["price"],
                "quantity": row["qty"],
                "subtotal": subtotal,
            }
        )
    rest = restaurants.get(g["restaurant_id"]) if g["restaurant_id"] else None
    return {
        "code": g["code"],
        "title": g["title"],
        "city": g["city"],
        "restaurant_id": g["restaurant_id"],
        "restaurant_name": rest["name"] if rest else None,
        "items": items,
        "total": total,
        "expires_at": g["expires"],
    }


@app.post("/api/group")
def create_group(body: GroupCreate):
    code = secrets.token_urlsafe(9)
    with st.db(group=code) as c:
        p = st.profile(c)
        now = time.time()
        c.execute(
            "INSERT INTO groups(code, owner, city, restaurant_id, title, created, expires) VALUES(?,?,?,?,?,?,?)",
            (code, st.uid.get(), p.city, None, body.title.strip(), now, now + 21600),
        )
        return _serialize_group(c, code)


@app.get("/api/group/{code}")
def get_group(code: str):
    with st.db(group=code) as c:
        return _serialize_group(c, code)


@app.post("/api/group/{code}/items")
def add_group_item(code: str, body: GroupItemAdd):
    d = dishes.get(body.dish_id)
    if not d:
        raise HTTPException(400, "Unknown dish")
    r = restaurants.get(d["restaurant_id"])
    if not r or not r["is_open"]:
        raise HTTPException(400, "Restaurant is currently closed")
    with st.db(group=code) as c:
        g = c.execute(
            "SELECT * FROM groups WHERE code=? AND expires>?", (code, time.time())
        ).fetchone()
        if not g:
            raise HTTPException(404, "Group order link expired or not found")
        if r["city"] != g["city"]:
            raise HTTPException(400, f"Pick a dish from {g['city']}")
        if g["restaurant_id"] and g["restaurant_id"] != r["id"]:
            raise HTTPException(400, "All group items must be from the same restaurant")
        c.execute(
            "UPDATE groups SET restaurant_id=? WHERE code=?", (r["id"], code)
        )
        c.execute(
            """
            INSERT INTO group_items(code, member, dish, qty) VALUES(?,?,?,?)
            ON CONFLICT(code, member, dish) DO UPDATE SET qty=CASE WHEN group_items.qty+excluded.qty>50 THEN 50 ELSE group_items.qty+excluded.qty END
            """,
            (code, body.member.strip(), d["id"], body.quantity),
        )
        return _serialize_group(c, code)


@app.delete("/api/group/{code}/items")
def remove_group_item(code: str, body: GroupItemRemove):
    with st.db(group=code) as c:
        g = c.execute(
            "SELECT * FROM groups WHERE code=? AND expires>?", (code, time.time())
        ).fetchone()
        if not g:
            raise HTTPException(404, "Group order link expired or not found")
        c.execute(
            "DELETE FROM group_items WHERE code=? AND member=? AND dish=?",
            (code, body.member.strip(), body.dish_id),
        )
        remaining = c.execute(
            "SELECT COUNT(*) AS remaining FROM group_items WHERE code=?", (code,)
        ).fetchone()["remaining"]
        if remaining == 0:
            c.execute("UPDATE groups SET restaurant_id=NULL WHERE code=?", (code,))
        return _serialize_group(c, code)


@app.post("/api/group/{code}/import")
async def import_group_to_cart(code: str):
    """Host imports group items into their own cart. Revalidates every diet & allergen guardrail."""
    with st.db(group=code) as c:
        g = _serialize_group(c, code)
    if not g["items"]:
        raise HTTPException(400, "Group cart is empty")
    aggregated: dict[str, int] = {}
    for item in g["items"]:
        aggregated[item["dish_id"]] = aggregated.get(item["dish_id"], 0) + item["quantity"]
    await invoke("clear_cart", {})
    skipped = []
    added = 0
    for dish_id, qty in aggregated.items():
        try:
            await invoke("add_to_cart", {"dish_id": dish_id, "quantity": min(100, qty)})
            added += 1
        except HTTPException as exc:
            skipped.append({"dish_id": dish_id, "reason": exc.detail})
    cart_data = await invoke("view_cart", {})
    return {"cart": cart_data, "added": added, "skipped": skipped}


app.router.routes.extend(transport.routes)
app.mount("/", StaticFiles(directory=Path(__file__).parents[1] / "web", html=True))
