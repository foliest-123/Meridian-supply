import datetime
import os
import random

from desk.constants import OLLAMA_DEFAULT_BASE_URL, RAG_DEFAULT_EMBEDDING_MODEL, RAG_GOLDEN_COUNT,\
                            RAG_MANUAL_REVIEW_COUNT, RAG_RANDOM_SEED, RAG_RECALL_TARGET, \
                            RAG_SELECTED_PROFILE_FILE, RAG_TECHNIQUE_ORDER
from desk.errors import DataError
from desk.rag.shared.artifacts import baseline_profile, content_hash, read_json, write_json
from desk.rag.evaluation.benchmark import run_benchmark
from desk.rag.ingestion.index_builder import ingest_documents, load_corpus
from desk.rag.evaluation.relevance import load_golden


def is_improvement(candidate, accepted):
    reasons = []
    improved = False
    for metric in ["recall_at_5", "mrr_at_5", "faithfulness", "answer_coverage"]:
        new_score = candidate[metric]
        previous_score = accepted[metric]
        if new_score is None or previous_score is None:
            continue
        if new_score + 0.000000001 < previous_score:
            reasons.append(metric + " declined")
        if new_score > previous_score + 0.000000001:
            improved = True
    if candidate["errors"] > accepted["errors"]:
        reasons.append("more errors")
    if len(reasons) > 0:
        return {"accept": False, "reason": "; ".join(reasons)}
    if not improved:
        return {"accept": False, "reason": "no measured quality improvement"}
    return {"accept": True, "reason": "quality improved without a measured regression"}


def display_metric(value):
    if value is None:
        return "n/a"
    return format(value, ".4f")


def write_ablation_table(output_folder, stages):
    lines = ["# Challenge 5 ablation", "", "Each candidate starts from the last accepted profile, not from rejected techniques.", "",
             "| Stage | Enabled | Recall@5 | MRR@5 | Faithfulness | Coverage | Errors | Median retrieval seconds | Decision |",
             "|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for stage in stages:
        summary = stage["summary"]
        enabled = []
        for technique in RAG_TECHNIQUE_ORDER:
            if stage["profile"][technique]:
                enabled.append(technique)
        enabled_text = "dense only"
        if len(enabled) > 0:
            enabled_text = ", ".join(enabled)
        lines.append("| " + stage["name"] + " | " + enabled_text + " | " + display_metric(summary["recall_at_5"])
                     + " | " + display_metric(summary["mrr_at_5"]) + " | " + display_metric(summary["faithfulness"])
                     + " | " + display_metric(summary["answer_coverage"]) + " | " + str(summary["errors"])
                     + " | " + display_metric(summary["median_retrieval_seconds"]) + " | " + stage["decision"] + " |")
    lines.extend(["", "Faithfulness is LLM-judged, not human-verified. Abstention and judgment coverage are reported separately.",
                  "Latencies include cache effects; reports preserve helper cache flags and original provider latencies.", ""])
    with open(os.path.join(output_folder, "ablation.md"), "w", encoding="utf-8") as table_file:
        table_file.write("\n".join(lines))
    write_json(os.path.join(output_folder, "ablation.json"), {"version": 2, "stages": stages})


def write_manual_review(output_folder, baseline_report, final_report):
    comparison = {"baseline": baseline_report["fingerprint"], "selected": final_report["fingerprint"]}
    output_path = os.path.join(output_folder, "manual_spot_check.json")
    if os.path.exists(output_path):
        existing = read_json(output_path)
        if existing.get("comparison") == comparison:
            return output_path
        suffix = content_hash(comparison)[:12]
        output_path = os.path.join(output_folder, "manual_spot_check_" + suffix + ".json")
        if os.path.exists(output_path):
            return output_path
    risk_ids = ["p03", "p09", "p22", "c01", "h02"]
    remaining = []
    for row in final_report["rows"]:
        if row["id"] not in risk_ids:
            remaining.append(row["id"])
    selected = risk_ids + random.Random(RAG_RANDOM_SEED).sample(remaining, RAG_MANUAL_REVIEW_COUNT - len(risk_ids))
    reviews = []
    for name in ["baseline", "selected"]:
        report = baseline_report
        if name == "selected":
            report = final_report
        for row in report["rows"]:
            if row["id"] in selected:
                reviews.append({"stage": name, "id": row["id"], "question": row["question"],
                                "history": row["history"], "answer": row["answer"],
                                "evidence": row.get("evidence", []), "judge": row["assessment"],
                                "human_faithful": None, "human_answers_question": None, "human_notes": ""})
    write_json(output_path, {"status": "awaiting human review", "comparison": comparison,
                             "selected_ids": selected, "reviews": reviews})
    return output_path


def run_ablation(questions_path, input_folder, output_folder, config, progress_function=None):
    golden = load_golden(questions_path, load_corpus(input_folder))

    if len(golden["questions"]) != RAG_GOLDEN_COUNT:
        raise DataError("Ablation requires exactly 40 frozen golden questions")

    os.makedirs(output_folder, exist_ok=True)

    accepted_profile = baseline_profile()
    stages = []
    baseline_report = None
    accepted_report = None

    stage_names = ["baseline"] + RAG_TECHNIQUE_ORDER

    for stage_name in stage_names:
        profile = dict(accepted_profile)

        if stage_name != "baseline":
            profile[stage_name] = True

        index_name = "fixed"

        if profile["structure"]:
            index_name = "structured"

        index_folder = os.path.join(output_folder, "indices", index_name)

        index_profile = baseline_profile()
        index_profile["structure"] = profile["structure"]

        ingest_documents(input_folder, index_folder, RAG_DEFAULT_EMBEDDING_MODEL,
                         OLLAMA_DEFAULT_BASE_URL, profile=index_profile)

        stage_folder = os.path.join(output_folder, stage_name)

        report = run_benchmark(questions_path, input_folder, index_folder, stage_folder,
                               config, profile, progress_function)

        decision = {"accept": True, "reason": "baseline measurement"}

        if accepted_report is not None:
            decision = is_improvement(report["summary"], accepted_report["summary"])

        if baseline_report is None:
            baseline_report = report

        if decision["accept"]:
            accepted_profile = profile
            accepted_report = report

        stage = {
            "name": stage_name,
            "profile": profile,
            "summary": report["summary"],
            "accepted": decision["accept"],
            "decision": decision["reason"],
            "report_fingerprint": report["fingerprint"]
        }

        stages.append(stage)

        write_ablation_table(output_folder, stages)

        write_json(
            os.path.join(output_folder, "progress.json"),
            {
                "stage_completed": stage_name,
                "selected_profile": accepted_profile
            }
        )

    summary = {
        "profile": accepted_profile,
        "summary": accepted_report["summary"],
        "golden_fingerprint": golden["fingerprint"],
        "date": datetime.date.today().isoformat(),
        "target_met": accepted_report["summary"]["recall_at_5"] >= RAG_RECALL_TARGET,
        "manual_review": "pending",
        "judge_bias": "Gemma also generates benchmark answers by default"
    }

    summary["deployment_ready"] = (
        accepted_report["summary"]["errors"] == 0
        and accepted_report["summary"]["questions"] == RAG_GOLDEN_COUNT
    )

    summary["manual_spot_check"] = write_manual_review(output_folder, baseline_report,
                                                       accepted_report)

    write_json(os.path.join(output_folder, "selected.json"), summary)

    if summary["deployment_ready"]:
        write_json(RAG_SELECTED_PROFILE_FILE, summary)

    return {"selected": summary, "stages": stages}