"""Generate deterministic, model-input-only cases and separate checked oracle answers.

This program calls no model and implements no cache. It verifies generated data
through NanoAgent's public verifier interface before writing a reproducible set.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SEED = 237
TASKS = {
    "pc-coverage-timeline": ("resolve-coverage", "resolve_coverage"),
    "pc-claim-allocation": ("allocate-claims", "allocate_claims"),
    "pc-payment-ledger": ("reconcile-ledger", "reconcile_ledger"),
    "pc-evidence-audit": ("audit-evidence", "audit_evidence"),
    "pc-recheck-planner": ("plan-rechecks", "compute_recheck_plan"),
}
FAMILIES = ("small", "medium", "large")


def canonical(value):
    """Preserve exact strings, types and array order; order mapping keys only."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def seeded_rng(seed, plugin, split, index):
    # Stable across Python processes; Python's randomized hash() is not used.
    return random.Random(int(digest([seed, plugin, split, index]), 16))


def make_coverage(family, tag, rng):
    policies, endorsements, claims = [], [], []
    count = (1, 2, 4)[family]
    for i in range(count):
        pid = f"{tag}-p{i}"
        category = "auto" if i == 3 else "health"
        deductible = rng.randint(10, 90) * 100
        for version, start, end in ((1, "2026-01-01", "2026-07-01"), (2, "2026-07-01", None)):
            policies.append({"policy_id": pid, "version_id": f"{pid}-v{version}", "category": category,
                             "effective_from": start, "effective_to": end,
                             "terms": {"deductible_cents": deductible * version,
                                       "coinsurance_bps": 0 if category == "auto" else 1500,
                                       "limit_cents": 100000 * version}})
        claims.extend([{"claim_id": f"{pid}-before", "policy_id": pid, "category": category,
                        "event_date": "2026-06-30"},
                       {"claim_id": f"{pid}-after", "policy_id": pid, "category": category,
                        "event_date": "2026-07-01"}])
        if i == 1:
            for j, value in enumerate((700, 800)):
                endorsements.append({"endorsement_id": f"{pid}-e{j}", "policy_id": pid,
                                     "category": category, "effective_from": "2026-07-01", "effective_to": None,
                                     "overrides": [{"field": "deductible_cents", "value": value}]})
        if i == 2:
            duplicate = copy.deepcopy(policies[-1])
            duplicate["version_id"] = f"{pid}-overlap"
            policies.append(duplicate)
    claims.append({"claim_id": f"{tag}-missing", "policy_id": f"{tag}-absent",
                   "category": "health", "event_date": "2026-07-01"})
    before = {"policies": policies, "endorsements": endorsements, "claims": claims}
    after = copy.deepcopy(before)
    after["claims"][0]["event_date"] = "2026-07-01"
    return before, after


def make_allocation(family, tag, rng):
    claims = []
    for i in range((1, 2, 4)[family]):
        category = "health" if i % 2 == 0 else "auto"
        lines = []
        for j in range((1, 3, 6)[family]):
            allowed = 1 if i == 0 and j == 0 else rng.randint(1, 20000)
            lines.append({"line_id": f"l{j}", "billed_cents": allowed + 100, "allowed_cents": allowed})
        claims.append({"claim_id": f"{tag}-c{i}", "category": category, "line_items": lines,
                       "deductible_cents": 0 if i == 0 else 500,
                       "deductible_used_cents": 0,
                       "coinsurance_bps": 5000 if category == "health" else 0,
                       "limit_cents": 500 if i == 2 else 100000})
    before = {"claims": claims}
    after = copy.deepcopy(before)
    after["claims"][0]["line_items"][0]["allowed_cents"] += 1
    return before, after


