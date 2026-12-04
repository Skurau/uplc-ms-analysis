from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from input_evidence import merge_evidence
from input_facts import fill_prompt_facts


def entry(kind="injection_id", ident="I1", source="table", **values):
    return {kind: ident, "values": values, "source": source, "quote": f"{source} row 1"}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.batch = {"samples": [{"injection_id": "I1", "sample_id": "I1", "sample_id_source": "filename",
                                   "role": "unknown", "reaction_id": "R1"}]}

    def test_placeholder_replaced_and_explicit_mapping_retained(self):
        original = self.batch["samples"][0]
        batch, facts, pending = merge_evidence(self.batch, [entry(sample_id="S1", role="blank")])
        self.assertFalse(pending)
        self.assertEqual(original["sample_id"], "I1")
        self.assertEqual(batch["samples"][0]["sample_id_source"], "evidence")
        self.assertEqual(batch["samples"][0]["role"], "blank")
        self.assertEqual(len(facts), 2)
        _, _, conflict = merge_evidence(batch, [entry(source="log", sample_id="S2")], facts)
        self.assertEqual(conflict[0]["existing_source"], "table")
        self.assertEqual(conflict[0]["existing_quote"], "table row 1")

    def test_two_conflicting_excerpts_leave_field_unfilled_and_trace_both(self):
        a, b = entry(source="a", conditions={"添加剂": "DBU"}), entry(source="b", conditions={"additive": "TEA"})
        for entries in ([a, b], [b, a]):
            batch, facts, pending = merge_evidence(self.batch, entries)
            self.assertEqual(batch, self.batch)
            self.assertFalse(facts)
            self.assertEqual(len(pending), 1)
            self.assertEqual({pending[0]["quote"], pending[0]["existing_quote"]}, {"a row 1", "b row 1"})
            self.assertEqual({pending[0]["incoming"], pending[0]["existing"]}, {"DBU", "TEA"})

    def test_prompt_and_excerpt_conflict_traces_both(self):
        line = "进样 I1 的采集方法为 M1"
        batch, facts, _ = fill_prompt_facts(self.batch, line)
        filled, _, conflicts = merge_evidence(batch, [entry(method_id="M2")], facts)
        self.assertEqual(batch, filled)
        self.assertEqual(conflicts[0]["existing_quote"], line)
        self.assertEqual((conflicts[0]["existing_source"], conflicts[0]["source"]), ("prompt", "table"))

    def test_inheritance_preserves_values_and_reports_new_conflicts(self):
        batch = {**self.batch, "reactions": {"R1": {"conditions": {"Temperature (K)": 298.15}}}}
        filled, facts, conflicts = merge_evidence(batch, [entry(conditions={"temperature_C": 25})])
        self.assertEqual(filled, batch)
        self.assertEqual(facts[0]["status"], "confirmed")
        self.assertFalse(conflicts)
        anchored = entry("reaction_id", "R1", source="log", conditions={"添加剂": "DBU"})
        other = entry(conditions={"additive": "TEA"})
        _, _, conflict = merge_evidence(batch, [other, anchored])
        self.assertEqual(conflict[0]["existing_source"], "log")
        self.assertEqual(conflict[0]["existing_quote"], "log row 1")
        sample_batch, facts, _ = fill_prompt_facts(self.batch, "进样 I1 的添加剂为 TEA")
        filled, _, conflict = merge_evidence(sample_batch, [anchored], facts)
        self.assertEqual(filled, sample_batch)
        self.assertEqual(conflict[0]["existing_source"], "prompt")

    def test_typed_fields_reject_malformed_declarations_with_source(self):
        invalid = [entry(method_id={"id": "M"}), entry(sample_id=None), entry(role="unset"),
                   entry(conditions={"temperature_C": False}), entry(conditions={"time_h": {"n": 2}}),
                   entry(conditions={"温度": 25}), entry(conditions={"温度": {"value": 25, "unit": "unknown"}}),
                   entry("reaction_id", "R1", product={"smiles": ["C"]}),
                   entry("reaction_id", "R1", product={"mz_positive": True}),
                   entry("reaction_id", "R1", substrates=[None]), entry(reference_for=[{}])]
        for statement in invalid:
            with self.subTest(statement=statement), self.assertRaisesRegex(ValueError, "table"):
                merge_evidence(self.batch, [statement])

    def test_explicit_unit_converts_and_unqualified_numeric_prompt_does_not_fill(self):
        batch, facts, conflicts = fill_prompt_facts(self.batch, "进样 I1 的温度为25。")
        self.assertEqual((batch, facts), (self.batch, []))
        self.assertEqual([(issue["scope"], issue["reason"]) for issue in conflicts], [("I1", "invalid_condition")])
        filled, _, pending = merge_evidence(self.batch, [entry(conditions={"温度": {"value": 298.15, "unit": "K"}})])
        self.assertFalse(pending)
        self.assertEqual(filled["samples"][0]["conditions"], {"temperature_C": 25})

    def test_reaction_compounds_and_nested_values_never_overwrite(self):
        batch = {**self.batch, "reactions": {"R1": {"substrates": [{"smiles": "CC"}],
                                                  "product": {"formula": "C2H6"}}}}
        supplemental = entry("reaction_id", "R1", product={"formula": "C2H4", "mz_positive": 29.04},
                             substrates=[{"smiles": "C=C"}], internal_standard={"status": "none"})
        result, _, pending = merge_evidence(batch, [supplemental])
        reaction = result["reactions"]["R1"]
        self.assertEqual(reaction["product"], {"formula": "C2H6", "mz_positive": 29.04})
        self.assertEqual(reaction["substrates"], [{"smiles": "CC"}])
        self.assertEqual(reaction["internal_standard"], {"status": "none"})
        self.assertEqual({c["field"] for c in pending}, {"product.formula", "substrates"})
