"""Build a private, offline review round from the two fixed development runs."""
import argparse
import csv
import hashlib
import json
import re
import secrets
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = "level2-current-20261209-01"
ATTEMPT = Path("outputs/recovery/gpu-current-03-bounded")
FIELDS = "problem_statement objective research_gap method datasets metrics results limitations future_scope key_findings".split()
SHEETS = {"six": "sheet_a_source_only.csv", "replay": "sheet_a_additional.csv", "B": "sheet_b_candidates.csv"}
PROMPT = ["round_id", "item_id", "paper", "requested_field", "source", "scope"]
A = ["answerable", "answer", "locator", "missing_information", "source_issue"]
B = ["field_relevance", "field_reason", "field_locator", "claim_support",
     "support_reason", "support_locator", "source_issue"]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for name, value in pairs:
        check(name not in result, f"Duplicate ID or key: {name}")
        result[name] = value
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def write_json(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, sort_keys=True)


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def source_sheets(key):
    cohorts = {slot["cohort"] for slot in key["slots"].values()}
    return [name for name in ("six", "replay") if name in cohorts]


def header(sheet):
    return PROMPT + (["candidate"] + B if sheet == "B" else A)


def safe(value):
    check(isinstance(value, str) and value.strip() and value.lstrip()[0] not in "=+-@"
          and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|(?:^|[^\w])(?:returned|abstain\w*|"
                            r"withheld|rejected|verified|candidate_id|char_start|char_end|"
                            r"before_reason|after_reason|chunk_id|gpu-current|level2-current|"
                            r"stage_failed|quote_relocation_v1|coordinator|outputs[/\\])\b", value, re.I),
          "Unsafe reviewer cell or possible decision leakage")


def catalog(chunks, ids):
    spans = defaultdict(list)
    for eid in unique((i, None) for i in ids):
        match = re.fullmatch(r"span:(.+)@(\d+):(\d+)", eid)
        check(match and match[1] in chunks, "Unknown delivered span")
        chunk = chunks[match[1]]
        start, end = int(match[2]), int(match[3])
        check(0 <= start < end <= len(chunk["text"]), "Invalid delivered span")
        spans[chunk["text"][start:end]].append((eid, chunk, chunk["char_start"] + start,
                                                chunk["char_start"] + end))
    return spans


def selected(value, spans, original_id=None):
    text = value["value"]
    check(text and value.get("proposed_value") in (None, text)
          and value.get("evidence_span") in (None, text)
          and value.get("proposed_evidence_span") in (None, text), "Selection text conflict")
    matches = spans.get(text, [])
    if original_id is not None:
        matches = [m for m in matches if m[0] == original_id]
    check(len(matches) == 1, "Missing or ambiguous selected span")
    eid, chunk, start, end = matches[0]
    if value["final"] == "RETURNED":
        ref, = value["source_refs"]
        check(all(ref[k] == chunk[k] for k in ("paper_id", "chunk_id", "block_id", "representation"))
              and (ref["char_start"], ref["char_end"]) == (start, end), "Selected reference mismatch")
    return eid


def index(path):
    check(path.is_file(), f"Missing index: {path}")
    for suffix in ("-wal", "-journal"):
        side = Path(str(path) + suffix)
        check(not side.exists() or not side.stat().st_size, f"Need a closed index: {side}")
    groups = defaultdict(list)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for (raw,) in db.execute("SELECT string_value FROM embedding_metadata WHERE key='chunk_json'"):
            chunk = json.loads(raw, object_pairs_hook=unique)
            groups[chunk["paper_id"]].append((chunk, raw))
    return groups


def verified_chunks(group, entry):
    ordered = sorted(group, key=lambda pair: pair[0]["chunk_index"])
    payload = "\n".join(raw for _, raw in ordered)
    check(len(ordered) == entry["chunk_count"] and digest(payload.encode()) == entry["chunk_payload_sha256"],
          "Archived chunk digest mismatch")
    return unique((c["chunk_id"], c) for c, _ in ordered)


