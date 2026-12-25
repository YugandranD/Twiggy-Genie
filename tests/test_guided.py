"""Regression tests for bounded model selection and real cart effects."""
import json
import unittest

from app.genie import guided_request
from app.providers.base import ProviderResponse, Usage
import test_agent_and_guardrails as harness


class GuidedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.AgentAndGuardrailsTest.setUpClass()
        cls.addClassCleanup(harness.AgentAndGuardrailsTest.doClassCleanups)
        cls.api = harness.AgentAndGuardrailsTest()

    def setUp(self):
        self.addCleanup(harness.set_override_providers, None)

    def rank(self, messages, tools):
        self.assertFalse(tools)
        rows = json.loads(messages[-1]["content"])["rows"]
        return ProviderResponse(text=rows[-1][0], usage=Usage(45, 4))

    def test_browse_and_unknown_qualifiers_are_not_orders(self):
        for text in ("show me Jain lunch", "no chicken biryani for two",
                     "a vegan dinner under 300", "is it spicy?", "a dessert without sesame"):
            self.assertFalse(guided_request(text), text)

    def test_ranker_cannot_add_unavailable_food(self):
        fake = harness.ScriptedProvider(steps=[self.rank])
        harness.set_override_providers([fake])
        h = self.api.user(city="Chennai", diet="nonveg", allergens=["shellfish"])
        events = self.api.chat_events(h, "I want prawn curry")
        self.assertEqual(fake.calls, 1)
        self.assertIn("Nothing added", "".join(e["value"] for e in events if e["type"] == "text"))
        self.assertFalse(any(e["type"] == "preview" for e in events))
        self.assertEqual(self.api.http.post("/api/tools/view_cart", headers=h, json={}).json()["items"], [])

    def test_invented_id_fails_over_before_write(self):
        bad = harness.ScriptedProvider(steps=[lambda m,t: ProviderResponse(text="D9999")])
        good = harness.ScriptedProvider(name="groq", steps=[self.rank])
        harness.set_override_providers([bad, good])
        h = self.api.user(diet="veg", allergens=["dairy"])
        events = self.api.chat_events(h, "a vegetarian lunch without dairy under 350")
        meta = next(e["value"] for e in events if e["type"] == "meta")
        self.assertEqual(meta["provider"], "groq")
        self.assertTrue(meta["fallback"])
        preview = next(e["value"] for e in events if e["type"] == "preview")
        self.assertLessEqual(preview["total"], 350)
        self.assertNotIn("dairy", preview["items"][0]["allergens"])
        self.assertEqual(len(preview["items"]), 1)
        self.assertFalse(any(e["type"] == "order" for e in events))

    def test_quantity_and_double_approval(self):
        fake = harness.ScriptedProvider(steps=[self.rank])
        harness.set_override_providers([fake])
        h = self.api.user(city="Chennai", budget=5000)
        events = self.api.chat_events(h, "order 10 paneer biryanis")
        preview = next(e["value"] for e in events if e["type"] == "preview")
        self.assertEqual(preview["items"][0]["quantity"], 10)
        self.assertGreater(preview["total"], 2000)
        self.assertFalse(any(e["type"] == "order" for e in self.api.chat_events(h, "yes")))
        self.assertTrue(any(e["type"] == "order" for e in self.api.chat_events(h, "yes")))
        self.assertEqual(fake.calls, 1)
