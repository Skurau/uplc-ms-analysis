import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from first_analysis import analyze, prepare_inputs


class PreparedInputsTests(unittest.TestCase):
    def test_requests_are_settled_before_any_acquisition_is_read(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "I01.csv"
            trace.write_text("channel_id,detector,rt_min,intensity,wavelength_nm\nUV,UV,0,1,254\n")
            explicit = "本批所有进样的采集方法为 LC1。进样 I01 的角色为反应。"
            for query, expected in [
                ("分析一下", "task"),
                ("追踪未知峰", "role"),
                ("计算收率。" + explicit, "calibrated_yield"),
                ("追踪未知峰，比较不同条件。" + explicit, "conditions"),
                ("追踪未知峰，推荐样品做核磁。" + explicit, "selection_count"),
            ]:
                with self.subTest(query=query), patch("first_analysis.prepare_sample", side_effect=AssertionError("premature read")):
                    prepared = prepare_inputs(root, query)
                    review = prepared[2]
                    self.assertEqual(review["status"], "needs_information")
                    if expected == "task":
                        self.assertFalse(review["tasks"])
                    else:
                        items = [*review["requested_outputs"], *(i for r in review["preflight"].values() for i in r["missing"])]
                        self.assertIn(expected, [i["item"] for i in items])
                    self.assertTrue(review["clarification"])
                    self.assertFalse(analyze(root, query, root, prepared_inputs=prepared)[0]["observations"])
            self.assertEqual(prepare_inputs(root, "追踪未知峰。" + explicit)[2]["status"], "ready")

    def test_instrument_read_failure_holds_downstream_analysis(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = json.loads((SCRIPTS.parent / "references" / "tracking-manifest.example.json").read_text(encoding="utf-8"))
            (root / "data").mkdir()
            for sample in manifest["samples"]:
                (root / sample["data_file"]).touch()
            path = root / "batch.json"
            path.write_text(json.dumps(manifest))
            def read(_index, entry, *_args):
                if entry["injection_id"] == "I02":
                    raise OSError("inaccessible acquisition")
                return {"source_sha256": "a"}, [], None
            with patch("first_analysis.prepare_sample", side_effect=read), patch("first_analysis.extract") as extract:
                result, receipt = analyze(path, "追踪未知峰", root)
                extract.assert_not_called()
            self.assertEqual(result["status"], "needs_information")
            self.assertEqual(receipt["errors"][0]["injection_id"], "I02")
            self.assertFalse(result["observations"])

    def test_plate_and_reaction_facts_in_notes_match_the_completed_template(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp)
            (source / "I01.csv").write_text("channel_id,detector,rt_min,intensity\nuv,UV,0,1\n")
            sample = {"sample_id": "S1", "reaction_id": "R", "role": "reaction",
                      "plate_id": "P1", "well": "A1", "conditions": {"temperature_C": 25}}
            reaction = {"internal_standard": {"status": "none"}, "substrates": [{"formula": "C2H6O"}],
                        "product": {"formula": "C2H4O"}}
            evidence = [{"source": "sample list, row 1", "quote": "I01 = S1, R, reaction, P1/A1, 25 °C",
                         "injection_id": "I01", "values": sample},
                        {"source": "reaction list, row 2", "quote": "R: C2H6O to C2H4O, no internal standard",
                         "reaction_id": "R", "values": reaction}]
            _, _, from_notes = prepare_inputs(source, "已知产物", evidence=evidence)
            self.assertEqual(from_notes["status"], "needs_information", from_notes)
            self.assertIn("method_id", [m["item"] for m in from_notes["preflight"]["known_target"]["missing"]])
            template = json.loads((SCRIPTS.parent / "references" / "batch-template.json").read_text(encoding="utf-8"))
            template.update(layout="plate", task="known_target", reactions={"R": reaction})
            template["samples"][0].update(sample, injection_id="I01", data_file="I01.csv")
            path = source / "batch.json"
            path.write_text(json.dumps(template), encoding="utf-8")
            _, _, from_table = prepare_inputs(path, "已知产物")
            self.assertEqual(from_notes["fields"], from_table["fields"])
            self.assertEqual(from_notes["method_input_sha256"], from_table["method_input_sha256"])

    def test_text_spreadsheet_and_manifest_match_before_and_after_reading(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            loose, plate, manual = [root / name for name in ("loose", "spreadsheet", "manual")]
            for path in (loose, plate / "raw", manual):
                path.mkdir(parents=True)
            book = Workbook()
            sheet = book.active
            sheet.append(["样品编号", "数据文件", "方法编号", "添加剂", "Temperature (K)", "角色"])
            samples = []
            prompt = "追踪未知峰。本批所有进样的采集方法为 LC1。"
            for name, additive in [("I02", "DBU"), ("I01", "DIPEA")]:
                filename = name + ".csv"
                with (loose / filename).open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["channel_id", "detector", "rt_min", "intensity", "wavelength_nm"])
                    for i in range(101):
                        height = 8 if name == "I01" else 12
                        writer.writerow(["PDA:270", "UV", i / 100, max(0, height - abs(i - 30)), 270])
                for folder in (plate / "raw", manual):
                    shutil.copyfile(loose / filename, folder / filename)
                sheet.append([name, filename, "LC1", additive, 298.15, "reaction"])
                prompt += f"进样 {name} 的角色为反应。进样 {name} 的添加剂为 {additive}。进样 {name} 的温度为 25 °C。"
                samples.append({"sample_id": name, "injection_id": name, "data_file": filename,
                                "method_id": "LC1", "conditions": {"temperature_C": 25, "additive": additive}})
            book.save(plate / "records.xlsx")
            book.close()
            batch_file = manual / "batch.json"
            batch_file.write_text(json.dumps({"layout": "individual", "format": "trace_csv",
                                              "task": "feature_tracking", "samples": samples}), encoding="utf-8")
            fields, hashes, results = [], [], []
            for source, text in [(loose, prompt), (plate, "追踪未知峰。"), (batch_file, "追踪未知峰。")]:
                prepared = prepare_inputs(source, text)
                review = prepared[2]
                self.assertEqual(review["status"], "ready", review)
                fields.append(review["fields"])
                hashes.append(review["method_input_sha256"])
                result, _ = analyze(source, text, root, prepared_inputs=prepared)
                self.assertTrue(result["observations"], (source, result.get("failures"), result["limitations"]))
                results.append(result)
            self.assertEqual(fields[0], fields[1])
            self.assertEqual(fields[0], fields[2])
            self.assertEqual(len(set(hashes)), 1)
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0], results[2])

    def test_prepare_only_emits_runnable_paths_and_no_science_or_peaks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input"
            source.mkdir()
            trace = source / "I01.csv"
            trace.write_text("channel_id,detector,rt_min,intensity,wavelength_nm\nUV,UV,0,1,254\n")
            cmd = [sys.executable, "-B", str(SCRIPTS / "first_analysis.py"), str(source),
                   "--prompt", "追踪未知峰。本批所有进样的采集方法为 LC1。进样 I01 的角色为反应。", "--prepare-only"]
            out = root / "prepared"
            subprocess.run(cmd + ["--out", str(out)], check=True, capture_output=True)
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["batch.json", "input_review.json"])
            read = lambda path: json.loads(path.read_text(encoding="utf-8"))
            manifest = read(out / "batch.json")
            self.assertEqual((out / manifest["samples"][0]["data_file"]).resolve(), trace)
            _, _, replay = prepare_inputs(out / "batch.json", "追踪未知峰。")
            self.assertEqual(read(out / "input_review.json")["method_input_sha256"], replay["method_input_sha256"])
            different = root / "conflict"
            trace.write_text("channel_id,detector,rt_min,intensity,method_id\nUV,UV,0,1,LC2\n")
            cli = subprocess.run(cmd + ["--out", str(different)], capture_output=True)
            self.assertEqual(cli.returncode, 2)
            self.assertFalse((different / "batch.json").exists())
            review = read(different / "input_review.json")
            self.assertTrue(review["conflicts"])
            self.assertIsNone(review["method_input_sha256"])
            with patch("first_analysis.prepare_sample", side_effect=AssertionError("read before resolution")):
                result, _ = analyze(source, cmd[5], root)
            self.assertEqual(result["status"], "needs_information")
            self.assertFalse(result["observations"])