def original_ids(packet, path, pid, result):
    if result["status"] == "EXTRACTION_FAILED":
        return {}
    if not path.is_file():
        packet.blockers.append(f"Missing original per-field selections: {path}")
        return {}
    record = packet.load(path)
    check(record["run_id"] == RUN and record["paper_id"] == pid
          and record["result_sha256"] == digest(encode(result)), "Wrong selection record")
    fields = json.loads(record["response"], object_pairs_hook=unique)
    check(set(fields) == set(FIELDS), "Incomplete original selection")
    selected_ids = {}
    for field, choices in fields.items():
        values = [v for v in result["fields"][field] if v["value"] is not None]
        check(len(choices) == len(values), "Selection count conflict")
        for i, choice in enumerate(choices):
            check(set(choice) == {"evidence_id"}, "Unexpected selection record")
            check(isinstance(choice["evidence_id"], str) and choice["evidence_id"], "Missing evidence ID")
            selected_ids[f"{field}:{i}"] = choice["evidence_id"]
    return selected_ids


def six(root, packet, pdf_dir):
    base = root / "outputs/six-paper" / RUN
    manifest = packet.load(base / "manifest.json")
    check(packet.inventory[str(base / "manifest.json")] ==
          "75f2ef35a526d036b8991db7576c68cb123eb39d490b110216b0ea61108655c4", "Wrong archived manifest")
    results = packet.load(base / "evidence_results.json")
    config = packet.load(root / "research/configs/six_paper_level2.json")
    db = root / "data/six-paper" / RUN / "chroma/chroma.sqlite3"
    groups = index(db)
    packet.inventory[str(db)] = digest(db.read_bytes())
    ids = [p["paper_id"] for p in config["papers"]]
    check(manifest["run_id"] == RUN and manifest["state"] == "verified"
          and manifest["profiles"]["extraction_mode"] == "selection_v1"
          and manifest["paper_ids"] == ids and len(set(ids)) == 6 and set(groups) == set(ids)
          and manifest["corpus"] == {k: config[k] for k in manifest["corpus"]}, "Wrong six-paper run")
    for pos, (paper, entry, result) in enumerate(zip(config["papers"], manifest["papers"], results,
                                                     strict=True), 1):
        pid = paper["paper_id"]
        path = f"checkpoints/{pos:02d}-{pid}.json"
        check(entry["checkpoint"] == path and entry["paper_id"] == result["paper_id"] == pid
              and entry["externalIds"] == paper["externalIds"] and entry["title"] == paper["title"]
              and entry["status"] == result["status"], "Checkpoint identity mismatch")
        checkpoint = packet.load(base / path)
        check(checkpoint == {"paper": {k: v for k, v in entry.items() if k != "checkpoint"},
                             "result": result}, "Original checkpoint differs from manifest/results")
        provenance = entry["provenance"]
        trace = result["trace"]
        scope = provenance["acquisition_status"]
        check(scope in ("FULL_TEXT", "ABSTRACT_ONLY") and scope == result["acquisition_status"]
              and trace["acquisition"]["status"] == scope and trace["extraction_mode"] == "selection_v1"
              and trace["acquisition"]["document_sha256"] == provenance["document_sha256"],
              "Source version or profile mismatch")
        chunks = verified_chunks(groups[pid], entry)
        if scope == "ABSTRACT_ONLY":
            abstract, = chunks.values()
            data = abstract["text"].encode()
            check(digest(data) == provenance["abstract_sha256"], "Abstract mismatch")
            suffix = "txt"
        else:
            pdf = pdf_dir / (provenance["document_sha256"] + ".pdf")
            if not pdf.is_file():
                pdf = next((p for p in pdf_dir.rglob("*.pdf")
                            if digest(p.read_bytes()) == provenance["document_sha256"]), pdf)
            if pdf.is_file():
                data = pdf.read_bytes()
                check(digest(data) == provenance["document_sha256"], "PDF version mismatch")
                packet.inventory[str(pdf)] = digest(data)
                suffix = "pdf"
            else:
                packet.blockers.append(f"Missing original PDF: {pdf}. Indexed passages only.")
                data = "\n\n".join(f"Passage {n}\n{c['text']}" for n, c in
                                    enumerate(chunks.values(), 1)).encode()
                suffix = "txt"
        packet.source(entry, scope, data, suffix, provenance)
        spans = catalog(chunks, trace["context"]["delivered_evidence_ids"])
        check(set(result["fields"]) == set(FIELDS), "Field denominator mismatch")
        originals = original_ids(packet, base / "selections" / (pid + ".json"), pid, result)
        for field in FIELDS:
            values = result["fields"][field]
            slot = packet.slot("six", pid, field, result["status"])
            check(len(values) == 1, "Unexpected archived slot cardinality")
            for i, v in enumerate(values):
                check(v["field"] == field and v["final"] in ("RETURNED", "ABSTAINED"),
                      "Unexpected selection decision")
                if v["value"] is None:
                    check(not v.get("proposed_value") and v["final"] == "ABSTAINED"
                          and v["abstain_reason"] in ("missing_evidence", "stage_failed"),
                          "Missing selected text")
                    slot["missing"] = v["abstain_reason"]
                    continue
                check(result["status"] != "EXTRACTION_FAILED", "Selection on failed paper")
                cid = f"{field}:{i}"
                matched = selected(v, spans, originals.get(cid))
                packet.candidate(slot, cid, v["value"], final=v["final"],
                                 reason=v["abstain_reason"], provenance="saved selection value",
                                 matched_span=matched, original_id=originals.get(cid), checkpoint=path,
                                 missing_reason=None if originals else "raw field ID not retained")


