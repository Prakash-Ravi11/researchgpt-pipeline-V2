"""Coordinator-only. Lock A, then B, then adjudicate in a separate file."""
import argparse
import csv
import io
from collections import Counter
from pathlib import Path

from build_review_packet import (A, B, SHEETS, check, digest, encode, header, read,
                                 source_sheets, unique, write_json)

LABELS = {"answerable": ("yes", "no"), "field_relevance": ("yes", "partly", "no"),
          "claim_support": ("yes", "no")}
RESOLVED = ["round_id", "item_id", "dimension", "resolved", "reason", "locator"]


def records(data, columns):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    check(reader.fieldnames == columns, "Unexpected sheet columns")
    for row in reader:
        check(None not in row and None not in row.values(), "Malformed rating row")
        yield row


def paired_inputs(original, submitted, sheet):
    columns = header(sheet)
    answers = B if sheet == "B" else A
    base = unique((r["item_id"], r) for r in records(original, columns))
    received = unique((r["item_id"], r) for r in records(submitted, columns))
    check(received.keys() == base.keys(), "Added or dropped items")
    for item, row in received.items():
        check(all(row[k] == base[item][k] for k in columns if k not in answers),
              "Wrong round or changed prompt")
        for dimension in LABELS.keys() & row.keys():
            check(row[dimension] in ("", *LABELS[dimension]), "Unknown label")
    return received


def rating(row, dimension):
    choice = row[dimension]
    if row["source_issue"].strip():
        return None, "source_issue"
    if not choice:
        return None, "blank"
    if dimension == "answerable":
        required = ("answer", "locator") if choice == "yes" else ("missing_information",)
    elif dimension == "field_relevance":
        required = ("field_reason", "field_locator")
    else:
        required = ("support_reason", "support_locator")
    if not all(row[k].strip() for k in required):
        return None, "incomplete"
    return choice, None


def compare(key, pairs):
    totals, differences, pending, agreed = {}, [], [], {}
    for sheet, (left, right) in pairs.items():
        items = key["candidates" if sheet == "B" else "slots"]
        for item, first in left.items():
            cohort = items[item]["cohort"]
            for dim in LABELS:
                if dim not in first:
                    continue
                x, y = [rating(r, dim) for r in (first, right[item])]
                for group in ("overall", cohort):
                    stat = totals.setdefault(group, {}).setdefault(dim, Counter(paired=0, identical=0))
                    if x[0] and y[0]:
                        stat["paired"] += 1
                        stat["identical"] += int(x[0] == y[0])
                    else:
                        stat["unpaired"] += 1
                if not x[0] or not y[0]:
                    pending.append(dict(item_id=item, dimension=dim, first=x[1], second=y[1]))
                elif x[0] != y[0]:
                    differences.append(dict(item_id=item, dimension=dim, first=x[0], second=y[0]))
                else:
                    agreed[item, dim] = x[0]
    for questions in totals.values():
        for stat in questions.values():
            stat["agreement"] = stat["identical"] / stat["paired"] if stat["paired"] else None
    return dict(raw=totals, disagreements=differences, pending=pending), agreed


def resolve(round_id, report, agreed, data):
    check(not report["pending"], "Missing or unassessable ratings")
    expected = {(d["item_id"], d["dimension"]) for d in report["disagreements"]}
    rows = unique(((r["item_id"], r["dimension"]), r) for r in records(data, RESOLVED))
    check(rows.keys() == expected, "Resolve exactly the disagreements")
    resolved = agreed.copy()
    for pair, row in rows.items():
        check(row["round_id"] == round_id and row["resolved"] in LABELS[pair[1]]
              and row["reason"].strip() and row["locator"].strip(), "Invalid adjudication")
        resolved[pair] = row["resolved"]
    return resolved


def outcomes(key, ratings):
    cases, six, ragas = [], {}, []
    for item, value in key["candidates"].items():
        relevance, support = ratings[item, "field_relevance"], ratings[item, "claim_support"]
        case = dict(item_id=item, field=value["field"], relevance=relevance, support=support)
        if value["cohort"] == "replay" and value["before"] != value["after"]:
            cases.append(case)
        if value["cohort"] == "ragas":
            ragas.append(case)
    check(len(cases) == 3, "Replay gate requires three cases")
    gate = "advance" if all(c["relevance"] == c["support"] == "yes" for c in cases) else "fix"
    if "six" not in source_sheets(key):
        return dict(gate=gate, replay=cases)
    for scope in ("FULL_TEXT", "ABSTRACT_ONLY"):
        slots = {k: s for k, s in key["slots"].items() if s["cohort"] == "six" and s["scope"] == scope}
        returned = {k: v for k, v in key["candidates"].items()
                    if v["slot_id"] in slots and v["final"] == "RETURNED"}
        filled = {v["slot_id"] for v in returned.values()}
        relevance = Counter({label: 0 for label in LABELS["field_relevance"]})
        relevance.update(ratings[k, "field_relevance"] for k in returned)
        by_status = {}
        for group, failed in (("extraction_failure", True), ("completed", False)):
            ids = [k for k, s in slots.items() if (s["status"] == "EXTRACTION_FAILED") == failed]
            answerable = [k for k in ids if ratings[k, "answerable"] == "yes"]
            missed = [k for k in answerable if k not in filled]
            by_status[group] = dict(slots=len(ids), answerable=len(answerable),
                                    answerable_without_return=len(missed), item_ids=missed)
        six[scope] = dict(slots=len(slots), returned_values=len(returned), relevance=relevance,
                          by_extraction=by_status)
    return dict(gate=gate, replay=cases, six=six, ragas=ragas)


