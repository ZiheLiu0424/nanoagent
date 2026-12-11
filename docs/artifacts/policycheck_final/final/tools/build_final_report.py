"""Build the English final PDF only from a complete audited real-run analysis.

This script does not execute experiments, infer missing usage, or modify the
milestone PDF. Call it only after the experiment owner freezes actual evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
from collections import Counter
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
LABELS = {"pc-coverage-timeline": "Coverage timeline", "pc-claim-allocation": "Claim allocation",
          "pc-payment-ledger": "Payment ledger", "pc-evidence-audit": "Evidence audit",
          "pc-recheck-planner": "Recheck planner"}
TASK_INTERPRETATIONS = {
    "pc-coverage-timeline": (
        "In this dataset, A' moves a claim across a policy-version boundary and has a different verified answer. "
        "That date change requires selecting the applicable policy version and effective fields again; only an exact "
        "repeat is eligible for reuse.",
        "The independent verifier still rederives the date-sensitive coverage decision on a hit. Correct missing-coverage "
        "or conflict findings can count as successful outputs. The measured time includes both initial and changed-date "
        "computations as well as provider and orchestration variation."),
    "pc-claim-allocation": (
        "A' increases one allowed amount by one cent, and the dataset audit confirms that the required allocation changes. "
        "The changed request must recompute cent rounding, deductible and coinsurance components, and applicable caps; "
        "an apparently small numerical edit is not treated as the same input.",
        "For verified hits, the skipped work is another agent execution around the allocation tool. The verifier still "
        "checks the arithmetic and conservation of allowed cents. These sequence times include the original and "
        "changed-cent computations, so they describe repeated-input orchestration rather than an arithmetic approximation."),
    "pc-payment-ledger": (
        "A' advances the inclusive as_of cutoff, changing the eligible event set and verified ledger result. The new cutoff "
        "must therefore be recomputed; reusing the earlier balance would omit newly eligible events even when the other "
        "claim and transaction fields are unchanged.",
        "The measured sequence includes execution at both cutoffs and their exact repeats. Independent checking on a hit "
        "still reconstructs included, excluded, duplicate and reversed event sets and verifies the balance. This result "
        "concerns the supplied immutable transaction data; it does not establish safe reuse for an untracked live ledger."),
    "pc-evidence-audit": (
        "A' changes source text while retaining the old quote, and the verified evidence conclusion changes. A safe lookup "
        "must include the source material as well as the quote: the unchanged quote alone cannot justify reusing the "
        "earlier audit outcome.",
        "These times include the new source-text audit and its repeat. A correctly reported mismatch or conflicting source "
        "can be a successful task result when its reason and summary are verified. The efficiency claim therefore concerns "
        "repeated production of the correct structured audit, not a higher rate of approving evidence."),
    "pc-recheck-planner": (
        "A' changes the affected field from payments to policy, producing a different DAG invalidation closure in every "
        "paired fixture. The planner must recompute which nodes rerun and which are reusable instead of carrying the "
        "previous field's closure into the changed request.",
        "The full-sequence times include both changed-field plans. On a hit, the independent verifier still checks the "
        "exact rerun/reuse sets and dependency precedence. Multiple valid topological execution orders are accepted, so "
        "task success does not depend on matching one stored reference ordering."),
}


def number(value, digits=1):
    return "N/A" if value is None else f"{value:,.{digits}f}"


def mean_sd(summary, digits=1):
    if summary["mean"] is None:
        return "N/A"
    suffix = "" if summary["sample_sd"] is None else f" ± {number(summary['sample_sd'], digits)}"
    missing = "" if summary["missing"] == 0 else f" (n={summary['n']}; {summary['missing']} unknown)"
    return number(summary["mean"], digits) + suffix + missing


def known_observation_suffix(summary):
    return f" (n={summary['n']}/{summary['n'] + summary['missing']})" if summary["missing"] else ""


def known_mean(summary, digits=1):
    return number(summary["mean"], digits) + known_observation_suffix(summary)


def known_range(summary, digits=1):
    value = ("N/A" if summary["min"] is None or summary["max"] is None else
             f"{number(summary['min'], digits)} to {number(summary['max'], digits)}")
    return value + known_observation_suffix(summary)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def task_interpretations(group, analysis):
    change, timing = TASK_INTERPRETATIONS[group["plugin"]]
    if group.get("execution_environment", "").startswith("rush_"):
        sensitivity = next((s for s in analysis.get("session_sensitivity", [])
                            if (s["model"], s["plugin"]) == (group["model"], group["plugin"])), None)
        if sensitivity:
            count = sensitivity["sensitivity"]["arms"]["baseline"]["sequences"]
            timing += (" The cross-session pair " + ", ".join(sensitivity["excluded_sequence_ids"])
                       + f" is additionally examined by the n={count} sensitivity analysis; its full latency "
                       "difference is not assigned solely to reuse.")
    if group.get("pairs_with_failed_requests", 0):
        timing += (f" Only {group['fully_successful_pairs']}/5 paired sequences completed every request "
                   "successfully in both arms. Failure-related reductions cannot be interpreted "
                   "as savings at equal correctness.")
    return change, timing


def control_success_note(controls):
    requests = sum(g["arms"][arm]["requests"] for g in controls for arm in ("baseline", "modified"))
    successes = sum(g["arms"][arm]["successes"] for g in controls for arm in ("baseline", "modified"))
    failed_tasks = []
    for group in controls:
        counts = [sum(group["arms"][arm][key] for arm in ("baseline", "modified")) for key in ("successes", "requests")]
        if counts[0] < counts[1]:
            failed_tasks.append(f"{LABELS[group['plugin']]} {counts[0]}/{counts[1]}")
    text = (f"These additional fresh controls produced {successes}/{requests} successfully completed and verified requests. "
            "They are outside the 200 requests in the matched four-request sequences for this model. ")
    if failed_tasks:
        text += "Control tasks with failures: " + "; ".join(failed_tasks) + ". "
    return text


def rush_accounting_note(rush):
    if rush.get("not_requeried") is True:
        previous = rush.get("last_observation", {})
        status = "HTTP " + str(previous["http_status"]) if previous.get("http_status") is not None else "no numerical usage"
        text = ("RUSH was not queried again during this revision. Its last retained observation, at "
                + str(rush.get("last_observation_at", "an unrecorded time")) + ", returned " + status + ". ")
    else:
        status = "HTTP " + str(rush["http_status"]) if rush.get("http_status") is not None else "no numerical usage"
        text = "The RUSH accounting query returned " + status + ". "
    return (text + "Exact cumulative usage and remaining balance are unavailable. The RUSH key's USD 0.50 limit "
            "was confirmed by the user, not independently verified by the retained unavailable accounting response. "
            "Its usage may also include earlier milestone work.")


def reproduction_commands(analysis):
    """Generate commands from selected collections so a new model cannot be silently omitted."""
    primary = [p.get("collection_path", "final/evidence/comparison/model_1-v2") for p in analysis["protocols"]]
    supplemental = sorted({r.get("collection_path", "final/evidence/supplementary/model_2-v2")
                           for r in analysis.get("supplementary_exploration", [])})
    probes = [p.get("collection_path", "final/evidence/comparison/model_2-v2") for p in analysis.get("incomplete_probes", [])]
    analyzer = ["final/.venv/bin/python final/tools/analyze_results.py"]
    for flag, paths in (("comparison-root", primary), ("supplementary-root", supplemental), ("incomplete-probe-root", probes)):
        analyzer += ["  --" + flag + " " + shlex.quote(path) for path in paths]
    make = None
    if 1 <= len(primary) <= 2 and len(supplemental) <= 1 and len(probes) <= 1:
        make = ["make -C final report", "  PRIMARY_RUN=" + shlex.quote(primary[0])]
        if len(primary) == 2:
            make.append("  SECONDARY_RUN=" + shlex.quote(primary[1]))
        if supplemental:
            make.append("  SUPPLEMENTARY_RUN=" + shlex.quote(supplemental[0]))
        if probes:
            make.append("  INCOMPLETE_PROBE=" + shlex.quote(probes[0]))
    return make, analyzer


def check_analysis(analysis):
    if analysis.get("schema") != "policycheck.final-analysis/v1" or analysis.get("complete") is not True:
        raise ValueError("A final PDF requires a complete audited actual-results analysis")
    if not analysis.get("requests") or analysis.get("missing_requests"):
        raise ValueError("No final report may be generated from empty/incomplete evidence")
    if analysis["request_count"] != len(analysis["requests"]):
        raise ValueError("analysis request count mismatch")
    for source in analysis["sources"]:
        path = Path(source["path"])
        path = path if path.is_absolute() else ROOT / path
        if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError(f"evidence changed after analysis: {source['path']}")


def build(analysis_path, metadata_path, output):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (
        Image,
        LongTable,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        TableStyle,
    )

    analysis = read(analysis_path)
    check_analysis(analysis)
    metadata = read(metadata_path)
    if metadata.get("author") != "Zihe Liu" or metadata.get("netids") != ["zl237"]:
        raise ValueError("report author/NetID differs from the confirmed individual project")
    capabilities = read(ROOT / "final/evidence/platform-capabilities.json")
    dataset = read(ROOT / "final/datasets/manifest.json")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="TitleFinal", parent=styles["Title"], fontSize=23, leading=28,
                              textColor=colors.HexColor("#17324D"), spaceAfter=15))
    styles.add(ParagraphStyle(name="Deck", parent=styles["Normal"], fontSize=11, leading=15,
                              textColor=colors.HexColor("#405466"), spaceAfter=12))
    styles.add(ParagraphStyle(name="BodyFinal", parent=styles["BodyText"], fontSize=9.4, leading=13.8, spaceAfter=8))
    styles.add(ParagraphStyle(name="SmallFinal", parent=styles["BodyText"], fontSize=7.5, leading=10, spaceAfter=6))
    styles.add(ParagraphStyle(name="CellFinal", parent=styles["BodyText"], fontSize=7.5, leading=9.5))
    styles.add(ParagraphStyle(name="CodeFinal", parent=styles["BodyText"], fontName="Courier", fontSize=6.8, leading=9,
                              spaceAfter=7, wordWrap="CJK"))
    for name in ("Heading1", "Heading2", "Heading3"):
        styles[name].textColor = colors.HexColor("#17324D")
        styles[name].keepWithNext = True
    story = []
    def p(text, style="BodyFinal"):
        story.append(Paragraph(text, styles[style]))
    def shell_command(lines):
        p("<br/>".join(escape(line + (" " + chr(92) if index < len(lines) - 1 else ""))
                      for index, line in enumerate(lines)), "CodeFinal")
    def h(text, level=1):
        story.append(Paragraph(escape(text), styles[f"Heading{level}"]))
    def table(headers, rows, widths=None):
        values = [[Paragraph(escape(str(c)), styles["CellFinal"]) for c in row] for row in [headers, *rows]]
        t = LongTable(values, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFF5")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FB")]),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 6),
                               ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#A8BCCB")),
                               ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]))
        story.extend([t, Spacer(1, 9)])

    p("PolicyCheck: Verified-Result Reuse<br/>for Repeated Agent Tasks", "TitleFinal")
    p("COMP 480/580 - Final Report", "Deck")
    p("<b>Zihe Liu | NetID: zl237 | Individual project</b>")
    finished = max(r["finished_at"] for r in analysis["requests"])
    local_finished = datetime.fromisoformat(finished.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Chicago"))
    p(f"Experimental evidence through {local_finished.strftime('%B %d, %Y, %I:%M %p %Z')}. "
      "Report deadline: December 15, 2026, 11:59 p.m. CT.", "SmallFinal")
    p("This report evaluates an opt-in, exact-input history layer around the original NanoAgent task runner. "
      "The layer stores only independently verified outputs from five pure, deterministic insurance-domain tasks. "
      "On a repeat, it validates the current input and checks the stored output again before returning it. "
      "Cold and changed requests use the original model-backed task runner.")
    p(f"The completed comparison contains <b>{analysis['request_count']} actual request evaluations</b> across "
      f"{len(analysis['models'])} underlying model(s), with <b>{analysis['success_count']} independently accepted results</b>. "
      "Every four-request sequence includes its initial computation. Results are reported separately by task and model; "
      "the benefit is conditional on exact repeated inputs.")
    token_reductions = [g["paired_percent_reduction"]["total_tokens"]["mean"]
                        for g in analysis["groups"] if g["kind"] == "matched"]
    known_reductions = [value for value in token_reductions if value is not None]
    if known_reductions:
        p("<b>Primary quantitative finding:</b> mean paired token reductions range from "
          f"<b>{number(min(known_reductions))}% to {number(max(known_reductions))}%</b> across the reported "
          "task/model groups, with initial computation included. Section 8 gives each task's numerical "
          "baseline, correctness and timing results, plus the session-boundary sensitivity check.")
    if analysis["failures"]:
        p("<b>Correctness qualification:</b> the completed collection includes failed requests, all retained in the "
          "denominators. Lower token or time totals for a group with failures do not establish an efficiency gain "
          "at equal correctness; the success counts and failure categories must be read alongside each reduction.")
    p("<b>Model-availability limitation.</b> The observed RUSH endpoint advertised only "
      "<b>deepseek/deepseek-v4-flash-0731</b>. Five fresh app explorations were completed before implementing the "
      "improvement. The assignment requests exploration with different models. Later supplementary experiments, "
      "if listed below, use a separate direct-provider environment and occurred after implementation; they do not "
      "retroactively establish a second pre-improvement RUSH app model. No unavailable model is represented as executed.")
    if metadata.get("auxiliary_model_note"):
        p(escape(metadata["auxiliary_model_note"]))
    story.append(PageBreak())

    h("0. Explore and Evaluate the App")
    p("The unmodified RUSH app was run on each of the five selected main tasks. The prompt supplied the task name "
      "and original structured arguments, without an expected answer. The recorded app trace includes an outer "
      "routing agent and the inner task agent; token counts below include both. These observations informed the "
      "scope of the improvement and are separate from the task-runner comparison in Sections 5-8.")
    for model in sorted({r["model"] for r in analysis["task0"]}):
        p(f"<b>Actual model:</b> {escape(model)}")
        values = [r for r in analysis["task0"] if r["model"] == model]
        table(["Task", "Input", "Output", "Cached input", "Outcome", "Latency (s)"],
              [[LABELS[r["plugin"]], number(r["input_tokens"], 0), number(r["output_tokens"], 0),
                number(r["cached_tokens"], 0), "Success" if r["success"] else "Failure", number(r["latency_s"], 3)]
               for r in values], [120, 65, 65, 75, 65, 78])
        for r in values:
            if not r["success"]:
                p(f"Failure - {escape(LABELS[r['plugin']])}: {escape(r['failure_stage'])}; {escape(r['failure_reason'])}")
    p("Cached tokens are provider prompt-cache hits, a subset of input tokens. They are not application history hits. "
      "App latency covers runner execution including the nested task, excluding browser interaction and pre-run network time. "
      "These app latencies are not directly compared with the CLI task-runner latencies, which have a different boundary.")
    p("The app explorations each invoked the requested task and its deterministic compute tool once. They therefore "
      "do not establish redundant validation inside one run. The tested opportunity is repeated requests across runs. "
      f"The endpoint capability snapshot was recorded at {escape(capabilities['checkedAt'])}.")
    supplementary = analysis.get("supplementary_exploration", [])
    if supplementary:
        h("Supplementary baseline exploration after implementation", 2)
        p("The following runs use the unmodified task runner with an additional genuinely executed model. They "
          "are supplementary evidence collected after the improvement was implemented, not pre-improvement "
          "RUSH app observations. Their execution environment and latency boundary differ from the app table; "
          "do not interpret cross-table latency differences as an effect of the history layer.")
        for model, environment in sorted({(r["model"], r["execution_environment"]) for r in supplementary}):
            p(f"<b>Model:</b> {escape(model)}. <b>Execution environment:</b> {escape(environment)}.")
            selected = [r for r in supplementary if (r["model"], r["execution_environment"]) == (model, environment)]
            table(["Task / trial", "Input", "Output", "Cached input", "Outcome", "Latency (s)"],
                  [[f"{LABELS[r['plugin']]} / {r['trial']}", number(r["input_tokens"], 0),
                    number(r["output_tokens"], 0), number(r["cached_tokens"], 0),
                    "Success" if r["success"] else "Failure", number(r["latency_s"], 3)] for r in selected],
                  [120, 65, 65, 75, 65, 78])
            for r in selected:
                if not r["success"]:
                    p(f"Failure - {escape(LABELS[r['plugin']])}: {escape(str(r['failure_stage']))}; "
                      + escape(json.dumps(r["failure_reason"], ensure_ascii=True)))
        p("These outcomes characterize this model/provider/adapter/harness configuration. API empty responses "
          "and missing submissions do not, by themselves, establish a failure of the underlying model's task "
          "reasoning ability. The later interrupted comparison probe is retained separately in Section 8.")

    h("1. Task Selection")
    p("The five tasks exercise different verification structures in a deliberately limited synthetic insurance domain. "
      "Coverage timeline selects effective policy versions and merges nonconflicting endorsements for dated claims; "
      "claim allocation computes integer-cent deductible, coinsurance and insurer-cap components; payment ledger "
      "reconciles payments, exact retransmissions, full reversals and cutoff dates; evidence audit checks exact "
      "key=value source lines and field provenance; recheck planner computes the minimal invalidation closure and a "
      "legal execution order for a dependency DAG.")
    p("All five tasks map complete typed inputs to objectively checkable structured outputs, making them suitable "
      "for evaluating exact-result reuse without relying on an LLM judge. They vary in temporal ambiguity, numerical "
      "boundaries, event identity, textual provenance and graph topology. They do not perform OCR, unrestricted "
      "language interpretation, or real insurance adjudication. The study concerns orchestration overhead around "
      "deterministic tools, not improved general reasoning ability.")

    h("2. Task Validation")
    table(["Task", "Independent validation mechanism"], [
        ["Coverage", "Recomputes Gregorian dates, active intervals, unique base selection, overrides and conflict fields."],
        ["Allocation", "Uses Decimal half-up arithmetic to rederive every component and verify conservation of allowed cents."],
        ["Ledger", "Reconstructs included, excluded, duplicate and reversed event sets independently of the running-sum tool."],
        ["Evidence", "Parses source lines independently, applies exact matching and failure precedence, and recomputes all counts."],
        ["Recheck", "Computes a least fixed point, then checks exact rerun/reuse sets and a valid dependency order."],
    ], [90, 438])
    p("Strict contracts reject malformed types and missing fields before semantic checks. Each verifier validates the "
      "entire output rather than a sample or an LLM's self-report. The NanoAgent verifier helper executes in a fresh "
      "process with restricted imports and disabled network/process launching, and calls the verifier twice to check "
      "determinism. Fresh verifier checks are also applied to all actual outputs during report analysis.")
    p("Historical development evidence contains 282 tests, 19 local MCP runs and 320 rejected output mutations. "
      f"The final dataset adds {dataset['counts']['valid_unique_inputs']} strict-valid unique inputs and "
      f"{dataset['counts']['negative_controls']} malformed-input, invalid-semantic-input and forged-output controls. "
      "All generated answers are checked through the unchanged public verifier interface; the expected-answer files "
      "are excluded from model inputs. Alternative valid topological orders remain acceptable; exact JSON equality "
      "is not used as the general success definition.")
    p("Trust is scoped to these explicit contracts. Complete independent rederivation, hand-calculated examples, "
      "boundary tests and output corruptions reduce implementation risk, but finite tests do not prove the absence "
      "of every possible shared-specification error. Historical validator-design prompts were not preserved verbatim "
      "and are not reconstructed as if they were. Exact final evaluation prompts are preserved in per-request "
      "prompt.json and model-start events; Appendix B includes the retained final validator-review prompt "
      "and the executable evaluation-prompt provenance.")
    h("3. Idea and Hypothesis")
    p("The hypothesis is that an LLM-backed agent spends unnecessary tokens and latency recomputing a pure task when "
      "the complete input and executable task definition are unchanged. We add exact verified-result reuse before "
      "the original task runner. A key includes the task/plugin identity, canonical full input, task-source digest, "
      "model identity, model settings, and harness identity. JSON object keys are canonicalized; array order, strict "
      "types and exact Unicode strings are preserved.")
    p("For the declared A, A, A', A' workload, the first and changed request must run normally, while the two exact "
      "repeats may reuse a previous successful output. A candidate hit still passes current input validation and a "
      "fresh independent output verifier. We predict lower total model tokens and lower sequence latency without "
      "reduced success. Novel inputs may incur lookup overhead; the separate zero-repeat control measures that cost. "
      "This hypothesis is conditional on exact repetition and deterministic tasks, not a claim about every workload.")

    h("4. Dataset Design and Variation")
    p("The generator uses seed 237 and separates development, evaluation and control input hashes. Each task has "
      "small, medium and large fixture families. Five trials rotate small, medium, large, small, medium with distinct "
      "identifiers and seeded values. Each trial supplies two related inputs A and A'; the verifier-checked correct "
      "output is required to differ, preventing a nominal change that leaves the result unchanged. Expected answers "
      "reside only in the offline oracle directory and are not loaded by the model runner.")
    table(["Task", "Structural variation", "A to A' perturbation"], [
        ["Coverage", "1/2/4 policies; version transitions, conflicts, overlaps and missing coverage", "Move a claim across the version boundary"],
        ["Allocation", "1/2/4 claims and 1/3/6 lines; health/auto, rounding and caps", "Increase one allowed amount by one cent"],
        ["Ledger", "1/2/4 claims; retransmissions, reversals and distinct equal payments", "Advance the inclusive cutoff"],
        ["Evidence", "1/2/3 documents; Unicode, conflicting source values and absent pages", "Change the source while retaining the old quote"],
        ["Recheck", "3-node chain, 6-node diamond and 10-node branching/disconnected DAG", "Change the affected field from payments to policy"],
    ], [70, 265, 193])
    p("The small dataset is sufficient to test the mechanical claim that exact repeated requests can avoid new model "
      "calls while changed inputs invalidate reuse. It is not a representative sample of real insurance workloads. "
      "The repeat fraction is explicit at 50%; cold, exact-repeat, changed and changed-repeat requests are also "
      "reported separately. Malformed-input and forged-output tests are safety checks and do not inflate model "
      "success denominators.")

    h("5. Baseline and Fair Comparisons")
    p("The baseline is the original NanoAgent main-task runner, with measurement and declared limits but without "
      "result-history reuse. Both arms call the same NanoAgent run_task implementation on a miss, with the same "
      "task prompts, tool schemas, inputs, model and settings within its declared collection. The modified arm adds the history lookup and validation "
      "path. Neither arm uses a tool-only -local task, an expected answer, or a replacement mock as its baseline.")
    p('Baseline source: <link href="https://github.com/RUSH-LAB/nanoagent">RUSH-LAB/nanoagent</link>. '
      "The report's source manifest retains the exact installed runtime version and selected implementation hashes "
      "for each experiment. This matters because the historical milestone checkout and the installed final runtime "
      "are different snapshots.")
    p('The audited upstream reference is <link href="https://github.com/RUSH-LAB/nanoagent/tree/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent">'
      'commit 189454718dad10404b92147b52dc07b3e6a8e598, nanoagent subdirectory</link>; '
      "nine selected runtime files match the experimental complete runtime byte-for-byte.", "SmallFinal")
    for protocol in analysis["protocols"]:
        p(f"<b>Comparison model:</b> {escape(protocol['model'])}; "
          f"<b>environment:</b> {escape(protocol.get('execution_environment', 'not_recorded'))}; "
          f"installed NanoAgent {escape(str(protocol['original_harness']['version']))}; "
          f"runtime digest {escape(protocol['original_harness']['selected_source_sha256'][:16])}...", "SmallFinal")
        profile = protocol.get("prompt_profile")
        if profile:
            p("<b>Shared compatibility baseline:</b> this collection applies " + escape(profile["id"]) + " to both "
              "baseline and modified arms. The appended instruction asks the agent to include every required "
              "property, including null values, correct rejected calls, submit the complete structured result, "
              "and finish with Done. after acceptance. This is a prospective protocol change after diagnosing the "
              "old incomplete attempt. It differs from the original RUSH prompt protocol; the comparison isolates "
              "history reuse within this shared compatibility configuration, not prompt adaptation itself.")
        table(["Setting", "Fixed value"], [[k, str(v)] for k, v in protocol["settings"].items()], [250, 278])
    recovery = analysis.get("compatibility_recovery")
    if recovery:
        p(f"A separate compatibility pilot completed {len(recovery['pilot'])} tasks, with "
          f"{recovery['pilot_successes']} verified successes and {recovery['pilot_model_calls']} actual calls before "
          "the new collection was frozen. Its success did not guarantee success on the formal dataset. Pilot runs "
          "are outside the matched comparison and are not a second pre-improvement Task 0 model. The former "
          "32-position attempt remains an independent historical compatibility probe with its original results.")
    p("Each sequence starts with an empty per-trial/per-model history. Arm order is counterbalanced across trials; "
      "runs are sequential. Sequence totals include warm-up, retained completed-position failures, lookup, revalidation and storage. "
      "The same provider may cache prompts independently, so provider cached tokens are retained as a distinct "
      "measurement. No dollar costs are inferred from static token prices.")
    p("Every baseline/modified contrast stays within one underlying model and one execution environment. "
      "RUSH terminal and local direct-provider results are not pooled, and no cross-environment latency comparison "
      "is used to attribute an improvement. Any additional environment is a separately labeled robustness check, "
      "not a replacement for an unavailable RUSH app model.")
    p("Fixed conditions mean the same frozen task inputs, NanoAgent implementation, model identifier, model "
      "settings, declared prompt profile and four experiment source files within each collection. The compatibility "
      "recovery also uses the same bounded budget-observation reread policy in both arms; it adds no paid model-request "
      "retries. These conditions do not establish identical network/provider state "
      "throughout the study or byte-identical transitive dependencies across every restored VM session.")
    p("Execution provenance limits the timing interpretation: coverage t2 crosses a session boundary, "
      "and later VM restorations do not establish identical historical dependency imports. The primary "
      "five-trial results remain intact; Section 8 adds the documented four-trial sensitivity check. "
      "Appendix E preserves interruption overhead, recovery records, measurement boundaries and accounting.")

    h("6. Harness Modifications")
    p("The implementation adds a bounded VerifiedHistory module plus a comparison controller selecting baseline "
      "or modified behavior. Reuse is explicitly restricted to the five audited pure main tasks. Cache writes are "
      "atomic, entries include their full identity, and only complete results with a fresh valid verdict are stored. "
      "Missing, corrupt, oversized, identity-mismatched or verifier-rejected entries become observable misses. "
      "Unexpected verifier exceptions propagate instead of being relabeled successful rejection.")
    p("On a hit, the controller does not construct a model object or dispatch a provider request. It records the "
      "actual output, the new verifier verdict, zero dispatched model calls, lookup/verification timing and the full "
      "request identity. On a miss, it invokes the original runner and records the real model calls and task events. "
      "The disabled path remains the measured unmodified task execution. This is an explicit wrapper change; the "
      "five published plugin implementations and verifiers remain unchanged.")
    p("A source or configuration change creates a different identity. Cached results cannot be shared across models "
      "or trials. The implementation rejects unsafe cache-file shapes and preserves JSON types and exact strings. "
      "Its scope excludes tasks whose answer depends on untracked workspace files or live external state.")

    h("7. Evaluation Metrics")
    p("The three primary metrics are total provider input-plus-output tokens per complete four-request sequence, "
      "sequence wall time, and independent-verifier success rate. These jointly capture resource use, user-visible "
      "delay and correctness. Provider cached tokens and reasoning tokens are subsets, not additional tokens. "
      "A usage field missing from any call remains unknown; known partial sums are not substituted for full totals.")
    p("Wall time includes the declared direct-provider admission boundary. The separate model_time_s diagnostic "
      "starts after admission and excludes GET /key time; individual admission durations are retained in "
      "measurement.admission.checked events. These diagnostics do not replace full-sequence wall time.")
    p("For each task/model/arm, five paired trials yield means, sample standard deviations and ranges. These are "
      "descriptive estimates, not confidence intervals or significance tests. Model sampling, provider routing, "
      "network delay, prompt caching and process startup can affect results even at temperature zero. Matching "
      "inputs/settings, alternating arm order and retaining all failures reduce avoidable confounding. The single "
      "fresh control per task/model/arm diagnoses cold overhead but has no repeated-trial uncertainty estimate.")
    if metadata.get("session_recovery_notes"):
        p("A later VM reconstruction introduces an additional dependency-provenance limitation: old metadata "
          "enumerated multiple versions for some packages without retaining effective import paths. Selecting "
          "versions from that enumeration and passing a new preflight does not retrospectively prove byte "
          "equality of the old and restored dependency environments.")
    p("The fixture families rotate across the five trials, so their standard deviation combines input-size/structure "
      "variation with runtime variability; it is not an isolated estimate of stochastic variation for one identical "
      "input. Pairing ensures that each baseline/modified comparison uses the same fixture. Additional repeated "
      "identical-fixture trials would be needed for a stronger stability claim.")

    h("8. Experimental Results")
    p("Each use case below reports its actual full-sequence measurements and the input change that tests invalidation. "
      "Positive paired reductions denote lower use or latency; negative values denote regressions. The cold controls "
      "and reported variability remain relevant to interpretation of any timing difference.")
    for figure_index, model in enumerate(analysis["models"], 1):
        h(model, 2)
        p("Execution environment: " + escape(analysis.get("environments", {}).get(model, "not_recorded")), "SmallFinal")
        groups = [g for g in analysis["groups"] if g["model"] == model and g["kind"] == "matched"]
        groups.sort(key=lambda g: list(LABELS).index(g["plugin"]))
        figure = next((Path(f) for f in analysis["figures"] if f.endswith(".png")
                       and hashlib.sha256(model.encode()).hexdigest()[:8] in f), None)
        if figure is None or not figure.exists():
            raise ValueError("the final report requires a real-data main plot")
        image_width, image_height = ImageReader(str(figure)).getSize()
        story.append(Image(str(figure), width=528, height=528 * image_height / image_width))
        p(f"Figure {figure_index}. Complete four-request sequence totals, including initial computation and all primary-position failures. "
          "Bars are means and error bars are sample standard deviations across five trials per task and arm. "
          "The repeat workload is 50%; these are not cold-only speedups.", "SmallFinal")
        if any(g["arms"][arm]["successes"] != g["arms"][arm]["requests"] for g in groups for arm in ("baseline", "modified")):
            p("This model's totals include failed requests. Shorter or cheaper failed executions can reduce the "
              "bars without accomplishing the task; these plots alone do not establish an efficiency benefit at "
              "matched correctness. The next table reports every success denominator.", "SmallFinal")
        if any(s["model"] == model for s in analysis.get("session_sensitivity", [])):
            p("The primary coverage bars retain the cross-session trial. The separate sensitivity table below "
              "removes that pair without replacing these primary bars.", "SmallFinal")
        table(["Task", "Baseline tokens", "Reuse tokens", "Baseline seconds", "Reuse seconds"],
              [[LABELS[g["plugin"]], mean_sd(g["arms"]["baseline"]["metrics"]["total_tokens"], 0),
                mean_sd(g["arms"]["modified"]["metrics"]["total_tokens"], 0),
                mean_sd(g["arms"]["baseline"]["metrics"]["wall_s"], 2),
                mean_sd(g["arms"]["modified"]["metrics"]["wall_s"], 2)] for g in groups], [88, 110, 110, 110, 110])
        table(["Task", "Baseline success", "Reuse success", "Actual reuse hits", "Paired token reduction", "Paired time reduction"],
              [[LABELS[g["plugin"]], f"{g['arms']['baseline']['successes']}/{g['arms']['baseline']['requests']}",
                f"{g['arms']['modified']['successes']}/{g['arms']['modified']['requests']}",
                g["arms"]["modified"]["history_hits"],
                mean_sd(g["paired_percent_reduction"]["total_tokens"], 1) + "%",
                mean_sd(g["paired_percent_reduction"]["wall_s"], 1) + "%"] for g in groups], [88, 75, 75, 75, 108, 107])
        for g in groups:
            a, b = g["arms"]["baseline"], g["arms"]["modified"]
            change_interpretation, timing_interpretation = task_interpretations(g, analysis)
            h(LABELS[g["plugin"]], 3)
            p(f"Across the five {escape(LABELS[g['plugin']].lower())} sequences, baseline token use was "
              f"{escape(mean_sd(a['metrics']['total_tokens'], 0))} per sequence, compared with "
              f"{escape(mean_sd(b['metrics']['total_tokens'], 0))} with verified-result reuse. "
              f"Mean paired token reduction was {number(g['paired_percent_reduction']['total_tokens']['mean'])}%. "
              f"Baseline and modified success were {a['successes']}/{a['requests']} and "
              f"{b['successes']}/{b['requests']}; the modified arm recorded {b['history_hits']} verified hits. "
              + escape(change_interpretation))
            p(f"Measured sequence latency was {escape(mean_sd(a['metrics']['wall_s'], 2))} seconds in the baseline "
              f"and {escape(mean_sd(b['metrics']['wall_s'], 2))} seconds with reuse. "
              f"The mean paired latency reduction was {number(g['paired_percent_reduction']['wall_s']['mean'])}%. "
              + escape(timing_interpretation))
        controls = [g for g in analysis["groups"] if g["model"] == model and g["kind"] == "zero_repeat"]
        h("Fresh-request controls", 3)
        table(["Task", "Baseline success", "Reuse success"],
              [[LABELS[g["plugin"]], f"{g['arms']['baseline']['successes']}/{g['arms']['baseline']['requests']}",
                f"{g['arms']['modified']['successes']}/{g['arms']['modified']['requests']}"] for g in controls], [248, 140, 140])
        table(["Task", "Baseline tokens", "Reuse tokens", "Baseline seconds", "Reuse seconds"],
              [[LABELS[g["plugin"]], number(g["arms"]["baseline"]["metrics"]["total_tokens"]["mean"], 0),
                number(g["arms"]["modified"]["metrics"]["total_tokens"]["mean"], 0),
                number(g["arms"]["baseline"]["metrics"]["wall_s"]["mean"], 2),
                number(g["arms"]["modified"]["metrics"]["wall_s"]["mean"], 2)] for g in controls], [88, 110, 110, 110, 110])
        p(escape(control_success_note(controls)) + "Each control has n=1 per arm and a new empty cache. "
          "No application reuse is expected; these observations "
          "expose cold-path overhead and model/runtime variation, not a statistical estimate of the overhead.", "SmallFinal")
    for sensitivity in analysis.get("session_sensitivity", []):
        h("Session-boundary sensitivity: " + LABELS[sensitivity["plugin"]], 2)
        p("Primary results retain all five matched trials. This supplementary analysis excludes "
          + escape(", ".join(sensitivity["excluded_sequence_ids"]))
          + ", whose two arms straddle the interrupted RUSH session. The remaining four pairs use the same "
          "full-sequence definitions. The exclusion is motivated by the independently recorded session "
          "interruption, not by choosing favorable measured outcomes.")
        table(["Analysis", "n / arm", "Baseline seconds", "Reuse seconds", "Paired time reduction", "Paired token reduction"],
              [["Primary" if name == "primary" else "Exclude session-crossing pair",
                sensitivity[name]["arms"]["baseline"]["sequences"],
                mean_sd(sensitivity[name]["arms"]["baseline"]["metrics"]["wall_s"], 2),
                mean_sd(sensitivity[name]["arms"]["modified"]["metrics"]["wall_s"], 2),
                mean_sd(sensitivity[name]["paired_percent_reduction"]["wall_s"], 1) + "%",
                mean_sd(sensitivity[name]["paired_percent_reduction"]["total_tokens"], 1) + "%"]
               for name in ("primary", "sensitivity")], [105, 45, 90, 90, 99, 99])
        p("Values are means plus/minus sample SD where available. Paired reductions are computed within "
          "each full A,A,A',A' sequence; this is not a comparison of only hit latency. Session and provider "
          "variation remain possible even after the identified pair is removed, so the observed wall-time "
          "reduction is not a precise causal estimate of caching alone.")

    for probe in analysis.get("incomplete_probes", []):
        h("Earlier incomplete collection: compatibility probe", 2)
        p(f"{escape(probe['model'])} completed {probe['observed']} of {probe['planned']} planned positions "
          f"({probe['unexecuted']} unexecuted), with {probe['model_calls']} actual calls, "
          f"{probe['successes']} successfully completed and verified requests and {probe['history_hits']} verified history hits. "
          "It is excluded from the primary efficacy estimates. The observed failure stages are:")
        table(["Failure stage", "Observed positions"],
              [[stage, count] for stage, count in sorted(probe["failure_stages"].items())], [350, 178])
        p("The final stop was a local admission-guard interruption, not demonstrated dollar-limit exhaustion. "
          "Empty provider responses and missing submissions characterize this combined provider/adapter/harness "
          "path; they do not isolate the model's intrinsic task ability. With no successful stored results or "
          "hits, differences between its arms cannot establish caching benefit. Appendix F retains task/arm "
          "counts, recorded error messages, missing-usage details and the earlier ledger observation.")
        diagnosis = probe.get("submission_diagnosis")
        if diagnosis:
            p(f"Offline diagnosis found {diagnosis['posthoc_valid_accepted_submissions']} accepted submit-tool outputs "
              "that pass a fresh independent verifier. Their original executions nevertheless failed on a later "
              "provider request before task completion and final verdict creation. They are not retrospectively "
              "counted as completed requests, cached successes or formal comparison results.")

    h("Failures and incomplete measurements in the primary comparison", 2)
    if analysis["failures"]:
        counts = Counter((f["model"], f["plugin"], f["arm"], f["failure_stage"], json.dumps(f["failure"], ensure_ascii=True))
                         for f in analysis["failures"])
        for model in sorted({key[0] for key in counts}):
            p("Model: " + escape(model), "SmallFinal")
            table(["Task / arm", "Stage", "Reason", "Count"],
                  [[f"{LABELS[key[1]]} / {key[2]}", key[3], key[4], count]
                   for key, count in sorted(counts.items()) if key[0] == model], [120, 85, 278, 45])
        p("All individual failed positions, their original stage and error, and unknown usage fields remain "
          "in the request CSV and raw evidence. This table groups identical errors only for readability.", "SmallFinal")
    else:
        p("No comparison request ended in a recorded execution or verifier failure. This statement applies only "
          "to the completed request collection and does not claim that all possible inputs or environments succeed.")
    unknown = sum(any(v["value"] is None for v in r["usage"].values()) for r in analysis["requests"])
    p(f"{unknown} request records contain at least one unavailable provider usage field. Unknown fields remain "
      "N/A in the exported tables; they are never converted into zero. Separate setup or pilot failures, if any, "
      "are retained outside the primary matched denominator and disclosed in Appendix E.")
    h("9. Conclusion")
    reduction = [g["paired_percent_reduction"]["total_tokens"]["mean"] for g in analysis["groups"] if g["kind"] == "matched"]
    observed_positive = all(x is not None and x > 0 for x in reduction)
    p(("The observed paired comparisons show reduced model-token consumption for each tested task/model group "
       if observed_positive else "The paired comparisons quantify where verified-result reuse helps and where it does not ")
      + "under an explicitly 50%-repeat workload. Rechecking cached outputs preserves the independent correctness "
      "criterion while avoiding new model calls on eligible repeats; warm-up, changed inputs and cold controls remain "
      "visible in the measurements. "
      + ("Groups with failed requests do not establish an efficiency gain at equal task success, even when token totals "
         "fall; the failure-free RUSH results and the compatibility-adjusted direct-provider results have distinct "
         "evidentiary limits. " if analysis["failures"] else "")
      + "These results support only a scoped systems optimization for repeated pure tasks, "
      "not general gains on novel inputs or stateful tools. The limited model availability, five trials, small synthetic "
      "fixture families, infrastructure interruption and provider/network variation constrain generalization. Broader models, observed real-world "
      "repeat rates and repeated cold controls are the next validation steps.")

    story.append(PageBreak())
    h("Appendix A. Reproducibility and Delivery")
    p("All team members: <b>Zihe Liu, zl237</b>. The report PDF is the Canvas submission artifact. Code uses the "
      "repository contribution workflow; code-delivery status below is separate from Canvas upload status.")
    p("The report PDF is a local deliverable intended for Canvas. The public release is the separate "
      "code/evidence ZIP, including the PDF-generation code; this report does not claim that the finished "
      "PDF itself is publicly hosted.")
    for name, url in (("Code repository", metadata.get("code_repository_url")), ("Upstream pull request", metadata.get("pull_request_url"))):
        p(f"<b>{name}:</b> " + (f'<link href="{escape(url)}">{escape(url)}</link>' if url else "Not yet confirmed at report generation."))
    p("<b>PR status:</b> " + escape(metadata.get("pull_request_status", "Not confirmed at report generation.")))
    p("<b>PR scope:</b> " + escape(metadata.get("pull_request_scope", "Scope not confirmed at report generation.")))
    reproduction_url = metadata.get("reproduction_url")
    p("<b>Complete reproduction bundle:</b> " + (f'<link href="{escape(reproduction_url)}">{escape(reproduction_url)}</link>'
      if reproduction_url else "Release/upload link not yet confirmed at report generation."))
    p("<b>Bundle status:</b> " + escape(metadata.get("reproduction_status", "Not confirmed at report generation.")))
    p("<b>Canvas submission:</b> " + escape(metadata.get("canvas_status", "Not performed by this report generator.")))
    p("The five unchanged plugin repositories are:")
    for plugin in LABELS:
        url = "https://github.com/ZiheLiu0424/" + plugin
        p(f'<link href="{url}">{url}</link>', "SmallFinal")
    p("The full reproduction bundle is separate from the upstream core-harness PR. Its intended contents are "
      "the dataset generator, isolated oracle files, request-level real evidence, analysis program, main-plot "
      "generator, PDF builder, Makefile and installation instructions. Its delivery is established only by the "
      "bundle receipt above, not by PR 62. Reproduction requires the documented runtime and "
      "an authorized model gateway for new model calls. Analysis and figure regeneration are offline. "
      "The five milestone plugins remain version 0.1.0; earlier single-model results are historical and are not pooled "
      "with final trials.")
    p("Complete report reproduction commands from the delivered project root. Every selected completed collection "
      "and the retained supplementary/probe collections are required; compatibility support evidence is audited "
      "automatically when that protocol is selected.", "SmallFinal")
    p("Run each block as one shell command; the backslashes continue onto the following line.", "SmallFinal")
    make_command, analyzer_command = reproduction_commands(analysis)
    if make_command:
        shell_command(make_command)
    p("Equivalent offline analysis and standalone main-plot command:", "SmallFinal")
    shell_command(analyzer_command)
    shell_command(["final/.venv/bin/python final/tools/build_final_report.py"])
    p("The default interruption archive is also audited. Rebuilding with only the primary comparison "
      "argument would omit the later baseline exploration and interrupted second-model probe, and would "
      "not reproduce this complete report.", "SmallFinal")

    h("Appendix B. Prompt and Raw-Evidence Provenance")
    for item in metadata.get("recorded_validator_review_prompts", []):
        p("<b>Retained final validator-review prompt</b> (exact JSON string; Unicode escapes preserve the original text):")
        p(escape(json.dumps(item["text"], ensure_ascii=True)), "CodeFinal")
        if item.get("translation"):
            p("English translation: " + escape(item["translation"]))
        p(f"Provenance: {escape(item['source'])}", "SmallFinal")

    p("No prompt contains a precomputed expected answer. For uncached requests, prompt.json stores the actual "
      "NanoAgent task system and user prompts, including any declared shared compatibility suffix; events.jsonl stores actual model-start messages/tool schemas, "
      "model completion usage and actual task outputs. For history hits, hit-verification.json stores the fresh "
      "deterministic verdict and model-calls.json is empty. Request source hashes in the analysis are checked again "
      "before the PDF is generated.")
    for protocol in analysis["protocols"]:
        profile = protocol.get("prompt_profile")
        if profile:
            p("<b>Exact compatibility suffix, shared by baseline and modified:</b> " + escape(profile["id"]))
            p(escape(json.dumps(profile["suffix"], ensure_ascii=True)), "CodeFinal")
            p("Collection: " + escape(protocol["collection_path"]) + "; SHA-256 of suffix: " + escape(profile["sha256"])
              + ". Every recorded uncached model-start event is checked against the original task prompt plus this "
              "suffix. Cache hits still carry the same profile identity and dispatch no model.", "SmallFinal")
    selected = []
    for plugin in LABELS:
        r = next((r for r in analysis["requests"] if r["plugin"] == plugin and r["arm"] == "baseline"
                  and r["request_role"] == "cold"), None)
        if r:
            source = ROOT / r["evidence_path"]
            prompt = source.parent / "prompt.json"
            if prompt.exists():
                selected.append((plugin, prompt))
    for plugin, prompt in selected:
        h(LABELS[plugin] + " - exact retained evaluation prompt", 3)
        values = read(prompt)
        # Escaped ASCII displays the exact JSON string contents without font-dependent Unicode loss.
        for key in ("system", "user"):
            text = json.dumps(values[key], ensure_ascii=True)
            p(f"<b>{key}</b>", "SmallFinal")
            p(escape(text), "CodeFinal")
        p("Source: " + escape(str(prompt.relative_to(ROOT))) + "<br/>SHA-256: "
          + hashlib.sha256(prompt.read_bytes()).hexdigest(), "SmallFinal")

    h("Appendix C. Integrity and Metric Ranges")
    p("Dataset manifest SHA-256: " + hashlib.sha256((ROOT / "final/datasets/manifest.json").read_bytes()).hexdigest(), "SmallFinal")
    p("Audited analysis SHA-256: " + hashlib.sha256(analysis_path.read_bytes()).hexdigest(), "SmallFinal")
    p("Ranges use only observations with complete, known measurements for that metric, including unsuccessful "
      "executions when their measurements are available. A full-sequence token total is unknown if any request "
      "within it lacks total usage. Where values are missing, n=k/5 identifies the known sequence observations; "
      "N/A means none are known. Unknown measurements are not replaced by zero.")
    for model in analysis["models"]:
        p("Model: " + escape(model), "SmallFinal")
        rows = []
        for g in analysis["groups"]:
            if g["model"] != model or g["kind"] != "matched":
                continue
            for arm in ("baseline", "modified"):
                metrics = g["arms"][arm]["metrics"]
                rows.append([LABELS[g["plugin"]], arm,
                             known_range(metrics["total_tokens"], 0), known_range(metrics["wall_s"], 2)])
        table(["Task", "Arm", "Token range", "Seconds range"], rows, [120, 85, 160, 163])

    h("Appendix D. Request-Type Diagnostics")
    p("Matched-request diagnostics retain all five positions of each role across trials. Cold and changed requests "
      "show the miss path, while repeats expose reuse. Latency means and success denominators include all five "
      "requests per role, including unsuccessful attempts. Token means use only requests with known total usage. "
      "For missing token measurements, n=k/5 states the known count; N/A indicates no known values. A zero mean "
      "with n below 5 describes only the known subset and does not assign zero to the remaining requests. These "
      "role means are diagnostic; the primary comparison remains the complete sequence including warm-up.")
    for model in analysis["models"]:
        p("Model: " + escape(model), "SmallFinal")
        rows = []
        for plugin in LABELS:
            for role in ("cold", "exact_repeat", "changed", "changed_repeat"):
                pair = {r["arm"]: r for r in analysis["request_roles"]
                        if r["model"] == model and r["plugin"] == plugin and r["role"] == role}
                if set(pair) != {"baseline", "modified"}:
                    raise ValueError("missing request-role diagnostics")
                a, b = pair["baseline"], pair["modified"]
                rows.append([LABELS[plugin], role.replace("_", " "), known_mean(a["total_tokens"], 0),
                             known_mean(b["total_tokens"], 0), known_mean(a["wall_s"], 2),
                             known_mean(b["wall_s"], 2), f"{a['successes']}/{a['n']}; {b['successes']}/{b['n']}"])
        table(["Task", "Role", "Base tokens", "Reuse tokens", "Base s", "Reuse s", "Success B;R"],
              rows, [92, 92, 75, 75, 58, 58, 78])

    h("Appendix E. Execution Provenance and Accounting")
    p("The details below preserve operational failures and recovery boundaries without changing the primary "
      "one-result-per-planned-position denominator. They are separate from the task-level performance findings.")
    h("Runtime provenance", 2)
    for note in metadata.get("runtime_preflight_notes", []):
        p(escape(note), "SmallFinal")
    h("Direct-provider measurement boundary", 2)
    p("For the direct-provider environment, a GET /key budget-admission check runs before every actual model "
      "dispatch in both arms. Its network cost is inside request wall time. A verified history hit dispatches "
      "no model and therefore performs no admission request. Saved wall time in that environment includes "
      "avoided budget-check overhead as well as avoided model inference; it cannot all be attributed to "
      "generation time.")
    if analysis.get("infrastructure_interruptions"):
        h("Interrupted session and resumed request", 3)
        for interruption in analysis["infrastructure_interruptions"]:
            p(f"An infrastructure interruption affected {escape(interruption['sequence_id'])}, "
              f"{escape(interruption['arm'])} request {interruption['request_index']}. "
              + escape(interruption["reason"]) + ". " + escape(interruption["cause_qualification"]))
            p("The incomplete attempt was archived separately. Previously completed request records were "
              "preserved, and only the unfinished planned position was retried in a new authenticated session "
              "using the same frozen input, model, settings and runtime identities. The primary collection "
              "therefore counts one completed result per planned position, while retaining this extra attempt "
              "as infrastructure overhead rather than pretending the interruption did not occur.")
            known = interruption["usage"]
            p(f"The interrupted trace records {interruption['started_model_calls']} model-call starts and "
              f"{interruption['finished_model_calls']} finishes. Returned usage establishes at least "
              f"{number(known['prompt_tokens']['known_sum'], 0)} input and "
              f"{number(known['completion_tokens']['known_sum'], 0)} output tokens "
              f"({number(known['total_tokens']['known_sum'], 0)} total). "
              "The unfinished call's usage, full-attempt latency and exact charge are unknown. These extra "
              f"started calls are outside the primary {analysis['request_count']} positions; their missing usage is never filled with "
              "zero, and primary token totals are not claimed as the total cost of conducting the study.")
        p("Coverage trial t2 spans the session boundary: its baseline ran in the old session and its modified "
          "arm in the resumed session. Model/provider/network conditions can change between sessions. "
          "Its latency difference cannot be attributed entirely to result reuse. Section 8 retains the primary "
          "five-trial result and adds a four-trial sensitivity analysis excluding that pair; neither result "
          "erases the archived interruption.")
    if metadata.get("session_recovery_notes"):
        h("Later session boundary and bounded dependency reconstruction", 3)
        for note in metadata["session_recovery_notes"]:
            p(escape(note))
        p("Later planned session changes occur at complete paired-sequence boundaries. Apart from the "
          "explicitly identified coverage t2 pair, both arms of a pair remain in the same session. This limits "
          "within-pair session confounding but cannot prove that conditions across all trials or tasks were "
          "identical. The original five-trial inputs and ordering are retained.")

    h("Setup and instrumentation pilots", 2)
    for note in metadata.get("pilot_failure_notes", []):
        p(escape(note))

    accounting = analysis.get("accounting_observation")
    if accounting:
        h("Separate as-of account observations", 2)
        p("The selected " + escape(accounting["observation_stage"]) + " accounting observation was recorded at "
          + escape(accounting["checked_at"]) + ". It is separate from the earlier probe ledger and takes "
          "precedence for the most recent retained cumulative account figures. A final snapshot is preferred "
          "when present; otherwise the retained midpoint snapshot is used.")
        direct, rush = accounting.get("direct", {}), accounting.get("rush", {})
        table(["Account", "Cumulative usage (USD)", "Limit (USD)", "Remaining (USD)"],
              [["Direct OpenRouter", number(direct.get("usage"), 8), number(direct.get("limit"), 2),
                number(direct.get("remaining"), 8)],
               ["RUSH", number(rush.get("usage"), 8), number(rush.get("limit"), 2),
                number(rush.get("remaining"), 8)]], [110, 150, 110, 158])
        if rush.get("usage") is None:
            p(escape(rush_accounting_note(rush)))
        p("These are cumulative observations at their stated time, not a settled invoice. No phase delta, earlier "
          "probe/exploration reading, or inferred token price is added to these values. Provider accounting may "
          "update after a run; unknown RUSH amounts remain unknown, and no exact combined study charge is "
          "claimed without complete account evidence.")

    h("Appendix F. Interrupted Second-Model Probe Details")
    for probe in analysis.get("incomplete_probes", []):
        h("Supplementary reliability and compatibility probe (incomplete)", 2)
        p(f"<b>Model:</b> {escape(probe['model'])}; <b>environment:</b> {escape(probe['execution_environment'])}. "
          f"This earlier protocol planned {probe['planned']} request positions. "
          f"Only {probe['observed']} positions were executed and preserved; {probe['unexecuted']} were not executed. "
          "This interrupted collection is distinct from any later completed compatibility collection and is excluded from the "
          "primary five-trial figures, efficacy estimates and completeness condition. The per-request CSV retains "
          "every observed failure, rather than deleting the unsuccessful collection.")
        table(["Task", "Planned", "Observed", "Unexecuted", "Successes", "Calls"],
              [[LABELS[r["plugin"]], r["planned"], r["observed"], r["unexecuted"], r["successes"], r["model_calls"]]
               for r in probe["tasks"]], [168, 65, 65, 85, 70, 75])
        table(["Arm", "Observed", "Successes", "History hits", "Actual calls"],
              [[r["arm"], r["observed"], r["successes"], r["history_hits"], r["model_calls"]]
               for r in probe["arms"]], [148, 90, 90, 100, 100])
        table(["Observed failure stage", "Type and recorded message", "Positions"],
              [[r["stage"], r["type"] + ": " + r["message"], r["count"]] for r in probe["failure_reasons"]],
              [115, 343, 70])
        p(f"The probe contains {probe['model_calls']} actual model calls, {probe['successes']} successfully completed "
          f"and verified requests and {probe['history_hits']} verified history hits. "
          f"{probe['calls_without_complete_token_usage']} calls lack complete token usage, which remains unknown. "
          "Differences in calls between its two arms cannot demonstrate a caching benefit in the absence of "
          "successful stored results or hits. Empty API responses and uncompleted task submissions concern the combined "
          "provider/adapter/harness path; this probe does not isolate intrinsic model competence.")
        diagnosis = probe.get("submission_diagnosis")
        if diagnosis:
            labels = {
                "accepted_submission_then_post_submission_provider_error": "Accepted submit, then later provider failure",
                "required_nullable_fields_omitted_then_no_corrected_submit": "Required nullable fields omitted; no corrected submit",
                "empty_normalized_reply_before_any_submit": "Empty normalized reply before any submit",
                "local_budget_admission_interruption": "Local usage-rollback admission stop",
            }
            table(["Posthoc trace classification", "Positions"],
                  [[labels.get(key, key), value] for key, value in diagnosis["classification_counts"].items()], [450, 78])
            p(f"The {diagnosis['posthoc_valid_accepted_submissions']} accepted submit outputs independently pass "
              "schema and semantic verification on offline recheck. NanoAgent continued after submit returned "
              "Submitted.; a later model request failed before Agent.run returned and before the original task.result "
              "and final verifier events were produced. These are valid tool submissions within failed executions, "
              "not retroactively successful requests. Neither formal success counts nor stored cache entries are "
              "rewritten. The compatibility suffix was chosen after this diagnosis and evaluated prospectively.")
            p("Diagnostic source: " + escape(diagnosis["source"]), "SmallFinal")
        rollback = any("usage rollback" in (r.get("error") or {}).get("message", "")
                       for r in probe["admission_rejections"])
        if rollback:
            p("The final position was interrupted locally before a subsequent model dispatch because the budget "
              "guard reported a decreasing cumulative usage observation. This was a guard-triggered stop, not "
              "evidence that the key's dollar limit was exhausted. The lowered reading itself was not retained, "
              "so the size and cause of that apparent rollback cannot be established. Prior returned model work "
              "within the interrupted request remains counted; the rejected next dispatch is not counted as "
              "a model call or a model task failure.")
        cost = probe.get("cost_observation")
        if cost:
            snapshot = cost["latest_snapshot"]
            p("This probe cost ledger's last retained snapshot, at " + escape(snapshot["checked_at"]) + ", shows "
              "cumulative usage USD " + number(float(snapshot["usage_usd"]), 8) + " and remaining allowance USD "
              + number(float(snapshot["remaining_usd"]), 8) + ". This is an as-of account observation, not a settled "
              "final invoice or necessarily the latest account observation. Earlier exploration ledger observations lagged later readings; neither those "
              "earlier cumulative amounts nor separately reported run deltas may be added to this final "
              "cumulative key reading as if they were independent charges.")

    output.parent.mkdir(parents=True, exist_ok=True)
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#61717F"))
        canvas.drawString(42, 24, "PolicyCheck | COMP 480/580 | Zihe Liu | NetID zl237")
        canvas.drawRightString(570, 24, f"{doc.page}")
        canvas.restoreState()
    doc = SimpleDocTemplate(str(output), pagesize=(612, 792), leftMargin=42, rightMargin=42,
                            topMargin=40, bottomMargin=42, title="PolicyCheck Final Report", author="Zihe Liu (zl237)")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    from pypdf import PdfReader
    reader = PdfReader(output)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    for marker in ("zl237", "0. Explore", "1. Task Selection", "2. Task Validation", "3. Idea", "4. Dataset",
                   "5. Baseline", "6. Harness", "7. Evaluation", "8. Experimental", "9. Conclusion"):
        if marker not in text:
            raise AssertionError(f"report text missing {marker}")
    result = {"pdf": str(output), "pages": len(reader.pages), "bytes": output.stat().st_size,
              "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
              "layout_review": "pending_render_and_visual_inspection"}
    (output.parent / "build-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis", type=Path, default=ROOT / "final/report/analysis/analysis.json")
    parser.add_argument("--metadata", type=Path, default=ROOT / "final/report/project.json")
    parser.add_argument("--output", type=Path, default=ROOT / "final/report/Project_Final_Report.pdf")
    args = parser.parse_args()
    print(json.dumps(build(args.analysis, args.metadata, args.output)))


if __name__ == "__main__":
    main()