def quotation(root, packet):
    replay = packet.load(root / "research/evidence/sprint_quote_replay.json")

    def saved(name):
        return packet.load(root / ATTEMPT / (name + ".json"))

    paper = saved("paper")
    pid = paper["paper_id"]
    execution = saved("execution")
    structured = saved("structured_output")
    context = saved("context")
    response = saved("ollama_response")
    check(packet.inventory[str(root / ATTEMPT / "ollama_response.json")] ==
          "dd25762434805c2ed3f5e9b378f3d23f7c8e3fb6dd0b0670a2a36199a85d4ca5", "Original response changed")
    original = json.loads(response["message"]["content"], object_pairs_hook=unique)
    fields = structured["fields"]
    check(Path(replay["source_run"].replace("\\", "/")) == ATTEMPT
          and execution["paper_id"] == structured["paper_id"] == pid
          and execution["document_sha256"] == paper["document_sha256"] == replay["source_sha256"]
          and response["done"] and response["done_reason"] == "stop"
          and execution["candidate_verdicts"] == fields and execution["stage_trace"] == structured["trace"]
          and context["trace"] == structured["trace"]["context"]
          and set(fields) == set(original) == set(FIELDS), "Wrong replay run or output")
    pdf = root / "data/live/document.pdf"
    check(pdf.is_file() and digest(pdf.read_bytes()) == replay["source_sha256"], f"Missing or wrong PDF: {pdf}")
    packet.inventory[str(pdf)] = replay["source_sha256"]
    packet.source(paper, "FULL_TEXT", pdf.read_bytes(), "pdf", {"document_sha256": replay["source_sha256"]})
    chunks = unique((c["chunk_id"], c) for c in saved("chunks"))
    delivered = unique((c["chunk_id"], c) for c in context["delivered_chunks"])
    check(list(delivered) == context["trace"]["delivered_chunk_ids"], "Delivery trace mismatch")
    reviewed = unique((row["candidate_id"], row) for row in replay["rows"])
    classified = unique((row["candidate_id"], row) for row in saved("candidate_classification")["candidates"])
    generated = unique((f"{k}:{i}", obj) for k, values in original.items() for i, obj in enumerate(values))
    check(generated.keys() == reviewed.keys() == classified.keys() and len(generated) == replay["candidates"] == 9,
          "Replay candidate set differs")
    transitions = Counter()
    for field in FIELDS:
        if not original[field]:
            check(len(fields[field]) == 1 and fields[field][0]["value"] is None
                  and fields[field][0]["status"] == "MISSING", "Unexpected empty field")
            continue
        slot = packet.slot("replay", pid, field, execution["status"])
        for i, (item, decision) in enumerate(zip(original[field], fields[field], strict=True)):
            cid = f"{field}:{i}"
            row, label = reviewed[cid], classified[cid]
            chunk_id = item["chunk_id"]
            chunk = chunks[chunk_id]
            check(chunk["paper_id"] == pid and chunk_id in delivered
                  and chunk["text"].startswith(delivered[chunk_id]["text"])
                  and row["chunk_id"] == label["chunk_id"] == chunk_id
                  and field == label["field"] == decision["field"]
                  and item["value"] == decision["value"] == item["evidence_span"]
                  and row["before"] == label["final"] == decision["final"]
                  and row["before_reason"] == label["abstain_reason"] == decision["abstain_reason"]
                  and bool(row["refs"]) == (row["after"] == "RETURNED"), f"Replay mismatch: {cid}")
            for ref in row["refs"]:
                check(ref["paper_id"] == pid and ref["chunk_id"] == chunk_id
                      and chunk["char_start"] <= ref["char_start"] < ref["char_end"] <= chunk["char_end"],
                      "Replay reference mismatch")
            transitions[row["before"], row["after"]] += 1
            packet.candidate(slot, cid, item["value"], provenance="ollama_response.json/message/content",
                             **{k: row[k] for k in ("before", "after", "before_reason", "after_reason",
                                                     "chunk_id", "refs")})
    check(transitions == {("ABSTAINED", "RETURNED"): 3, ("RETURNED", "RETURNED"): 1,
                          ("ABSTAINED", "ABSTAINED"): 5}
          and (replay["before_returned"], replay["after_returned"], replay["recovered"]) == (1, 4, 3),
          "Unexpected replay transitions")