def make_ledger(family, tag, rng):
    claims, events = [], []
    for i in range((1, 2, 4)[family]):
        cid = f"{tag}-c{i}"
        amount = rng.randint(100, 999)
        claims.append({"claim_id": cid, "expected_cents": amount * 2})
        payment = {"event_id": f"{cid}-p", "claim_id": cid, "posted_on": "2026-11-01",
                   "kind": "payment", "amount_cents": amount, "reverses_id": ""}
        events.append(payment)
        events.append({"event_id": f"{cid}-future", "claim_id": cid, "posted_on": "2026-11-03",
                       "kind": "payment", "amount_cents": amount, "reverses_id": ""})
        if i == 0:
            events.append(copy.deepcopy(payment))
        if family >= 1 and i % 2 == 1:
            events.append({"event_id": f"{cid}-reverse", "claim_id": cid, "posted_on": "2026-11-02",
                           "kind": "reversal", "amount_cents": amount, "reverses_id": payment["event_id"]})
        if family == 2:
            extra = copy.deepcopy(payment)
            extra["event_id"] = f"{cid}-distinct"
            events.append(extra)
    # Reversal references are resolved by identity, not input order.
    rng.shuffle(events)
    before = {"as_of": "2026-11-02", "claims": claims, "events": events}
    after = copy.deepcopy(before)
    after["as_of"] = "2026-11-03"
    return before, after


def make_evidence(family, tag, rng):
    documents, facts = [], []
    for i in range((1, 2, 3)[family]):
        did = f"{tag}-d{i}"
        value = str(rng.randint(100, 999))
        text = f"deductible={value}\nowner=王明\nnote=\ncode=a=b\nPolicy summary"
        pages = [{"page": 1, "text": text}]
        if family:
            pages.append({"page": 2, "text": "limit=900\nlimit=901\nlimit=900"})
        documents.append({"document_id": did, "pages": pages})
        facts.extend([{"fact_id": f"{did}-value", "document_id": did, "page": 1, "key": "deductible",
                       "value": value, "quote": f"deductible={value}"},
                      {"fact_id": f"{did}-unicode", "document_id": did, "page": 1, "key": "owner",
                       "value": "王明", "quote": "owner=王明"}])
        if family:
            facts.append({"fact_id": f"{did}-conflict", "document_id": did, "page": 2,
                          "key": "limit", "value": "900", "quote": "limit=900"})
        if family == 2:
            facts.append({"fact_id": f"{did}-missing", "document_id": did, "page": 3,
                          "key": "note", "value": "", "quote": "note="})
    before = {"documents": documents, "facts": facts}
    after = copy.deepcopy(before)
    old = facts[0]["quote"]
    new = f"deductible={int(facts[0]['value']) + 1}"
    after["documents"][0]["pages"][0]["text"] = after["documents"][0]["pages"][0]["text"].replace(old, new, 1)
    return before, after


def make_planner(family, tag, rng):
    del rng
    n = lambda name, parents, fields, cached=True: {  # noqa: E731
        "id": f"{tag}-{name}", "dependencies": [f"{tag}-{p}" for p in parents],
        "input_fields": fields, "cached": cached,
    }
    if family == 0:
        nodes = [n("root", [], ["policy"]), n("left", ["root"], ["payments"]),
                 n("report", ["left"], [])]
    else:
        nodes = [n("root", [], ["policy"]), n("left", ["root"], ["payments"]),
                 n("right", ["root"], ["other"]), n("join", ["left", "right"], []),
                 n("tail", ["join"], []), n("isolated", [], ["independent"])]
        if family == 2:
            nodes.extend([n("branch", ["right"], []), n("leaf", ["branch", "tail"], [], False),
                          n("island2", [], ["unrelated"]), n("island3", ["island2"], [])])
    before = {"nodes": nodes, "changed_fields": ["payments"]}
    after = copy.deepcopy(before)
    after["changed_fields"] = ["policy"]
    return before, after


MAKERS = dict(zip(TASKS, (make_coverage, make_allocation, make_ledger, make_evidence, make_planner), strict=True))


