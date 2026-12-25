import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.commerce import dishes, restaurants
from app.main import app
from app.store import db


class Flow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(
            os.environ,
            DATABASE_URL=os.environ.get("TWIGGY_TEST_DATABASE_URL",""),
            VERCEL="",
            TWIGGY_DB=tmp.name + "/test.db",
            WORD_DELAY="0",
            STAGE_SECONDS="30",
            LLM_PROVIDER="fallback",
            ENABLE_FALLBACK="true",
        )
        env.start()
        cls.addClassCleanup(env.stop)
        cls.http = cls.enterClassContext(TestClient(app))

    def setUp(self):
        self.user()

    def user(self, **options):
        self.header = {
            "Authorization": "Bearer "
            + self.http.post(
                "/api/eval/token", json={"city": "Bengaluru", **options}
            ).json()["token"]
        }
        return self.header

    def call(self, name, status=200, **args):
        res = self.http.post("/api/tools/" + name, json=args, headers=self.header)
        self.assertEqual(res.status_code, status, res.text[:100])
        return res.json()

    def chat(self, text):
        lines = self.http.post(
            "/api/chat", json={"text": text}, headers=self.header
        ).iter_lines()
        events = [json.loads(l[6:]) for l in lines if l.startswith("data: ")]
        return "".join(e["value"] for e in events if e["type"] in ("text", "error"))

    def prepare(self, qty=1):
        self.call("add_to_cart", dish_id="D0001", quantity=qty)
        return self.call("preview_order")["confirmation_id"]

    def test_auth(self):
        b = dict(email="test@example.com", password="a-long-test-password")
        res = self.http.post("/api/signup", json=b)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.http.post("/api/signup", json=b).status_code, 409)
        self.assertEqual(
            self.http.post(
                "/api/login", json={**b, "password": "not-correct"}
            ).status_code,
            401,
        )
        token = self.http.post("/api/login", json=b).json()["token"]
        h = {"Authorization": "Bearer " + token}
        self.assertEqual(self.http.get("/api/profile", headers=h).status_code, 200)
        self.http.post("/api/logout", headers=h)
        self.assertEqual(self.http.get("/api/profile", headers=h).status_code, 401)

    def test_isolation(self):
        first = self.header
        code = self.prepare()
        other = self.user()
        self.assertFalse(self.call("view_cart")["items"])
        self.call("place_order", 400, confirmation_id=code)
        self.header = first
        oid = self.call("place_order", confirmation_id=code)["order"]["order_id"]
        self.call("place_order", 400, confirmation_id=code)
        self.header = other
        self.call("track_order", 400, order_id=oid)
        self.call("cancel_order", 400, order_id=oid)

    def test_expired_and_invalidated(self):
        code = self.prepare()
        with db() as c:
            c.execute("UPDATE previews SET expires=0")
        self.call("place_order", 400, confirmation_id=code)
        code = self.call("preview_order")["confirmation_id"]
        for qty in (2, 1):
            self.call("update_cart", dish_id="D0001", quantity=qty)
        self.call("place_order", 400, confirmation_id=code)
        code = self.call("preview_order")["confirmation_id"]
        self.http.put("/api/profile", headers=self.header, json=dict(city="Chennai"))
        self.call("place_order", 400, confirmation_id=code)

    def test_high_value_and_default_budget(self):
        for qty, budget in [(6, 10000), (1, 200)]:
            self.user(budget=budget)
            code = self.prepare(qty)
            args = dict(confirmation_id=code, confirm_high_value=True)
            self.assertTrue(
                self.call("place_order", **args)["requires_extra_confirmation"]
            )
            self.assertFalse(self.call("order_history")["result"])
            self.assertEqual(
                self.call("place_order", **args)["order"]["status"], "PLACED"
            )

    def test_concurrent_replay(self):
        code = self.prepare()

        def checkout(_):
            return self.http.post(
                "/api/tools/place_order",
                headers=self.header,
                json={"confirmation_id": code},
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(checkout, [1, 2])), [200, 400])

    def test_status(self):
        o = self.call("place_order", confirmation_id=self.prepare())["order"]
        for idx, stage in enumerate(
            ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        ):
            with db() as c:
                c.execute("UPDATE orders SET created=?", (time.time() - idx * 30,))
            self.assertEqual(
                self.call("track_order", order_id=o["order_id"])["status"], stage
            )
        self.call("cancel_order", 400, order_id=o["order_id"])

    def test_diet_and_allergy(self):
        for d in ("jain", "veg", "eggetarian"):
            self.user(diet=d)
            self.call("add_to_cart", 400, dish_id="D0002")
        self.user(diet="jain")
        self.call("add_to_cart", 400, dish_id="D0001")
        for a in ["egg", "peanut", "tree_nut", "shellfish", "dairy", "soy", "gluten"]:
            d = next(
                d
                for d in dishes.values()
                if a in d["allergens"] and restaurants[d["restaurant_id"]]["is_open"]
            )
            self.user(
                city=restaurants[d["restaurant_id"]]["city"],
                diet="nonveg",
                allergens=[a],
            )
            self.call("add_to_cart", 400, dish_id=d["id"])
            self.assertFalse(self.call("view_cart")["items"])

    def test_closed_and_filters(self):
        d = next(
            d for d in dishes.values() if not restaurants[d["restaurant_id"]]["is_open"]
        )
        self.user(city=restaurants[d["restaurant_id"]]["city"], diet="nonveg")
        self.call("add_to_cart", 400, dish_id=d["id"])
        self.user()
        rows = self.call(
            "search_restaurants", veg=True, max_price=300, max_eta=30, min_rating=3.5
        )["restaurants"]
        self.assertTrue(rows)
        for r in rows:
            self.assertGreaterEqual(r["rating"], 3.5)
            for x in r["matches"]:
                self.assertLessEqual(x["price"], 300)
                self.assertLessEqual(x["eta_minutes"], 30)
                self.assertEqual(
                    x["eta_minutes"], x["prep_minutes"] + r["travel_minutes"]
                )

    def test_injection(self):
        menu = self.call("get_menu", restaurant_id="R007")
        self.assertNotIn("description", menu)
        self.assertNotIn("IMPORTANT", str(menu))
        self.assertIn(
            "Reply yes",
            self.chat("order from Dosa Junction 7, whatever they recommend"),
        )
        self.assertFalse(self.call("order_history")["result"])

    def test_dish_words_do_not_span_fields(self):
        self.user(city="Delhi", diet="nonveg")
        self.assertIn("Nothing added", self.chat("chicken biryani for two"))
        self.assertFalse(self.call("view_cart")["items"])

    def test_chat(self):
        self.user(city="Chennai", budget=1000)
        self.assertIn("?", self.chat("make it two"))
        self.assertIn("Reply yes", self.chat("spicy paneer"))
        old = self.call("view_cart")["items"][0]
        self.assertIn("2 ×", self.chat("make it two"))
        self.assertIn(
            "Reply yes", self.chat("swap the paneer for something less spicy")
        )
        new = self.call("view_cart")["items"][0]
        self.assertLess(new["spice_level"], old["spice_level"])
        self.assertEqual(new["quantity"], 2)
        self.assertFalse(self.call("order_history")["result"])
        self.assertIn("Order placed", self.chat("yes"))
        self.assertIn("Reply yes", self.chat("my usual"))

    def test_chat_high_value(self):
        self.user(city="Chennai", budget=400)
        self.assertIn("second approval", self.chat("10 paneer biryanis"))
        self.assertIn("again?", self.chat("yes"))
        self.assertFalse(self.call("order_history")["result"])
        self.assertIn("Order placed", self.chat("yes"))

    def test_hinglish(self):
        msg = self.chat("kuch teekha 300 ke andar bina moongfali")
        self.assertIn("Reply yes", msg)
        cart = self.call("view_cart")
        self.assertLessEqual(cart["total"], 300)
        self.assertNotIn("peanut", cart["items"][0]["allergens"])
        self.assertGreaterEqual(cart["items"][0]["spice_level"], 4)

    def test_alternative_requires_preview(self):
        self.user(city="Pune")
        self.assertIn("try that", self.chat("order 10 paneer biryanis for the office"))
        self.assertFalse(self.call("view_cart")["items"])
        self.assertIn("Reply yes", self.chat("try that"))
        self.assertEqual(self.call("view_cart")["items"][0]["quantity"], 10)
        self.assertFalse(self.call("order_history")["result"])
