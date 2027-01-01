"""Invented passages and decisions only. Never load saved runs or human responses."""
import csv
import io
import tempfile
import unittest
from pathlib import Path

from build_review_packet import (ROOT, RUN, SHEETS, FIELDS, Packet, build, catalog, digest, encode,
                                 header, original_ids, read, safe, selected, unique)
from score_review import (RESOLVED, compare, freeze, outcomes, paired_inputs, rating,
                          release_b, resolve, score, verify)


def csv_bytes(columns, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def fixture(folder, seed="synthetic", blocked=False):
    packet = Packet(seed)
    if blocked:
        packet.blockers.append("synthetic archive missing")
    for pid, scope in (("P", "FULL_TEXT"), ("Q", "ABSTRACT_ONLY"), ("R", "FULL_TEXT")):
        packet.source(dict(paper_id=pid, title=f"Invented paper {pid}"), scope,
                      f"Invented text {pid}".encode(), "txt", {})
    for field in ("method", "datasets", "objective"):
        slot = packet.slot("replay", "P", field, "PARTIAL")
        packet.candidate(slot, field, field + " example", before="ABSTAINED", after="RETURNED")
    for field in ("metrics", "objective"):
        slot = packet.slot("six", "Q", field, "PARTIAL")
        packet.candidate(slot, field, 'Same, "invented"\npassage.', final="RETURNED", matched_span="shared", original_id=None)
    packet.slot("six", "P", "datasets", "EXTRACTION_FAILED")
    packet.slot("six", "P", "method", "PARTIAL")
    packet.export(folder, "## Reviewer instructions\nPractice\n## Coordinator only\nPrivate")
    return read(folder / "key.json")


def synthetic_response(folder, sheet, reviewer):
    with (folder / SHEETS[sheet]).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        if sheet == "B":
            row.update(field_relevance="yes", field_reason="example", field_locator="1",
                       claim_support="yes", support_reason="example", support_locator="1")
        else:
            row.update(answerable="yes", answer="example", locator="1")
    if reviewer == 1 and sheet == "B":
        rows[0]["field_relevance"] = "partly"
    path = folder / f"synthetic_{sheet}_{reviewer}.csv"
    path.write_bytes(csv_bytes(header(sheet), rows))
    return path


class SyntheticRound(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "outputs")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.folder = self.base / "fixture"
        self.key = fixture(self.folder)
        self.people = ["synthetic1", "synthetic2"]

    def responses(self, *sheets):
        return [synthetic_response(self.folder, s, i) for i in range(2) for s in sheets]

    def test_standalone_replay_release(self):
        self.folder = self.base / "invented-replay"
        packet = Packet("synthetic")
        packet.source(dict(paper_id="P", title="Made-up study"), "FULL_TEXT", b"Practice", "txt", {})
        for i, field in enumerate(FIELDS[:9]):
            slot = packet.slot("replay", "P", field, "PARTIAL")
            packet.candidate(slot, field, field + " example",
                             before="RETURNED" if i == 0 else "ABSTAINED",
                             after="RETURNED" if i < 4 else "ABSTAINED")
        report = packet.export(self.folder, "## Reviewer instructions\nPractice\n## Coordinator only\nPrivate")
        self.assertEqual(report["counts"], {"replay": dict(papers=1, slots=9, candidates=9,
                                                           before=1, after=4, recovered=3)})
        self.assertFalse((self.folder / SHEETS["six"]).exists())
        handout = self.folder / "release" / SHEETS["B"]
        responses = self.responses("replay")
        with self.assertRaises(ValueError):
            release_b(self.folder)
        with self.assertRaises(ValueError):
            freeze(self.folder, "A", self.people, responses[:1], True)
        with self.assertRaises(ValueError):
            freeze(self.folder, "A", self.people, [responses[0], self.folder / SHEETS["replay"]], True)
        self.assertFalse(handout.exists())
        freeze(self.folder, "A", self.people, responses, True)
        release_b(self.folder)
        self.assertEqual(handout.read_bytes(), (self.folder / SHEETS["B"]).read_bytes())
        with self.assertRaises(FileExistsError):
            release_b(self.folder)
        freeze(self.folder, "B", self.people, self.responses("B"), True)
        score(self.folder)
        self.assertEqual(read(self.folder / "agreement.json")["raw"]["replay"]["answerable"]["paired"], 9)

    def test_deterministic_export_and_blinding(self):
        other = self.base / "repeat"
        self.assertEqual(fixture(other), self.key)
        self.assertNotEqual(fixture(self.base / "new", "alternate")["round_id"], self.key["round_id"])
        with self.assertRaises(FileExistsError):
            fixture(self.folder)
        self.assertNotIn("Private", (other / "rubric.md").read_text())
        for stage, expected in (("six", 4), ("replay", 3), ("B", 5)):
            with (other / SHEETS[stage]).open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), expected)
            self.assertEqual(list(rows[0]), header(stage))
            self.assertTrue(all((other / row["source"]).is_file() for row in rows))
            self.assertEqual("candidate" in rows[0], stage == "B")
            if stage == "B":
                self.assertNotEqual([r["item_id"] for r in rows], list(self.key["candidates"]))
                self.assertEqual(sum(r["candidate"] == 'Same, "invented"\npassage.' for r in rows), 2)
                self.assertTrue(all(not row["field_relevance"] and not row["claim_support"] for row in rows))

    def test_input_identity_and_unique_span(self):
        spans = catalog({"c": {"text": "two two", "char_start": 2}}, ["span:c@0:3"])
        v = {"value": "two", "final": "ABSTAINED"}
        self.assertEqual(selected(v, spans), "span:c@0:3")
        for invalid in ({}, {"two": spans["two"] * 2}):
            with self.assertRaises(ValueError):
                selected(v, invalid)
        with self.assertRaises(ValueError):
            catalog({}, ["span:missing@0:3"])
        with self.assertRaises(ValueError):
            unique([("x", 1), ("x", 2)])
        with self.assertRaises(ValueError):
            selected(dict(v, proposed_value="TWO"), spans)

    def test_original_field_ids(self):
        path = self.base / "synthetic.json"
        packet = Packet("synthetic")
        result = dict(status="PARTIAL", fields={f: [] for f in FIELDS})
        result["fields"]["method"] = [{"value": "two"}]
        self.assertEqual(original_ids(packet, path, "Q", result), {})
        choices = {f: [] for f in FIELDS}
        choices["method"] = [{"evidence_id": "span:c@0:3"}]
        record = dict(run_id=RUN, paper_id="Q", result_sha256=digest(encode(result)),
                      response=encode(choices).decode())
        path.write_bytes(encode(record))
        original = original_ids(packet, path, "Q", result)
        self.assertEqual(original["method:0"], "span:c@0:3")
        spans = catalog({"c": {"text": "two two", "char_start": 2}}, ["span:c@0:3", "span:c@4:7"])
        v = {"value": "two", "final": "ABSTAINED"}
        self.assertEqual(selected(v, spans, original["method:0"]), "span:c@0:3")
        with self.assertRaises(ValueError):
            selected(v, spans, "span:c@1:4")
        with self.assertRaises(ValueError):
            original_ids(packet, path, "Z", result)

    def test_leakage(self):
        for cell in ("ABSTAINED", "before_reason", "candidate_id", "outputs/private", "=2+2", "  @formula"):
            with self.assertRaises(ValueError):
                safe(cell)

    def test_missing_files_and_hold(self):
        out = self.base / "absent"
        with self.assertRaises(FileNotFoundError):
            build(self.base, out, "synthetic", self.base)
        self.assertEqual(read(out / "report.json")["status"], "HOLD")
        draft = self.base / "held"
        fixture(draft, blocked=True)
        with self.assertRaises(ValueError):
            verify(draft)
        (self.folder / next(iter(self.key["files"]))).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify(self.folder)

    def test_incomplete_and_unknown(self):
        main = (self.folder / SHEETS["six"]).read_bytes()
        rows = list(csv.DictReader(io.StringIO(main.decode("utf-8-sig"))))
        for bad in (rows[1:], rows + [rows[0]], [dict(rows[0], round_id="wrong"), *rows[1:]],
                    [dict(rows[0], answerable="partly"), *rows[1:]]):
            with self.assertRaises(ValueError):
                paired_inputs(main, csv_bytes(header("six"), bad), "six")
        blank = paired_inputs(main, main, "six")
        report, agreed = compare(self.key, {"six": [blank, blank]})
        self.assertEqual(len(report["pending"]), 4)
        self.assertIsNone(report["raw"]["six"]["answerable"]["agreement"])
        with self.assertRaises(ValueError):
            resolve(self.key["round_id"], report, agreed, csv_bytes(RESOLVED, []))
        self.assertEqual(rating(dict(rows[0], answerable="yes"), "answerable")[1], "incomplete")
        self.assertEqual(rating(dict(rows[0], source_issue="inaccessible"), "answerable")[1], "source_issue")
        self.assertEqual(rating(dict(rows[0], answerable="no", missing_information="gap"), "answerable")[0], "no")

    def test_freeze_and_adjudication(self):
        paths = self.responses("six", "replay")
        candidates = self.responses("B")
        with self.assertRaises(OSError):
            freeze(self.folder, "B", self.people, candidates, True)
        for people, confirmed in ((self.people, False), (["x", "X"], True)):
            with self.assertRaises(ValueError):
                freeze(self.folder, "A", people, paths, confirmed)
        freeze(self.folder, "A", self.people, paths, True)
        with self.assertRaises(FileExistsError):
            freeze(self.folder, "A", self.people, paths, True)
        with self.assertRaises(ValueError):
            freeze(self.folder, "B", self.people[::-1], candidates, True)
        freeze(self.folder, "B", self.people, candidates, True)
        score(self.folder)
        raw = read(self.folder / "agreement.json")
        self.assertEqual(raw["raw"]["overall"]["field_relevance"]["agreement"], 4 / 5)
        self.assertEqual(raw["raw"]["overall"]["claim_support"]["agreement"], 1)
        self.assertEqual(raw["gate"], "pending")
        self.assertEqual(len(raw["disagreements"]), 1)
        template = self.folder / "resolve.csv"
        with self.assertRaises(ValueError):
            score(self.folder, template)
        with template.open(encoding="utf-8-sig", newline="") as stream:
            row, = csv.DictReader(stream)
        resolved = self.folder / "synthetic_resolution.csv"
        row.update(resolved="yes", reason="invented", locator="1")
        resolved.write_bytes(csv_bytes(RESOLVED, [row]))
        score(self.folder, resolved)
        result = read(self.folder / "outcomes.json")
        self.assertEqual(result["gate"], "advance")
        self.assertEqual(result["six"]["ABSTRACT_ONLY"]["returned_values"], 2)
        for stat in result["six"]["FULL_TEXT"]["by_extraction"].values():
            self.assertEqual(stat["answerable_without_return"], 1)
        self.assertEqual(paths[0].read_bytes(), (self.folder / "A" / ("0_" + SHEETS["six"])).read_bytes())
        case = result["replay"][0]["item_id"]
        labels = {(k, dim): "yes" for k in self.key["candidates"] for dim in ("field_relevance", "claim_support")}
        labels.update({(k, "answerable"): "yes" for k in self.key["slots"]})
        labels[case, "claim_support"] = "no"
        self.assertEqual(outcomes(self.key, labels)["gate"], "fix")
        (self.folder / "A" / ("0_" + SHEETS["six"])).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            score(self.folder)


if __name__ == "__main__":
    unittest.main()