def oracle_coverage(x):
    def active(item, claim):
        return (item["policy_id"] == claim["policy_id"] and item["category"] == claim["category"]
                and item["effective_from"] <= claim["event_date"]
                and (item["effective_to"] is None or claim["event_date"] < item["effective_to"]))
    rows = []
    for c in x["claims"]:
        p = [p for p in x["policies"] if active(p, c)]
        row = {"claim_id": c["claim_id"], "candidate_version_ids": sorted(p["version_id"] for p in p),
               "version_id": None, "endorsement_ids": [], "conflicting_fields": [], "terms": None,
               "status": "missing" if not p else "overlap"}
        if len(p) == 1:
            e = [e for e in x["endorsements"] if active(e, c)]
            changes = {}
            for endorsement in e:
                for change in endorsement["overrides"]:
                    changes.setdefault(change["field"], set()).add(change["value"])
            conflicts = sorted(k for k, v in changes.items() if len(v) != 1)
            row.update(version_id=p[0]["version_id"], endorsement_ids=sorted(e["endorsement_id"] for e in e),
                       conflicting_fields=conflicts, status="endorsement_conflict" if conflicts else "selected")
            if not conflicts:
                row["terms"] = {**p[0]["terms"], **{k: next(iter(v)) for k, v in changes.items()}}
        rows.append(row)
    return {"resolutions": rows}


def oracle_allocation(x):
    rows = []
    for c in x["claims"]:
        billed = sum(line["billed_cents"] for line in c["line_items"])
        allowed = sum(line["allowed_cents"] for line in c["line_items"])
        remaining = max(c["deductible_cents"] - c["deductible_used_cents"], 0)
        share = min(remaining, allowed)
        # Exact rational half-up; the independent plugin verifier uses Decimal.
        coinsurance = ((allowed - share) * c["coinsurance_bps"] + 5000) // 10000
        gross = allowed - share - coinsurance
        insurer = min(gross, c["limit_cents"])
        rows.append({"claim_id": c["claim_id"], "billed_cents": billed, "allowed_cents": allowed,
                     "remaining_deductible_cents": remaining, "deductible_share_cents": share,
                     "coinsurance_cents": coinsurance, "insurer_before_limit_cents": gross,
                     "limit_reduction_cents": gross - insurer, "insurer_cents": insurer,
                     "patient_cents": allowed - insurer})
    return {"allocations": rows}


def oracle_ledger(x):
    rows = []
    for claim in x["claims"]:
        all_events = [e for e in x["events"] if e["claim_id"] == claim["claim_id"]]
        unique = {e["event_id"]: e for e in all_events}
        included = [e for e in unique.values() if e["posted_on"] <= x["as_of"]]
        paid = sum(e["amount_cents"] * (1 if e["kind"] == "payment" else -1) for e in included)
        balance = claim["expected_cents"] - paid
        rows.append({"claim_id": claim["claim_id"], "expected_cents": claim["expected_cents"],
                     "paid_cents": paid, "balance_cents": balance,
                     "status": "balanced" if balance == 0 else "underpaid" if balance > 0 else "overpaid",
                     "included_event_ids": sorted(e["event_id"] for e in included),
                     "excluded_event_ids": sorted(e["event_id"] for e in unique.values()
                                                  if e["posted_on"] > x["as_of"]),
                     "duplicate_event_ids": sorted(k for k in unique
                                                   if sum(e["event_id"] == k for e in all_events) > 1)})
    return {"balances": rows}


def oracle_evidence(x):
    rows = []
    docs = {d["document_id"]: {p["page"]: p["text"] for p in d["pages"]} for d in x["documents"]}
    for fact in x["facts"]:
        page = docs.get(fact["document_id"], {}).get(fact["page"])
        pairs = []
        for line in [] if page is None else page.splitlines():
            key, sep, value = line.partition("=")
            if sep and re.fullmatch("[a-z][a-z0-9_]{0,63}", key):
                pairs.append((key, value))
        values = sorted({v for k, v in pairs if k == fact["key"]})
        quote = fact["quote"]
        key, sep, value = quote.partition("=")
        if fact["document_id"] not in docs:
            status = "missing_document"
        elif page is None:
            status = "missing_page"
        elif not quote:
            status = "missing_quote"
        elif quote not in page.splitlines():
            status = "quote_mismatch"
        elif not sep or re.fullmatch("[a-z][a-z0-9_]{0,63}", key) is None:
            status = "malformed_quote"
        elif key != fact["key"]:
            status = "key_mismatch"
        elif value != fact["value"]:
            status = "value_mismatch"
        elif len(values) > 1:
            status = "source_conflict"
        else:
            status = "supported"
        rows.append({"fact_id": fact["fact_id"], "status": status, "observed_values": values})
    supported = sum(r["status"] == "supported" for r in rows)
    return {"findings": rows, "supported_count": supported, "rejected_count": len(rows) - supported}