def counts(key):
    result = {}
    for cohort in ("six", "replay", "ragas"):
        slots = [s for s in key["slots"].values() if s["cohort"] == cohort]
        rows = [v for v in key["candidates"].values() if v["cohort"] == cohort]
        summary = dict(papers=len({s["paper_id"] for s in slots}), slots=len(slots), candidates=len(rows))
        if cohort == "six":
            summary["original_selection_ids"] = sum(v["original_id"] is not None for v in rows)
            summary["distinct_returned_spans"] = len({v["matched_span"] for v in rows if v["final"] == "RETURNED"})
            summary["distinct_matched_spans"] = len({v["matched_span"] for v in rows})
            for scope in ("FULL_TEXT", "ABSTRACT_ONLY"):
                group = [s for s in slots if s["scope"] == scope]
                items = [r for r in rows if r["scope"] == scope]
                summary[scope] = dict(papers=len({s["paper_id"] for s in group}), slots=len(group),
                                      candidates=len(items), returned=sum(v["final"] == "RETURNED" for v in items),
                                      withheld=sum(v["final"] == "ABSTAINED" for v in items),
                                      failed=sum(s["status"] == "EXTRACTION_FAILED" for s in group),
                                      empty=sum(s.get("missing") == "missing_evidence" for s in group))
        if cohort == "replay":
            summary.update(before=sum(r["before"] == "RETURNED" for r in rows),
                           after=sum(r["after"] == "RETURNED" for r in rows),
                           recovered=sum(r["before"] != r["after"] for r in rows))
        result[cohort] = summary
    return result


