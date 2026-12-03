import json
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_sources import derived_equivalents, load_batch


class BatchSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write_json(self, filename, value):
        path = self.root / filename
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def mapping(self, rows):
        book = Workbook()
        sheet = book.active
        sheet.title = "样品"
        sheet.append(["Source note"])
        sheet.append(["样品编号", "RAW 文件名", "样品类型", "反应板", "反应孔位", "Temperature (K)"])
        for row in rows:
            sheet.append(row)
        book.save(self.root / "Conditions.xlsx")
        book.close()

    def test_explicit_manifest_unchanged_and_ambiguous_directory(self):
        manifest = {"samples": [], "task": "feature_tracking", "project_specific": [17]}
        path = self.write_json("batch.json", manifest)
        self.assertEqual(load_batch(path), (manifest, self.root.resolve()))
        self.assertEqual(load_batch(self.root)[0], manifest)
        self.write_json("my_second_batch.json", {"layout": "individual", "samples": []})
        with self.assertRaisesRegex(ValueError, "Multiple batch manifests"):
            load_batch(self.root)

    def test_nested_plate_workbook_and_documented_reference(self):
        pack = self.root / "wrapper"
        raw = pack / "原始数据"
        inputs = pack / "输入"
        inputs.mkdir(parents=True)
        for name in ("run-Z-012.raw", "run-Z-ref.raw"):
            (raw / name).mkdir(parents=True)
        other = pack / "结果"
        other.mkdir()
        (other / "fake.raw").mkdir()
        (pack / "sample_原始交流与复核说明.md").write_text(
            "`run-Z-ref.raw` 为产物纯品。\n", encoding="utf-8")
        w = Workbook()
        sheet = w.active
        sheet.title = "Panel_42℃"
        for row in (["Panel | 42℃ | 试验"], ["表列溶剂，常规孔不加添加剂。"],
                    [None, 1], ["A", "A1 · Z-012\nTHF\nReagent-X 4.8 mg\n3 h\n+ Base 1 μL"]):
            sheet.append(row)
        w.save(inputs / "最终8列板位.xlsx")
        w.close()
        manifest, root = load_batch(self.root)
        self.assertEqual(root, raw.resolve())
        self.assertEqual(manifest["layout"], "plate")
        run, ref = manifest["samples"]
        self.assertEqual((run["sample_id"], run["well"], run["plate_id"]), ("Z-012", "A1", "Panel"))
        self.assertEqual(run["conditions"], {"溶剂": "THF", "温度 (°C)": 42, "Reagent-X (mg)": 4.8,
                                             "时间 (h)": 3, "添加剂": "Base", "添加量 (μL)": 1})
        self.assertEqual((ref["sample_id"], ref["role"]), ("Z-ref", "standard"))
        self.assertTrue(ref["role_source"].endswith(".md:1"))

    def test_mapping_preserves_order_status_and_unmapped_acquisitions(self):
        self.mapping([["Ref", "z.raw", "保环产物纯品"],
                      ["Run", "b.raw", "参照反应", "Plate7", "H12", 273.15],
                      ["Missing", "offline.raw", "待核"]])
        for name in ("b.raw", "u.raw", "z.raw"):
            (self.root / name).mkdir()
        (self.root / "b.raw" / "_HEADER.TXT").write_text(
            "$$ Inlet Method: Z:\\acq\\LC\n$$ MS Method: Z:\\acq\\MS.exp\n", encoding="ascii")
        (self.root / "u.raw" / "nested.raw").mkdir()
        manifest, base = load_batch(self.root)
        self.assertEqual(base, self.root.resolve())
        self.assertEqual(manifest["layout"], "plate")
        self.assertEqual(manifest["source_notes"], ["Source note"])
        ref, run, missing, unmatched = manifest["samples"]
        self.assertEqual([s["sample_id"] for s in manifest["samples"]], ["Ref", "Run", "Missing", "u"])
        self.assertEqual(ref["role"], "standard")
        self.assertNotIn("plate_id", ref)
        self.assertEqual(run["role"], "reaction")
        self.assertEqual(run["source_row"], 4)
        self.assertEqual(run["method_id"], "LC | MS.exp")
        self.assertEqual(run["conditions"], {"Temperature (K)": 273.15})
        self.assertEqual(missing["role"], "unknown")
        self.assertEqual(missing["data_file"], "offline.raw")
        self.assertNotIn("conditions", unmatched)
        self.assertEqual(unmatched["role"], "unknown")
        self.assertEqual(unmatched["mapping_status"], "not_in_sample_table")

    def test_keep_equivalent_factor_when_scale_not_fixed_or_conversion_not_unique(self):
        def row(mass, eq):
            return {"role": "reaction", "conditions": {"Q (mg)": mass, "Q (eq)": eq}}
        rows = [row(12, 1), row(24, 2)]
        note = ["均使用底物 X 0.03 mmol"]
        self.assertEqual(derived_equivalents(rows, []), set())
        self.assertEqual(derived_equivalents(rows, note), {"Q (eq)"})
        self.assertEqual(derived_equivalents([*rows, row(24, 3)], note), set())

    def test_discovered_manifest_and_historical_folders_stay_within_input(self):
        historical = self.root / "历史结果" / "原始数据"
        (historical / "old.raw").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "No input"):
            load_batch(self.root)
        self.write_json("sample_manifest.json", {"samples": [{"data_file": "../elsewhere.raw"}]})
        with self.assertRaisesRegex(ValueError, "outside"):
            load_batch(self.root)

    def test_directory_trace_and_numeric_dac_match_one_raw_each(self):
        (self.root / "Run.raw").mkdir()
        doc = {"functions": [{"function": 1, "type": "Scan"}],
               "curves": [{"function": 1, "channel": "TIC", "times": [0], "signal": [1]},
                          {"function": 1, "channel": 101, "times": [0], "signal": [4]}]}
        self.write_json("Run.raw.json", doc)
        (self.root / "Other.csv").write_text(
            "channel_id,detector,rt_min,intensity,wavelength_nm,method_id\nuv,UV,0,9,254,L1\n", encoding="utf-8")
        (self.root / "results.csv").write_text("sample_id,score\nr1,9", encoding="utf-8")
        self.write_json("result_manifest.json", {"Run": "hash"})
        rows = {r["sample_id"]: r for r in load_batch(self.root)[0]["samples"]}
        self.assertEqual(set(rows), {"Run", "Other"})
        self.assertEqual(rows["Run"]["data_file"], "Run.raw")
        self.assertEqual(rows["Run"]["path"], "Run.raw.json")
        self.assertEqual(rows["Run"]["functions"], [{"function": 1, "detector": "MS",
                                                    "masses": [101.0], "polarity": "unknown"}])
        self.assertEqual(rows["Other"]["method_id"], "L1")
        (self.root / "Run.csv").write_text((self.root / "Other.csv").read_text(), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Multiple numeric exports"):
            load_batch(self.root)

    def test_reject_mapping_conflict_and_report_only_directory(self):
        self.write_json("results.json", {"samples": [{"injection_id": "X"}]})
        with self.assertRaisesRegex(ValueError, "No input"):
            load_batch(self.root)
        self.mapping([["S", "same.raw"], ["T", "same.raw"]])
        with self.assertRaisesRegex(ValueError, "Duplicate mapped acquisition"):
            load_batch(self.root)
        self.mapping([["S", "../neighbor.raw"]])
        with self.assertRaisesRegex(ValueError, "outside"):
            load_batch(self.root)


if __name__ == "__main__":
    unittest.main()
