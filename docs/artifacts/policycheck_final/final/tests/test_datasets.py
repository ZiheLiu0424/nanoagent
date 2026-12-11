"""Offline correctness, leakage and reproducibility checks for final-project data."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("final_build_dataset", ROOT / "final/tools/build_dataset.py")
DATA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DATA)


@pytest.fixture(scope="module")
def dataset():
    return DATA.proposed_dataset()


def all_cases(dataset):
    return [c for split in ("development", "evaluation", "controls") for c in dataset[split]]


def test_generated_cases_pass_official_verifiers_and_reproduce_saved_bytes(tmp_path):
    # Runs real independent verifier helpers; no mocked success and no LLM calls.
    manifest = DATA.write_dataset(tmp_path)
    assert manifest["counts"]["valid_unique_inputs"] == 60
    assert manifest["counts"]["changed_output_pairs"] == 25
    assert manifest["counts"]["negative_controls"] == 15
    assert manifest["counts"]["comparison_request_positions_both_arms"] == 420
    assert manifest["model_calls_made_by_generator"] == 0
    frozen = ROOT / "final/datasets"
    for name, record in manifest["files"].items():
        content = (tmp_path / name).read_bytes()
        assert hashlib.sha256(content).hexdigest() == record["sha256"]
        assert content == (frozen / name).read_bytes()
    assert (tmp_path / "manifest.json").read_bytes() == (frozen / "manifest.json").read_bytes()


def test_same_seed_reproducible_and_different_seed_changes_inputs(dataset):
    assert DATA.canonical(dataset) == DATA.canonical(DATA.proposed_dataset())
    different = DATA.proposed_dataset(seed=238)
    assert {c["input_sha256"] for c in all_cases(dataset)}.isdisjoint(
        {c["input_sha256"] for c in all_cases(different)}
    )


@pytest.mark.parametrize("plugin", list(DATA.TASKS))
def test_three_families_increase_size_and_changed_result(plugin, dataset):
    cases = [c for c in dataset["evaluation"] if c["plugin"] == plugin]
    answers = {a["case_id"]: a["output"] for a in dataset["answers"]}
    assert {c["family"] for c in cases} == set(DATA.FAMILIES)
    lengths = []
    for index, family in enumerate(DATA.FAMILIES):
        before = next(c for c in cases if c["case_id"].endswith(f".{index:02d}.A"))
        after = next(c for c in cases if c["case_id"].endswith(f".{index:02d}.A_changed"))
        assert before["family"] == after["family"] == family
        assert before["arguments"] != after["arguments"]
        assert answers[before["case_id"]] != answers[after["case_id"]]
        lengths.append(len(DATA.canonical(before["arguments"])))
    assert lengths[0] < lengths[1] < lengths[2]


def test_split_disjointness_and_no_answer_leakage(dataset):
    cases = all_cases(dataset)
    assert len(cases) == len({c["case_id"] for c in cases}) == len({c["input_sha256"] for c in cases})
    for case in cases:
        assert set(case) == {"case_id", "split", "plugin", "task", "family", "variant", "input_sha256", "arguments"}
        assert case["input_sha256"] == DATA.digest(case["arguments"])
        # The money input expected_cents is legitimate; only answer fields are excluded.
        assert not {"expected", "output", "verdict", "oracle", "score"}.intersection(case["arguments"])
    assert set(dataset["answers"][0]) == {"case_id", "plugin", "task", "input_sha256", "output"}


def test_matched_plan_includes_warmup_and_isolates_controls(dataset):
    plan = dataset["plan"]
    case_map = {c["case_id"]: c for c in all_cases(dataset)}
    assert len(plan["paired_sequences"]) == 50
    assert len(plan["zero_repeat_controls"]) == 10
    assert plan["model_ids_frozen"] is False
    assert plan["model_slots"] == ["model_1", "model_2"]
    for sequence in plan["paired_sequences"]:
        a, b, c, d = sequence["case_ids"]
        assert a == b and c == d and a != c
        assert sequence["roles"] == ["cold", "exact_repeat", "changed", "changed_repeat"]
        assert all(case_map[k]["split"] == "evaluation" for k in sequence["case_ids"])
        assert set(sequence["arm_order"]) == {"baseline", "modified"}
    for control in plan["zero_repeat_controls"]:
        assert len(control["case_ids"]) == 1
        assert case_map[control["case_ids"][0]]["split"] == "control"


def test_corrupted_oracle_is_rejected_by_real_verifier(dataset):
    corrupted = copy.deepcopy(dataset)
    corrupted["answers"][0]["output"]["resolutions"][0]["terms"]["deductible_cents"] += 1
    with pytest.raises(AssertionError, match="invalid generated case"):
        DATA.verify_dataset(corrupted)


def test_changed_input_with_old_fingerprint_is_rejected(dataset):
    corrupted = copy.deepcopy(dataset)
    corrupted["development"][0]["arguments"]["claims"][0]["event_date"] = "2026-07-01"
    with pytest.raises(AssertionError, match="fingerprint mismatch"):
        DATA.verify_dataset(corrupted)


def test_forged_answer_source_hash_is_rejected(dataset):
    corrupted = copy.deepcopy(dataset)
    corrupted["answers"][0]["input_sha256"] = "0" * 64
    with pytest.raises(AssertionError, match="fingerprint mismatch"):
        DATA.verify_dataset(corrupted)


def test_independent_oracles_match_retained_hand_worked_examples():
    for plugin in DATA.TASKS:
        for path in (ROOT / "artifacts/evidence" / plugin).glob("run-*.json"):
            historical = json.loads(path.read_text())
            assert DATA.ORACLES[plugin](historical["arguments"]) == historical["expected"], path


def test_canonicalization_preserves_semantically_significant_types_and_strings():
    assert DATA.digest({"b": 2, "a": 1}) == DATA.digest({"a": 1, "b": 2})
    assert DATA.digest({"x": True}) != DATA.digest({"x": 1})
    assert DATA.digest({"x": 1.0}) != DATA.digest({"x": 1})
    assert DATA.digest({"x": [1, 2]}) != DATA.digest({"x": [2, 1]})
    assert DATA.digest({"x": "é"}) != DATA.digest({"x": "e\u0301"})
    assert DATA.digest({"x": "note="}) != DATA.digest({"x": "note= "})
    with pytest.raises(ValueError):
        DATA.canonical({"x": float("nan")})


def test_too_few_trials_cannot_silently_drop_fixture_families():
    with pytest.raises(ValueError, match="three trials"):
        DATA.proposed_dataset(trials=2)
