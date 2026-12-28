"""Tests for tools/validate_claims.py and the claim register. Standard library only."""

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import validate_claims  # noqa: E402

CHAPTERS_DIR = REPO / "en" / "chapters"
REGISTER_PATH = REPO / "scorecard" / "claims.json"
SCHEMA_PATH = REPO / "scorecard" / "schema.json"


class RegisterTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.register = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def errors(self, register=None):
        return validate_claims.validate(register or self.register, self.schema, CHAPTERS_DIR)

    def mutated(self, index=0, **changes):
        """A deep copy of the register with one claim changed (synthetic, never written)."""
        register = copy.deepcopy(self.register)
        register["claims"][index].update(changes)
        return register

    def first_of_type(self, claim_type):
        return next(i for i, c in enumerate(self.register["claims"]) if c["claim_type"] == claim_type)


class TestRegister(RegisterTestCase):
    def test_register_is_valid(self):
        self.assertEqual(self.errors(), [])

    def test_every_quote_is_verbatim_in_its_chapter(self):
        for claim in self.register["claims"]:
            text = (CHAPTERS_DIR / claim["chapter_file"]).read_text(encoding="utf-8")
            self.assertIn(claim["quote"], text, claim["id"])
            self.assertIn(claim["quote"], text.split("\n")[claim["paragraph"] - 1], claim["id"])
        broken = self.mutated(quote=self.register["claims"][0]["quote"] + " SYNTHETIC ADDITION")
        self.assertTrue(any("verbatim" in e for e in self.errors(broken)))

    def test_every_chapter_has_claims(self):
        self.assertEqual({c["chapter"] for c in self.register["claims"]}, set(range(1, 12)))
        files = sorted(p.name for p in CHAPTERS_DIR.glob("[0-9][0-9]-*.md"))
        self.assertEqual(sorted({c["chapter_file"] for c in self.register["claims"]}), files)
        without_11 = copy.deepcopy(self.register)
        without_11["claims"] = [c for c in without_11["claims"] if c["chapter"] != 11]
        self.assertTrue(any("chapter 11" in e for e in self.errors(without_11)))

    def test_claim_ids_unique_and_stable(self):
        ids = [c["id"] for c in self.register["claims"]]
        self.assertEqual(len(ids), len(set(ids)))
        for claim in self.register["claims"]:
            digest = hashlib.sha1(claim["quote"].encode("utf-8")).hexdigest()[:8]
            self.assertEqual(claim["id"], f"sn-{claim['chapter']:02d}-{digest}")
        duplicated = copy.deepcopy(self.register)
        duplicated["claims"].append(copy.deepcopy(duplicated["claims"][0]))
        self.assertTrue(any("duplicate id" in e for e in self.errors(duplicated)))
        renamed = self.mutated(id="sn-01-00000000")
        self.assertTrue(any("does not match" in e for e in self.errors(renamed)))

    def test_dated_forecast_has_a_year(self):
        dated = [c for c in self.register["claims"] if c["claim_type"] == "dated_forecast"]
        self.assertTrue(dated)
        for claim in dated:
            self.assertTrue(claim["years"] or claim.get("horizon", {}).get("target_year"), claim["id"])
        index = next(i for i, c in enumerate(self.register["claims"]) if c["claim_type"] == "forecast" and not c["years"])
        broken = self.mutated(index, claim_type="dated_forecast")
        self.assertTrue(any("dated_forecast" in e for e in self.errors(broken)))

    def test_status_is_unreviewed_until_signed(self):
        for claim in self.register["claims"]:
            self.assertEqual(claim["status"], "unreviewed")
            self.assertIsNone(claim["verdict"])
            self.assertIsNone(claim["signed_by"])
        verdict_no_signature = self.mutated(verdict="held")
        self.assertTrue(any("signed_by" in e for e in self.errors(verdict_no_signature)))
        verdict_still_unreviewed = self.mutated(verdict="held", signed_by="Synthetic Reviewer")
        self.assertTrue(any("status" in e for e in self.errors(verdict_still_unreviewed)))
        signed_without_verdict = self.mutated(status="signed", signed_by="Synthetic Reviewer")
        self.assertTrue(any("verdict" in e for e in self.errors(signed_without_verdict)))
        signed = self.mutated(verdict="held", signed_by="Synthetic Reviewer", status="signed")
        self.assertEqual(self.errors(signed), [])

    def test_chapter_files_unchanged(self):
        recorded = self.register["meta"]["chapter_sha256"]
        self.assertEqual(len(recorded), 11)
        for path in sorted(CHAPTERS_DIR.glob("[0-9][0-9]-*.md")):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), recorded[path.name], path.name)
        broken = copy.deepcopy(self.register)
        name = sorted(recorded)[0]
        broken["meta"]["chapter_sha256"][name] = "0" * 64
        self.assertTrue(any(name in e and "changed" in e for e in self.errors(broken)))

    def test_schema_enums_are_enforced(self):
        self.assertTrue(any("claim_type" in e for e in self.errors(self.mutated(claim_type="opinion"))))
        self.assertTrue(any("status" in e for e in self.errors(self.mutated(status="published"))))
        self.assertTrue(any("verdict" in e for e in self.errors(self.mutated(verdict="vindicated", signed_by="Synthetic Reviewer", status="signed"))))
        missing = copy.deepcopy(self.register)
        del missing["claims"][0]["anchor"]
        self.assertTrue(any("anchor" in e for e in self.errors(missing)))
        extra = self.mutated(surprise="x")
        self.assertTrue(any("surprise" in e for e in self.errors(extra)))

    def test_horizon_text_and_years_come_from_the_quote(self):
        index = next(i for i, c in enumerate(self.register["claims"]) if "horizon" in c)
        broken = self.mutated(index, horizon={"text": "by a synthetic date", "target_year": 2030})
        self.assertTrue(any("horizon" in e for e in self.errors(broken)))
        self.assertTrue(any("years" in e for e in self.errors(self.mutated(years=[1066]))))


if __name__ == "__main__":
    unittest.main()