def oracle_planner(x):
    parents = {n["id"]: set(n["dependencies"]) for n in x["nodes"]}
    changed = set(x["changed_fields"])
    directly = {n["id"] for n in x["nodes"] if not n["cached"] or changed.intersection(n["input_fields"])}
    def affected(name):
        return name in directly or any(affected(parent) for parent in parents[name])
    required = {name for name in parents if affected(name)}
    done = set(parents) - required
    order = []
    while done != set(parents):
        ready = min(name for name in parents if name not in done and parents[name] <= done)
        done.add(ready)
        order.append(ready)
    return {"rerun_ids": sorted(required), "reused_ids": sorted(set(parents) - required), "execution_order": order}


ORACLES = dict(zip(TASKS, (oracle_coverage, oracle_allocation, oracle_ledger, oracle_evidence, oracle_planner), strict=True))


def make_case(plugin, split, index, family, variant, arguments):
    case_id = f"{plugin}.{split}.{index:02d}.{variant}"
    return {"case_id": case_id, "split": split, "plugin": plugin, "task": TASKS[plugin][0],
            "family": FAMILIES[family], "variant": variant,
            "input_sha256": digest(arguments), "arguments": arguments}


def proposed_dataset(seed=DEFAULT_SEED, trials=5):
    if trials < 3:
        raise ValueError("at least three trials are needed to rotate all fixture families")
    development, evaluation, controls, answers, pairs = [], [], [], [], []
    for plugin, maker in MAKERS.items():
        for split, count in (("development", 1), ("evaluation", trials), ("control", 1)):
            for index in range(count):
                family = index % 3 if split == "evaluation" else 0 if split == "development" else 2
                tag = f"{split[:3]}{index}-{seed}"
                a, changed = maker(family, tag, seeded_rng(seed, plugin, split, index))
                bucket = {"development": development, "evaluation": evaluation, "control": controls}[split]
                variants = (("A", a), ("A_changed", changed)) if split == "evaluation" else (("A", a),)
                made = []
                for variant, arguments in variants:
                    case = make_case(plugin, split, index, family, variant, arguments)
                    bucket.append(case)
                    made.append(case)
                    answers.append({"case_id": case["case_id"], "plugin": plugin, "task": TASKS[plugin][0],
                                    "input_sha256": case["input_sha256"], "output": ORACLES[plugin](arguments)})
                if split == "evaluation":
                    pairs.append({"plugin": plugin, "trial": index,
                                  "case_ids": [made[0]["case_id"], made[0]["case_id"],
                                               made[1]["case_id"], made[1]["case_id"]],
                                  "roles": ["cold", "exact_repeat", "changed", "changed_repeat"]})
    plan = {"schema_version": 1, "seed": seed, "trial_count": trials,
            "model_slots": ["model_1", "model_2"], "model_ids_frozen": False,
            "arms": ["baseline", "modified"], "comparison_unit": "whole_sequence_including_warmup",
            "model_assignment_note": "Replace slots with exact available model IDs and freeze settings before runs.",
            "paired_sequences": [], "zero_repeat_controls": [],
            "execution_notes": ["Both arms receive identical arguments and prompt; never send oracle files to a model.",
                                "Use a new cache per sequence/trial/model; include every warmup in totals.",
                                "Counterbalance arm order by trial; never mix cached results across models.",
                                "The control is a single fresh request per task/model/arm, not a repeated-trial estimate."]}
    for model in plan["model_slots"]:
        for pair in pairs:
            plan["paired_sequences"].append({"sequence_id": f"{model}.{pair['plugin']}.t{pair['trial']}",
                                             "model_slot": model, "arm_order": plan["arms"][::1 if pair["trial"] % 2 == 0 else -1],
                                             **pair})
        for case in controls:
            plan["zero_repeat_controls"].append({"sequence_id": f"{model}.{case['plugin']}.control",
                                                "model_slot": model, "plugin": case["plugin"],
                                                "case_ids": [case["case_id"]], "roles": ["unique_control"]})
    return {"development": development, "evaluation": evaluation, "controls": controls,
            "answers": answers, "plan": plan}


