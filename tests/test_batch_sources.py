import json
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_sources import derived_equivalents, load_batch
from plate_sources import well_conditions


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

    def test_single_acquisition_never_scans_siblings(self):
        (self.root / "other.raw").mkdir()
        raw = self.root / "Alone.raw"
        raw.mkdir()
        (raw / "_HEADER.TXT").write_text("$$ MS Method: LC1", encoding="ascii")
        trace = self.root / "Alone.csv"
        trace.write_text("channel_id,detector,rt_min,intensity,method_id\nu,UV,0,0,LC1\n", encoding="utf-8")
        dac = self.write_json("Alone.raw.json", {"functions": [], "curves": [], "method_id": "LC1"})
        for file, expected in [(raw, "raw"), (trace, "trace_csv"), (dac, "dac")]:
            with self.subTest(name=file.name):
                batch, root = load_batch(file)
                sample, = batch["samples"]
                self.assertEqual(root / sample["data_file"], file)
                self.assertEqual((sample["injection_id"], sample["format"], sample["method_id"]),
                                 ("Alone", expected, "LC1"))

    def test_ambiguous_columns_and_repeated_json_keys_are_rejected(self):
        path = self.root / "batch.json"
        path.write_text('{"samples":[{"conditions":{"pH":5,"pH":8}}]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate JSON field 'pH'"):
            load_batch(path)
        trace = self.root / "x.csv"
        trace.write_text("channel_id,detector,rt_min,intensity,intensity\nx,UV,0,999,10\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate trace CSV columns"):
            load_batch(trace)

    def test_manifest_aliases_check_the_same_acquisition_as_the_normalized_batch(self):
        raw = self.root / "injection.raw"
        raw.mkdir()
        (raw / "_HEADER.TXT").write_text("$$ MS Method: LC1", encoding="ascii")
        path = self.write_json("记录.json", {"samples": [{"数据文件": " injection.raw ", "进样编号": "I01"}]})
        self.assertEqual(load_batch(self.root)[0]["samples"][0]["method_id"], "LC1")
        self.write_json(path.name, {"samples": [{"数据文件": "injection.raw", "方法编号": "LC2"}]})
        with self.assertRaisesRegex(ValueError, "Conflicting method IDs"):
            load_batch(path)
        self.write_json(path.name, {"samples": [{"数据文件": "../elsewhere.raw"}]})
        with self.assertRaisesRegex(ValueError, "outside the supplied directory"):
            load_batch(self.root)

    def test_multiple_durations_or_additives_in_one_plate_cell_need_review(self):
        for lines, issue in [(["THF", "2 h", "3 h"], "durations"),
                             (["THF", "+ A 2 mg", "+ B 3 uL"], "additives")]:
            with self.assertRaisesRegex(ValueError, issue + " in plate!A1"):
                well_conditions(lines, 25, True, "plate!A1")

    def test_explicit_manifest_unchanged_and_ambiguous_directory(self):
        manifest = {"samples": [], "task": "feature_tracking", "project_specific": [17]}
        path = self.write_json("batch.json", manifest)
        self.assertEqual(load_batch(path), (manifest, self.root.resolve()))
        self.assertEqual(load_batch(self.root)[0], manifest)
        self.write_json("my_second_batch.json", {"layout": "individual", "samples": []})
        with self.assertRaisesRegex(ValueError, "Multiple batch manifests"):
            load_batch(self.root)

    def test_renamed_manifest_beside_raw_or_under_inputs_keeps_its_path_base(self):
        (self.root / "raw" / "a.raw").mkdir(parents=True)
        inputs = self.root / "inputs"
        inputs.mkdir()
        first = self.write_json("本批.json", {"samples": [{"data_file": "raw/a.raw", "sample_id": "001"}]})
        self.assertEqual(load_batch(self.root), load_batch(first))
        second = self.write_json("inputs/登记.json", {"samples": [{"data_file": "../raw/a.raw", "sample_id": "001"}]})
        with self.assertRaisesRegex(ValueError, "Multiple batch manifests"):
            load_batch(self.root)
        first.unlink()
        self.assertEqual(load_batch(self.root), load_batch(second))

    def test_target_ions_and_all_condition_columns_from_nested_well_map(self):
        raw = self.root / "plate" / "sample.raw"
        raw.mkdir(parents=True)
        (raw / "_HEADER.TXT").write_text("$$ MS Method: LC1\n")
        book = Workbook()
        sheet = book.active
        sheet.append(["RAW 文件名", "RAW 相对路径", "底物编号", "底物 SMILES", "添加剂", "候选分子式",
                      "理论 [M+H]⁺ m/z", "理论 [M−H]⁻ m/z", "内标", "pH"])
        sheet.append(["sample.raw", "plate/sample.raw", 1, "CC", "B", "C2H6", 31.05, 29.04, "IS", 7])
        sheet.append(["来源", "备注"])
        book.save(self.root / "Well_Map.xlsx")
        book.close()
        batch, _ = load_batch(self.root)
        sample, = batch["samples"]
        self.assertEqual(sample["conditions"], {"添加剂": "B", "pH": 7})
        self.assertEqual(sample["method_id"], "LC1")
        self.assertEqual([t["nominal_mz"] for t in batch["targets"]], [31, 29])
        trace = self.root / "unlisted.csv"
        trace.write_text("channel_id,detector,rt_min,intensity\nu,UV,0,1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing from target well map: unlisted.csv"):
            load_batch(self.root)
        trace.unlink()
        (raw.parent / "unlisted.raw").mkdir()
        with self.assertRaisesRegex(ValueError, "missing from target well map"):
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

    def test_reordered_csv_in_package_root_matches_renamed_xlsx_in_inputs(self):
        raw = self.root / "raw"
        (raw / "b.raw").mkdir(parents=True)
        (raw / "a.raw").mkdir()
        (self.root / "inputs").mkdir()
        self.mapping([["002", "b.raw", "反应", "P", "B1", 298],
                      ["001", "a.raw", "标准品"]])
        book = (self.root / "Conditions.xlsx").rename(self.root / "inputs" / "记录.xlsx")
        mapped, root = load_batch(self.root)
        self.assertEqual((root / mapped["source_workbook"]).resolve(), book)
        book.unlink()
        csv_path = self.root / "登记.csv"
        csv_path.write_text(
            "well,sample id,sample type,data file,plate_id,Temperature (K)\n"
            ",001,standard,raw/a.raw,,\nB1,002,reaction,raw/b.raw,P,298\n", encoding="utf-8-sig")
        mapped_csv, root = load_batch(self.root)
        self.assertEqual((root / mapped_csv["source_workbook"]).resolve(), csv_path)
        def by_id(samples):
            return {s["sample_id"]: (s["injection_id"], s["data_file"], s["role"],
                                     s.get("plate_id"), s.get("well"),
                                     str(s.get("conditions", {}).get("Temperature (K)", ""))) for s in samples}
        self.assertEqual(by_id(mapped["samples"]), by_id(mapped_csv["samples"]))
        self.assertEqual(mapped_csv["samples"][0]["sample_id"], "001")
        self.assertEqual(mapped_csv["samples"][0]["source_row"], 2)

    def test_nested_relative_paths_keep_acquisitions_separate_and_keep_unlisted_rows(self):
        for folder, method in (("one", "M1"), ("two", "M2")):
            raw = self.root / folder / "run.raw"
            raw.mkdir(parents=True)
            (raw / "_HEADER.TXT").write_text("$$ MS Method: " + method, encoding="ascii")
        (self.root / "two" / "extra.raw").mkdir()
        (self.root / "input.csv").write_text(
            "样品编号,进样编号,数据文件\nA,inj1,one/run.raw\nB,inj2,two/run.raw\n", encoding="utf-8")
        batch, _ = load_batch(self.root)
        a, b, extra = batch["samples"]
        self.assertEqual((a["data_file"], a["method_id"]), ("one/run.raw", "M1"))
        self.assertEqual((b["data_file"], b["method_id"]), ("two/run.raw", "M2"))
        self.assertEqual((extra["data_file"], extra["role"], extra["sample_id_source"]),
                         ("two/extra.raw", "unknown", "filename"))

    def test_discovery_covers_nested_bare_files_and_unique_filename_mappings(self):
        for name in ("a.raw", "rack/day1/b.raw", "历史结果/x.raw"):
            (self.root / name).mkdir(parents=True)
        batch, _ = load_batch(self.root)
        self.assertEqual({s["sample_id"] for s in batch["samples"]}, {"a", "b"})
        self.assertEqual(batch["layout_source"], "directory_default")
        self.mapping([["B", "b.raw"]])
        batch, _ = load_batch(self.root)
        self.assertEqual(batch["samples"][0]["data_file"], "rack/day1/b.raw")
        (self.root / "other" / "b.raw").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Ambiguous mapped filename"):
            load_batch(self.root)

    def test_inferred_raw_directory_with_more_acquisitions_requires_an_explicit_scope(self):
        (self.root / "raw" / "x.raw").mkdir(parents=True)
        (self.root / "rack" / "y.raw").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "outside inferred raw directory.*rack/y.raw"):
            load_batch(self.root)

    def test_nested_previous_outputs_are_skipped_and_can_be_replayed_explicitly(self):
        (self.root / "a.raw").mkdir()
        old_batch = {"samples": [{"data_file": "../a.raw", "injection_id": "registered"}]}
        for name in ("one", "核对目录"):
            (self.root / name).mkdir()
            self.write_json(f"{name}/batch.json", old_batch)
        self.write_json("one/input_review.json", {"schema": "uplc-input-review-v1"})
        self.write_json("核对目录/run_receipt.json", {})
        self.write_json("核对目录/scientific.json", {"schema": "uplc-first-analysis-v1"})
        sample, = load_batch(self.root)[0]["samples"]
        self.assertEqual(sample["injection_id"], "a")
        sample, = load_batch(self.root / "one" / "batch.json")[0]["samples"]
        self.assertEqual(sample["injection_id"], "registered")

    def test_manifest_fills_declared_file_methods_and_rejects_disagreements(self):
        raw = self.root / "a.raw"
        raw.mkdir()
        (raw / "_HEADER.TXT").write_text("$$ MS Method: M1", encoding="ascii")
        (self.root / "replay.csv").write_text(
            "channel_id,detector,rt_min,intensity,method_id\nx,UV,0,1,M1\n", encoding="utf-8")
        self.write_json("export.json", {"functions": [], "curves": [], "method_id": "M2"})
        path = self.write_json("batch.json", {"samples": [
            {"data_file": "a.raw", "path": "replay.csv"}, {"data_file": "export.json"}]})
        batch, _ = load_batch(path)
        self.assertEqual([r["method_id"] for r in batch["samples"]], ["M1", "M2"])
        self.assertEqual([r["format"] for r in batch["samples"]], ["trace_csv", "dac"])
        self.write_json("batch.json", {"samples": [{"data_file": "a.raw", "path": "export.json"}]})
        with self.assertRaisesRegex(ValueError, "Conflicting method IDs.*M1.*M2"):
            load_batch(path)
        self.write_json("batch.json", {"samples": [{"data_file": "replay.csv", "method_id": "Manual"}]})
        with self.assertRaisesRegex(ValueError, "Conflicting method IDs.*Manual.*M1"):
            load_batch(path)

    def test_declared_format_on_csv_table_is_metadata_and_must_match_effective_source(self):
        (self.root / "trace.csv").write_text(
            "channel_id,detector,rt_min,intensity\nx,UV,0,1\n", encoding="utf-8")
        table = self.root / "mapping.csv"
        table.write_text("sample_id,data_file,format\nx,trace.csv,trace_csv\n", encoding="utf-8")
        sample, = load_batch(self.root)[0]["samples"]
        self.assertEqual(sample["format"], "trace_csv")
        self.assertNotIn("conditions", sample)
        table.write_text("sample_id,data_file,format\nx,trace.csv,raw\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Conflicting input formats"):
            load_batch(self.root)

    def test_mapping_conflicts_fail_in_both_formats(self):
        raw = self.root / "a.raw"
        raw.mkdir()
        mapping = self.root / "序列.csv"
        mapping.write_text("sample_id,data_file,role,sample_type\nA,a.raw,blank,standard\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Conflicting role.*序列.csv:2"):
            load_batch(self.root)
        mapping.write_text("样品编号,sample_id,data_file\nA,B,a.raw\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate mapping columns"):
            load_batch(self.root)
        mapping.write_text("sample_id,data_file\nA,a.raw\n", encoding="utf-8")
        self.mapping([["B", "a.raw"]])
        with self.assertRaisesRegex(ValueError, "Multiple sample mapping tables"):
            load_batch(self.root)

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
