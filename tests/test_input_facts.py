from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from input_facts import fill_prompt_facts


class InputFactTests(unittest.TestCase):
    def test_scoped_facts_preserve_input_and_leave_other_samples_alone(self):
        original = {"samples": [{"injection_id": "I01", "role": "unknown"}, {"injection_id": "I02"}]}
        saved = deepcopy(original)
        prompt = ("本批所有进样的采集方法为 LC1。进样 I01 的角色为反应。进样 I01 的底物编号为 S01。"
                  "进样 I01 的添加剂为 DBU。injection I01 conditions.pressure (bar)=1.5")
        batch, facts, conflicts = fill_prompt_facts(original, prompt)
        self.assertEqual(original, saved)
        self.assertEqual(conflicts, [])
        a, b = batch["samples"]
        self.assertEqual(a, {"injection_id": "I01", "role": "reaction", "method_id": "LC1",
                             "substrate_id": "S01", "conditions": {"additive": "DBU", "pressure (bar)": 1.5}})
        self.assertEqual(b, {"injection_id": "I02", "method_id": "LC1"})
        self.assertEqual(len(facts), 6)
        self.assertTrue(all(f["source"] == "prompt" and f["quote"] in prompt for f in facts))
        json.dumps((batch, facts, conflicts), allow_nan=False)

    def test_conflicts_preserve_source_and_both_prompt_statements(self):
        batch = {"samples": [{"injection_id": "I01", "method_id": "LC1"}, {"injection_id": "I02"}]}
        prompt = ("batch method_id=LC2; injection I02 role=standard; injection I02 role=qc; "
                  "injection I02 substrate_id=S02")
        filled, facts, conflicts = fill_prompt_facts(batch, prompt)
        self.assertEqual(filled["samples"][0], batch["samples"][0])
        self.assertEqual(filled["samples"][1], {"injection_id": "I02", "method_id": "LC2", "substrate_id": "S02"})
        self.assertEqual({f["field"] for f in facts}, {"method_id", "substrate_id"})
        by_field = {f["field"]: f for f in conflicts}
        self.assertEqual((by_field["method_id"]["existing"], by_field["method_id"]["incoming"]), ("LC1", "LC2"))
        role = by_field["role"]
        self.assertEqual((role["existing"], role["incoming"]), ("standard", "qc"))
        self.assertIn(role["existing_quote"], prompt)
        self.assertIn(role["quote"], prompt)

    def test_explicit_ambiguous_quantity_is_retained_as_a_question(self):
        original = {"samples": [{"injection_id": "I01"}]}
        prompt = "进样 I01 的温度为 80。"
        filled, facts, problems = fill_prompt_facts(original, prompt)
        self.assertEqual(filled, original)
        self.assertEqual(facts, [])
        issue, = problems
        self.assertEqual((issue["scope"], issue["reason"], issue["incoming"]), ("I01", "invalid_condition", 80))
        self.assertIn(issue["quote"], prompt)
        self.assertIn("unit", issue["action"])

    def test_inherited_condition_compared_even_when_reaction_id_comes_later(self):
        batch = {"samples": [{"injection_id": "I01"}],
                 "reactions": {"R01": {"conditions": {"添加剂": "DBU", "Temperature (K)": 298.15}}}}
        prompt = ("injection I01 conditions.additive=TEA; injection I01 conditions.temperature_C=25; "
                  "injection I01 reaction_id=R01")
        filled, facts, conflicts = fill_prompt_facts(batch, prompt)
        self.assertEqual(filled["samples"], [{"injection_id": "I01", "reaction_id": "R01"}])
        self.assertEqual([(c["existing_source"], c["existing"], c["incoming"]) for c in conflicts],
                         [("reaction.conditions.添加剂", "DBU", "TEA")])
        self.assertEqual([f["status"] for f in facts if f["field"] == "conditions.temperature_C"], ["confirmed"])

    def test_unknown_ambiguous_and_unscoped_values_never_create_or_guess_injections(self):
        batch = {"samples": [{"injection_id": "same"}, {"injection_id": "same"}, {"sample_id": "missing"}]}
        prompt = "injection same role=blank; injection absent role=qc; batch method_id=M1; batch role=standard"
        filled, facts, conflicts = fill_prompt_facts(batch, prompt)
        self.assertEqual(filled, batch)
        self.assertFalse(facts)
        self.assertEqual([c["reason"] for c in conflicts],
                         ["ambiguous_injection", "unknown_injection", "missing_injection_id"])

    def test_negation_mention_hypothesis_question_and_example_are_ignored(self):
        batch = {"samples": [{"injection_id": "I01"}]}
        prompt = ("不要将进样 I01 的角色设为空白。进样 I01 的方法编号可能为 M1。"
                  "进样 I01 的底物编号为 S01 或 S02。injection I01 role=blank? "
                  "例如进样 I01 的角色为反应样品。\n"
                  "Examples:\ninjection I01 role=standard\n\n"
                  "进样 I01 的条件.添加剂=未知。batch method_id=<method>。injection I01 data_file=/other/path")
        self.assertEqual(fill_prompt_facts(batch, prompt), (batch, [], []))

    def test_identifiers_with_spaces_and_repeated_matching_values(self):
        batch = {"samples": [{"injection_id": "run 1", "conditions": {"substrate_id": "S1"}}]}
        prompt = ('injection "run 1" substrate_id=S1; injection "run 1" method_id="LC run 1"; '
                  '进样 "run 1" 的方法编号为 "LC run 1"')
        filled, facts, conflicts = fill_prompt_facts(batch, prompt)
        self.assertFalse(conflicts)
        self.assertEqual(filled["samples"][0]["method_id"], "LC run 1")
        self.assertNotIn("substrate_id", filled["samples"][0])
        self.assertEqual(len(facts), 3)

    def test_malformed_existing_condition_container_stays_available_for_review(self):
        batch = {"samples": [{"injection_id": "I01", "conditions": None}]}
        filled, facts, conflicts = fill_prompt_facts(batch, "进样 I01 的溶剂为甲醇。")
        self.assertEqual(filled, batch)
        self.assertFalse(facts)
        self.assertEqual(conflicts[0]["existing_source"], "sample.conditions")

    def test_only_filename_placeholder_can_be_replaced_without_conflict(self):
        batch = {"samples": [{"injection_id": "I01", "sample_id": "I01", "sample_id_source": "filename",
                              "role": "unknown", "mapping_status": "not_in_sample_table"}]}
        filled, facts, conflicts = fill_prompt_facts(batch, "进样 I01 的样品编号为 S01。进样 I01 的角色为空白。")
        self.assertFalse(conflicts)
        self.assertEqual(filled["samples"][0]["sample_id"], "S01")
        self.assertEqual(filled["samples"][0]["sample_id_source"], "prompt")
        self.assertEqual(filled["samples"][0]["role"], "blank")
        self.assertEqual(len(facts), 2)
        changed, _, conflicts = fill_prompt_facts(filled, "injection I01 sample_id=S02")
        self.assertEqual(changed, filled)
        self.assertEqual((conflicts[0]["existing"], conflicts[0]["incoming"]), ("S01", "S02"))
        disputed, facts, conflicts = fill_prompt_facts(batch, "injection I01 sample_id=S01; injection I01 sample_id=S02")
        self.assertEqual(disputed, batch)
        self.assertFalse(facts)
        self.assertEqual(conflicts[0]["reason"], "prompt_conflict")