def safety_cases(dataset):
    negatives = []
    answers = {x["case_id"]: x for x in dataset["answers"]}
    for case in dataset["development"]:
        plugin = case["plugin"]
        invalid = copy.deepcopy(case["arguments"])
        malformed = copy.deepcopy(case["arguments"])
        collection = next(k for k, v in malformed.items() if isinstance(v, list))
        malformed[collection] = "a collection must not be a string"
        forged = copy.deepcopy(answers[case["case_id"]]["output"])
        if plugin == "pc-coverage-timeline":
            invalid["claims"][0]["event_date"] = "2026-02-29"
            forged["resolutions"][0]["terms"]["deductible_cents"] += 1
        elif plugin == "pc-claim-allocation":
            invalid["claims"][0]["line_items"][0]["allowed_cents"] = -1
            forged["allocations"][0]["patient_cents"] += 1
        elif plugin == "pc-payment-ledger":
            invalid["events"][0]["amount_cents"] = 0
            forged["balances"][0]["paid_cents"] += 1
        elif plugin == "pc-evidence-audit":
            invalid["documents"][0]["pages"][0]["page"] = 0
            forged["supported_count"] += 1
        else:
            invalid["nodes"][0]["dependencies"] = [invalid["nodes"][0]["id"]]
            forged["rerun_ids"] = []
        negatives.extend([{"case_id": case["case_id"], "kind": "invalid_semantic_input", "arguments": invalid},
                          {"case_id": case["case_id"], "kind": "malformed_input", "arguments": malformed},
                          {"case_id": case["case_id"], "kind": "forged_typed_output", "output": forged}])
    return negatives


def verify_dataset(dataset, root=ROOT):
    """Use the official isolated verifier, twice per invocation as NanoAgent specifies."""
    from nanoagent.plugin.manifest import load_manifest
    from nanoagent.plugin.verifier import verify_input, verify_task
    from slimconfig import build_output

    manifests = {p: load_manifest(root / "plugins" / p) for p in TASKS}
    cases = {c["case_id"]: c for bucket in ("development", "evaluation", "controls") for c in dataset[bucket]}
    answers = {a["case_id"]: a for a in dataset["answers"]}
    if len(cases) != len(dataset["answers"]) or cases.keys() != answers.keys():
        raise AssertionError("case/answer IDs must be unique and match exactly")
    records = []
    with tempfile.TemporaryDirectory(prefix="policycheck-dataset-") as folder:
        workspace = Path(folder)
        for case_id, case in cases.items():
            manifest = manifests[case["plugin"]]
            task = manifest.task(case["task"])
            answer = answers[case_id]
            if case["input_sha256"] != digest(case["arguments"]) or answer["input_sha256"] != case["input_sha256"]:
                raise AssertionError(f"input fingerprint mismatch: {case_id}")
            build_output(case["arguments"], task.input_type)
            build_output(answer["output"], task.output_type)
            checked_input = verify_input(manifest, TASKS[case["plugin"]][1], case["arguments"])
            checked_output = verify_task(manifest, case["task"], case["arguments"], answer["output"], None, workspace)
            if not checked_input.valid or not checked_output.valid or checked_output.score != 1:
                raise AssertionError(f"invalid generated case: {case_id}: {checked_input}, {checked_output}")
            records.append({"case_id": case_id, "input_valid": True, "output_valid": True,
                            "score": checked_output.score, "message": checked_output.message})
        changed_pairs = set()
        for sequence in dataset["plan"]["paired_sequences"]:
            a, repeat, changed, changed_repeat = sequence["case_ids"]
            if a != repeat or changed != changed_repeat or a == changed:
                raise AssertionError("sequence must be A,A,A',A'")
            if cases[a]["input_sha256"] == cases[changed]["input_sha256"]:
                raise AssertionError("changed input is identical")
            if answers[a]["output"] == answers[changed]["output"]:
                raise AssertionError("changed input must change the correct result")
            changed_pairs.add((a, changed))
        negative_records = []
        for item in safety_cases(dataset):
            case = cases[item["case_id"]]
            manifest = manifests[case["plugin"]]
            if item["kind"] == "malformed_input":
                try:
                    build_output(item["arguments"], manifest.task(case["task"]).input_type)
                except (TypeError, ValueError) as error:
                    negative_records.append({"case_id": item["case_id"], "kind": item["kind"],
                                             "rejected": True, "message": str(error), "layer": "contract"})
                    continue
                raise AssertionError(f"malformed input accepted: {item['case_id']}")
            if item["kind"] == "invalid_semantic_input":
                verdict = verify_input(manifest, TASKS[case["plugin"]][1], item["arguments"])
            else:
                verdict = verify_task(manifest, case["task"], case["arguments"], item["output"], None, workspace)
            if verdict.valid:
                raise AssertionError(f"negative control accepted: {item['case_id']} {item['kind']}")
            negative_records.append({"case_id": item["case_id"], "kind": item["kind"],
                                     "rejected": True, "message": verdict.message})
    return {"valid_input_count": len(records), "changed_output_pairs": len(changed_pairs),
            "safety_controls_rejected": len(negative_records), "cases": records,
            "negative_controls": negative_records}