def verify(folder):
    key = read(folder / "key.json")
    report = read(folder / "report.json")
    check(key["eligible"] and not report["blockers"] and key["round_id"] == report["round_id"],
          "Private draft is on hold")
    for name, sha in key["files"].items():
        check(digest((folder / name).read_bytes()) == sha, "Source or sheet changed")
    return key


def locked(folder, stage, key):
    location = folder / stage
    lock = read(location / "lock.json")
    check(lock["key"] == digest(encode(key)), "Wrong frozen round")
    for name, sha in lock["files"].items():
        check(digest((location / name).read_bytes()) == sha, "Frozen response changed")
    return lock


def freeze(folder, stage, people, paths, attested):
    key = verify(folder)
    check(len(people) == 2 and all(p.strip() for p in people)
          and len({p.strip().casefold() for p in people}) == 2 and attested,
          "Require two independent non-tuners with verified access to all sources")
    sheets = source_sheets(key) if stage == "A" else ["B"]
    if stage == "B":
        check(locked(folder, "A", key)["reviewers"] == people, "Reviewer pair or order changed")
    check(len(paths) == 2 * len(sheets) and len({p.resolve() for p in paths}) == len(paths),
          "Need distinct responses for both reviewers")
    data = {f"{index}_{SHEETS[sheet]}": paths[index * len(sheets) + pos].read_bytes()
            for index in range(2) for pos, sheet in enumerate(sheets)}
    pairs = validate_stage(folder, sheets, data)
    report, _ = compare(key, pairs)
    check(not report["pending"], f"Incomplete responses: {report['pending']}")
    dest = folder / stage
    dest.mkdir(exist_ok=False)
    for name, content in data.items():
        with (dest / name).open("xb") as stream:
            stream.write(content)
    write_json(dest / "lock.json", dict(reviewers=people, key=digest(encode(key)),
                                        files={n: digest(b) for n, b in data.items()}))


def validate_stage(folder, sheets, data):
    pairs = {}
    for sheet in sheets:
        name = SHEETS[sheet]
        original = (folder / name).read_bytes()
        pairs[sheet] = [paired_inputs(original, data[f"{i}_{name}"], sheet) for i in range(2)]
    return pairs


def release_b(folder):
    """Prepare a local handout only after both complete A responses are locked."""
    key = verify(folder)
    check((folder / "A/lock.json").is_file(), "Lock both Sheet A responses before releasing B")
    lock = locked(folder, "A", key)
    data = {name: (folder / "A" / name).read_bytes() for name in lock["files"]}
    pairs = validate_stage(folder, source_sheets(key), data)
    report, _ = compare(key, pairs)
    check(not report["pending"], "Sheet A is incomplete")
    handout = folder / "release"
    handout.mkdir(exist_ok=False)
    with (handout / SHEETS["B"]).open("xb") as stream:
        stream.write((folder / SHEETS["B"]).read_bytes())


def score(folder, adjudication=None):
    key = verify(folder)
    pairs = {}
    for stage, names in (("A", source_sheets(key)), ("B", ["B"])):
        lock = locked(folder, stage, key)
        if stage == "A":
            people = lock["reviewers"]
        check(people == lock["reviewers"], "Reviewer pair changed")
        data = {n: (folder / stage / n).read_bytes() for n in lock["files"]}
        pairs.update(validate_stage(folder, names, data))
    report, agreed = compare(key, pairs)
    report.update(round_id=key["round_id"], gate="pending")
    if adjudication is None:
        write_json(folder / "agreement.json", report)
        with (folder / "resolve.csv").open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=RESOLVED)
            writer.writeheader()
            for row in report["disagreements"]:
                writer.writerow(dict(round_id=key["round_id"], item_id=row["item_id"], dimension=row["dimension"]))
        return
    check(report == read(folder / "agreement.json"), "Agreement log mismatch")
    data = adjudication.read_bytes()
    result = outcomes(key, resolve(key["round_id"], report, agreed, data))
    with (folder / "adjudicated.csv").open("xb") as stream:
        stream.write(data)
    write_json(folder / "outcomes.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    commands = parser.add_subparsers(dest="stage", required=True)
    commands.add_parser("release-b", help="Create a local B handout after locking both A responses")
    for stage in ("A", "B"):
        command = commands.add_parser(stage)
        command.add_argument("--reviewers", nargs=2, required=True, help="Private reviewer codes in fixed order")
        command.add_argument("--independent-non-tuners-with-source-access", action="store_true", required=True)
        command.add_argument("responses", type=Path, nargs="+" if stage == "A" else 2,
                             help="One file per sheet per reviewer, reviewer 1 then 2. Main A before additional if both.")
    commands.add_parser("agreement")
    commands.add_parser("resolve").add_argument("adjudication", type=Path)
    args = parser.parse_args()
    if args.stage in ("A", "B"):
        freeze(args.folder, args.stage, args.reviewers, args.responses, args.independent_non_tuners_with_source_access)
    elif args.stage == "release-b":
        release_b(args.folder)
    else:
        score(args.folder, getattr(args, "adjudication", None))
