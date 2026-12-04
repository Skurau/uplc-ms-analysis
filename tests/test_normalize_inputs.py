from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_inputs import inspect
from normalize_inputs import normalize_batch, normalize_condition, semantic_inputs


class NormalizeInputsTests(unittest.TestCase):
    def test_only_explicit_units_and_identifiers_are_normalized(self):
        cases = [
            ("Temperature (K)", "298.15", ("temperature_C", 25)),
            ("反应温度", {"value": 25, "unit": "℃"}, ("temperature_C", 25)),
            ("temperature", "25 °C", ("temperature_C", 25)),
            ("时间 (min)", "90", ("time_h", 1.5)),
            ("temperature", 25, ("temperature", 25)),
            ("Q （µL）", "100", ("Q (μL)", 100)),
            ("Q (mL)", "0.1", ("Q (μL)", 100)),
            ("Q (eq)", "1.00", ("Q (eq)", 1)),
            ("pH", "7.20", ("pH", 7.2)),
            ("底物编号", "001", ("substrate_id", "001")),
            ("添加剂", "DABOC", ("additive", "DABOC")),
            ("sensor (arb)", "001", ("sensor (arb)", "001")),
            ("Q (mL)", "trace", ("Q (mL)", "trace")),
        ]
        for key, value, expected in cases:
            with self.subTest(key=key, value=value):
                self.assertEqual(normalize_condition(key, value), expected)

    def test_roles_duplicates_and_disagreements_reach_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "trace.csv").touch()
            raw = {"layout": "plate", "task": "feature_tracking", "samples": [
                {"进样编号": " I1 ", "样品编号": "001", "样品类型": "反应", "well": "a01",
                 "反应板": "P", "data_file": "trace.csv", "conditions": {"pH": "7"}},
                {"injection_id": "I1", "sample_id": "002", "well": "A1", "plate_id": "P",
                 "data_file": "trace.csv", "conditions": {"温度 (℃)": "25", "temperature_C": 26}},
            ]}
            old = deepcopy(raw)
            batch, conflicts = normalize_batch(raw)
            self.assertEqual(raw, old)
            self.assertEqual(2, len(batch["samples"]))
            self.assertEqual(batch["samples"][0]["role"], "reaction")
            self.assertNotIn("role", batch["samples"][1])
            self.assertEqual([{"scope": "I1", "item": "temperature_C", "values": [25, 26]}], conflicts)
            missing = {issue["item"] for issue in inspect(batch, path)["missing"]}
            self.assertTrue({"duplicate_well", "duplicate_injection", "duplicate_source"} <= missing)

    def test_temperature_and_duration_without_a_verified_unit_need_review(self):
        batch, issues = normalize_batch({"samples": [{"injection_id": "I", "条件表": "appendix",
            "conditions": {"温度": 20, "反应时间": {"value": 36, "unit": "unknown"}},
            "method_id": "LC"}]})
        self.assertEqual({"temperature", "反应时间"}, {i["field"] for i in issues})
        self.assertTrue(all(i["item"] == "condition_unit" and i["scope"] == "I" for i in issues))
        self.assertEqual(issues, normalize_batch(batch)[1])
        for key, value in [("temperature_C", "25 °C"), ("time", "30 min")]:
            _, issues = normalize_batch({"samples": [{"conditions": {key: value}}]})
            self.assertEqual([], issues)

    def test_semantics_ignore_provenance_and_match_equivalent_encodings(self):
        table = {"source_workbook": "plate.xlsx", "layout": "plate", "task": "feature_tracking",
                 "format": "trace_csv", "samples": [
                     {"样品编号": "S02", "进样编号": "I2", "data_file": "old/b.csv", "反应板": "P",
                      "反应孔位": "a02", "样品类型": "主筛反应", "source_row": 8, "source_sheet": "表行",
                      "conditions": {"时间 (min)": "90", "底物编号": "001", "pH": "7.00"}},
                     {"sample_id": "S01", "injection_id": "I1", "data_file": "a.csv", "role": "质控"}]}
        manual = {"layout": "plate", "samples": [
            {"sample_id": "S01", "injection_id": "I1", "data_file": "mount/a.csv", "role": "qc"},
            {"sample_id": "S02", "injection_id": "I2", "plate_id": "P", "well": "A2", "data_file": "b.raw",
             "path": "new/b.csv", "format": "trace_csv", "substrate_id": "001",
             "conditions": {"time_h": 1.5, "pH": 7}}]}
        tasks = ["feature_tracking"]
        self.assertEqual(json.dumps(semantic_inputs(table, tasks), sort_keys=True),
                         json.dumps(semantic_inputs(manual, tasks), sort_keys=True))
        self.assertEqual(semantic_inputs(manual, tasks),
                         semantic_inputs({**manual, "targets": [], "reactions": {}}, tasks))
        self.assertNotEqual(semantic_inputs(table, tasks), semantic_inputs(table, ["known_target"]))
        for key, value in [("method_id", "LC2"), ("dilution_factor", 4), ("injection_volume_ul", 2),
                           ("normalizers", {"uv": {"standard_id": "IS1"}})]:
            changed = deepcopy(manual)
            changed["samples"][0][key] = value
            self.assertNotEqual(semantic_inputs(table, tasks), semantic_inputs(changed, tasks))

    def test_additive_amount_requires_a_dimension_and_retains_zero(self):
        for name in ("添加量", "additive_amount"):
            source = {"samples": [{"injection_id": "I", name: 0}]}
            batch, issues = normalize_batch(source)
            self.assertEqual(batch["samples"][0]["conditions"], {"additive_amount": 0})
            self.assertEqual([i["item"] for i in issues], ["condition_unit"])
            source["samples"][0][name] = {"value": 0, "unit": "mL"}
            batch, issues = normalize_batch(source)
            self.assertFalse(issues)
            self.assertEqual(batch["samples"][0]["conditions"], {"additive_amount (μL)": 0})

    def test_nested_method_evidence_survives_excluding_input_provenance(self):
        raw = {"samples": [{"injection_id": "I", "bottle": 2, "sample_id_source": "prompt",
                            "rt_alignment": {"offset_min": ".15", "source": "ref", "notes": "scan 22"}}]}
        facts = semantic_inputs(raw, [])
        self.assertNotIn("sample_id_source", facts["samples"][0])
        self.assertNotIn("bottle", facts["samples"][0])
        self.assertEqual({"offset_min": .15, "source": "ref", "notes": "scan 22"},
                         facts["samples"][0]["rt_alignment"])

    def test_chemical_identity_and_selected_reference_are_material(self):
        batch = {"reactions": {"R": {"conditions": {"溶剂": "THF"},
                                     "product": {"structure_ref": "P1"}, "substrates": [{"smiles": "CCN"}],
                                     "internal_standard": {"name": "IS", "amount_mg": 1}}},
                 "samples": [{"reaction_id": "R", "sample_id": "1", "injection_id": "I"}],
                 "reference_targets": [{"method_id": "M", "target_id": "T",
                                        "product": {"reference_injection_id": "ref"}}]}
        tasks = ["known_target"]
        copy = deepcopy(batch)
        del copy["reactions"]["R"]["conditions"]
        copy["samples"][0]["solvent"] = "THF"
        self.assertEqual(semantic_inputs(batch, tasks), semantic_inputs(copy, tasks))
        for field in ("product", "internal_standard"):
            copy = deepcopy(batch)
            copy["reactions"]["R"][field]["name"] = "different"
            self.assertNotEqual(semantic_inputs(batch, tasks), semantic_inputs(copy, tasks))
        copy = deepcopy(batch)
        copy["reference_targets"][0]["product"]["reference_injection_id"] = "other"
        self.assertNotEqual(semantic_inputs(batch, tasks), semantic_inputs(copy, tasks))
        standards = {"samples": [{"sample_type": "关环产物纯品"}]}
        facts = semantic_inputs(standards, tasks)["samples"][0]
        self.assertEqual((facts["role"], facts["sample_type"]), ("standard", "关环产物纯品"))


if __name__ == "__main__":
    unittest.main()