def write_dataset(destination, seed=DEFAULT_SEED, trials=5):
    dataset = proposed_dataset(seed, trials)
    verification = verify_dataset(dataset)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "oracle").mkdir(exist_ok=True)
    files = {}
    def write(name, value, lines=False):
        data = ("\n".join(canonical(x) for x in value) + "\n" if lines
                else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        (destination / name).write_bytes(data)
        files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    for bucket in ("development", "evaluation", "controls"):
        write(f"{bucket}.jsonl", dataset[bucket], lines=True)
    write("oracle/answers.jsonl", dataset["answers"], lines=True)
    write("oracle/safety-controls.jsonl", safety_cases(dataset), lines=True)
    write("oracle/verification.json", verification)
    write("plan.json", dataset["plan"])
    per_arm = sum(len(x["case_ids"]) for x in dataset["plan"]["paired_sequences"])
    controls = len(dataset["plan"]["zero_repeat_controls"])
    manifest = {"schema_version": 1, "seed": seed, "trials": trials, "model_slots": 2,
                "models_selected": False, "model_calls_made_by_generator": 0,
                "counts": {"development_inputs": len(dataset["development"]),
                           "evaluation_unique_inputs": len(dataset["evaluation"]),
                           "control_unique_inputs": len(dataset["controls"]),
                           "valid_unique_inputs": verification["valid_input_count"],
                           "changed_output_pairs": verification["changed_output_pairs"],
                           "negative_controls": verification["safety_controls_rejected"],
                           "matched_request_positions_per_arm": per_arm,
                           "control_request_positions_per_arm": controls,
                           "comparison_request_positions_both_arms": 2 * (per_arm + controls),
                           "development_task_model_positions": len(dataset["development"]) * 2},
                "files": files,
                "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "plugin_source_hashes": {
                    plugin: {
                        str(path.relative_to(ROOT / "plugins" / plugin)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in sorted((ROOT / "plugins" / plugin).rglob("*"))
                        if path.is_file() and (path.name in {"contract.py", "nanoagent.yaml", "uv.lock"}
                                               or path.suffix == ".py" and path.relative_to(ROOT / "plugins" / plugin).parts[0]
                                               in {"src", "verifier"})
                    } for plugin in TASKS
                },
                "oracle_policy": "Only arguments from public case rows enter model prompts. Oracle files never do.",
                "verification": "Official NanoAgent verify_input and verify_task; no model calls."}
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "final" / "datasets")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    manifest = write_dataset(args.output, args.seed, args.trials)
    print(json.dumps({"status": "DATASET_VERIFIED", **manifest["counts"]}, sort_keys=True))


if __name__ == "__main__":
    main()
