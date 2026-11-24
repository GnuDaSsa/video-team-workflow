"""Replaces test_seedance_aside_owner_route.py (2026-11-23 Aside -> ego lite)."""
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "codex-skills" / "seedance-prompt-en"


class SeedanceEgoOwnerRouteTests(unittest.TestCase):
    def test_dispatcher_names_ego_space_as_source_of_truth(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("own ego lite space is the source of truth", text)
        self.assertIn("ego_bridge.py", text)
        self.assertIn("generate-once", text)
        self.assertNotIn("`aside repl`", text)
        self.assertNotIn("Runway visible Chrome is the source of truth", text)

    def test_production_has_one_ego_owner_and_no_other_browser(self):
        text = " ".join((SKILL / "seedance-production.md").read_text(encoding="utf-8").split())
        self.assertIn("ego lite is the only browser owner surface", text)
        self.assertIn("browser-operator.md", text)
        for forbidden in ("attachBrowserTab(targetId)", "Generate board in Aside", "visible Chrome Runway",
                          "Generate board in Chrome", "One logged-in Chrome", "verified native chooser"):
            self.assertNotIn(forbidden, text)

    def test_shared_contract_prohibits_browser_fallback(self):
        text = (SKILL / "seedance-shared-contract.md").read_text(encoding="utf-8")
        self.assertIn("BLOCKED_BROWSER_CONTROL_UNAVAILABLE", text)
        self.assertIn("switch to aside, chrome, safari, the in-app browser, computer use", text.lower())

    def test_operator_doc_is_ego_and_aside_doc_is_a_pointer(self):
        operator = (SKILL / "browser-operator.md").read_text(encoding="utf-8")
        for needed in ("vt-<project dir>-<lane>", "upload --binding", "UPLOAD_ATTEMPT_UNRESOLVED",
                       "generate_intents.jsonl", "handoff", "NATIVE_CHOOSER_RETIRED"):
            self.assertIn(needed, operator)
        self.assertIn("browser-operator.md", (SKILL / "aside-operator.md").read_text(encoding="utf-8"))

    def test_card_uses_generate_once_and_background_upload(self):
        card = (SKILL / "production-card.md").read_text(encoding="utf-8")
        self.assertIn("H generate-once", card)
        self.assertIn("B upload", card)
        self.assertNotIn("aside_bridge.py bind", card)
        self.assertNotIn("native chooser (`aside-operator.md`", card)

    def test_aside_bridge_is_a_refusing_stub(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("retired_aside_bridge", SKILL / "scripts" / "aside_bridge.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        self.assertEqual(module.browser_js("true")[0], 3)
        with self.assertRaisesRegex(ValueError, "ASIDE_RETIRED"):
            module.repl("x")

    def test_25_adapter_doc_routes_generate_and_download_through_ego(self):
        text = (ROOT / "codex-skills" / "seedance25-prompt-en" / "production.md").read_text(encoding="utf-8")
        self.assertIn("generate-once", text)
        self.assertIn("ego_bridge.py download", text)
        self.assertIn("browser-operator.md", text)


if __name__ == "__main__":
    unittest.main()