class Packet:
    def __init__(self, seed):
        self.seed = seed
        self.inventory = {}
        self.sources = {}
        self.slots = {}
        self.candidates = {}
        self.blockers = []
        self.optional = []

    def load(self, path):
        data = path.read_bytes()
        self.inventory[str(path)] = digest(data)
        return json.loads(data, object_pairs_hook=unique)

    def token(self, *parts):
        return digest(encode([self.seed, *parts]))[:24]

    def source(self, paper, scope, data, suffix, version):
        pid = paper["paper_id"]
        check(pid not in self.sources and data and (suffix != "pdf" or data.startswith(b"%PDF-")),
              "Invalid or duplicate source")
        name = f"sources/{self.token('source', pid, digest(data))}.{suffix}"
        self.sources[pid] = dict(paper=paper["title"], scope=scope, source=name, data=data,
                                 version=version, sha256=digest(data))

    def slot(self, cohort, pid, field, status):
        sid = self.token("slot", cohort, pid, field)
        check(sid not in self.slots and field in FIELDS, "Duplicate slot or unexpected field")
        src = self.sources[pid]
        slot = dict(item_id=sid, cohort=cohort, paper_id=pid, field=field, status=status,
                    paper=src["paper"], scope=src["scope"], source=src["source"])
        self.slots[sid] = slot
        return slot

    def candidate(self, slot, cid, text, **private):
        item = self.token("candidate", slot["item_id"], cid)
        check(item not in self.candidates and self.slots.get(slot["item_id"]) == slot, "Bad candidate link")
        self.candidates[item] = dict(slot, item_id=item, slot_id=slot["item_id"], candidate_id=cid,
                                     candidate=text, **private)

    def export(self, out, rubric):
        reviewer, marker, _ = rubric.partition("## Coordinator only")
        check(marker and "## Reviewer instructions" in reviewer, "Unexpected rubric")
        files = {"rubric.md": reviewer.rstrip().encode() + b"\n"}
        for src in self.sources.values():
            check(src["source"] not in files, "Two sources share a path")
            files[src["source"]] = src["data"]
        key = dict(seed=self.seed, slots=self.slots, candidates=self.candidates,
                   sources={pid: {k: v for k, v in src.items() if k != "data"}
                            for pid, src in self.sources.items()})
        round_id = self.token("round", key, digest(files["rubric.md"]))
        key["round_id"] = round_id
        sheets = {}
        prompts = source_sheets(key)
        for sheet in [*prompts, "B"]:
            name = SHEETS[sheet]
            items = self.candidates.values() if sheet == "B" else (
                s for s in self.slots.values() if s["cohort"] == sheet)
            rows = []
            for item in sorted(items, key=lambda v: self.token("order", v["item_id"])):
                row = {k: item[k] for k in ("item_id", "paper", "scope", "source")}
                row.update(round_id=round_id, requested_field=item["field"].replace("_", " "))
                if sheet == "B":
                    row["candidate"] = item["candidate"]
                check(re.fullmatch(r"sources/[0-9a-f]{24}\.(txt|pdf)", row["source"])
                      and row["source"] in files, "Unsafe or missing source")
                for cell in row.values():
                    safe(cell)
                rows.append(row)
            sheets[name] = (header(sheet), rows)
        out.mkdir(parents=True, exist_ok=False)
        (out / "sources").mkdir()
        for name, data in files.items():
            with (out / name).open("xb") as stream:
                stream.write(data)
        for name, (columns, rows) in sheets.items():
            with (out / name).open("x", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, quoting=csv.QUOTE_ALL)
                writer.writeheader()
                writer.writerows(rows)
            with (out / name).open(encoding="utf-8-sig", newline="") as stream:
                check(list(csv.reader(stream)) == [columns] + [[r.get(c, "") for c in columns] for r in rows],
                      "CSV round trip changed a cell")
        key["files"] = {n: digest((out / n).read_bytes()) for n in [*files, *sheets]}
        key["eligible"] = not self.blockers
        key["protocol"] = dict(replay=str(ATTEMPT),
                               sources="Check hashes and reviewer access before handing out materials")
        if "six" in prompts:
            key["protocol"].update(six=RUN, id_basis="Original selections where archived, otherwise exact saved values only")
        write_json(out / "inventory.json", self.inventory)
        write_json(out / "key.json", key)
        summary = counts(key)
        if prompts == ["replay"]:
            summary = {"replay": summary["replay"]}
        report = dict(round_id=round_id, counts=summary, blockers=self.blockers, optional_missing=self.optional,
                      status="HOLD" if self.blockers else "AWAITING_SOURCE_ACCESS", gate="pending")
        write_json(out / "report.json", report)
        return report


def build(root, out, seed, pdf_dir, *, replay_only=False):
    check(not out.exists(), f"Round already exists: {out}")
    packet = Packet(seed)
    try:
        if not replay_only:
            six(root, packet, pdf_dir)
        quotation(root, packet)
        if replay_only:
            check(len(packet.slots) == len(packet.candidates) == 9 and len(packet.sources) == 1,
                  "Expected nine separate prompts and candidates from one paper")
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        out.mkdir(parents=True, exist_ok=False)
        write_json(out / "inventory.json", packet.inventory)
        write_json(out / "report.json", dict(status="HOLD", error=str(exc), blockers=packet.blockers,
                                             partial_counts=counts(vars(packet))))
        raise
    if not replay_only:
        check(sum(s["cohort"] == "six" for s in packet.slots.values()) == 60
              and len(packet.candidates) == 51, "Unexpected frozen round size")
        packet.optional.append(f"Ragas job 1252a7f3: missing matched saved answers, original and relocation "
                               f"decisions, source and index snapshot ({root / 'data/jobs.sqlite3'}, "
                               f"{root / 'data/chroma'}). Skipped.")
    rubric = root / "research/review/RUBRIC.md"
    packet.inventory[str(rubric)] = digest(rubric.read_bytes())
    return packet.export(out, rubric.read_text(encoding="utf8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-only", action="store_true", help="Attempt 03 alone, using a fresh --output")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seed", help="Private shuffle seed, generated once and stored in key.json by default")
    parser.add_argument("--source-dir", type=Path, default=ROOT / "outputs/six-paper" / RUN / "acquisition",
                        help="Local original PDFs named <document_sha256>.pdf")
    args = parser.parse_args()
    if args.replay_only and args.output is None:
        parser.error("--replay-only requires a fresh --output directory")
    output = (args.output or ROOT / "outputs/review").resolve()
    print(json.dumps(build(ROOT, output, args.seed or secrets.token_hex(24), args.source_dir.resolve(),
                           replay_only=args.replay_only), indent=2))
