"""Reconcile live runs, excluding the separate pilot and all replay traces."""

import argparse
import ast
import csv
import difflib
import hashlib
import json
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import median

ROOT = Path("benchmarks/results/hybrid/n50")


def load(path):
    return json.loads(path.read_text())


def analyze(final=True, *, root=ROOT, generator="qwen3.5:9b-mlx", sources=None):
    cases = load(Path("benchmarks/cases/suite.json"))
    rows = load(root / "cases.json")
    verdicts = (
        load(root / "judgments.json") if (root / "judgments.json").exists() else {}
    )
    assert [r["case"] for r in rows] == list(range(1, len(rows) + 1))
    assert not final or len(rows) == 50
    logs = defaultdict(list)
    for line in (
        Path("docs/prompt_logs/runtime_agent_audit_log.jsonl")
        .read_text()
        .splitlines(keepends=True)
    ):
        if line.endswith("\n"):
            event = json.loads(line)
            logs[event["run_id"]].append(event)
    all_counts = Counter()
    data = []
    reviews = []
    for r in rows:
        run = r["run_id"]
        case = cases[r["case"] - 1]
        assert r["mode"] == "live" and r["generator"] == generator
        trace = [e for e in logs[run] if e["model"] == r["generator"]]
        assert (
            trace[0]["event"] == "BASELINE"
            and trace[0]["sandbox_exit_code"] == r["baseline_exit"] == 1
        )
        assert (
            trace[-1]["event"] == r["state"]
            and trace[-1]["outcome"]["seconds"] == r["seconds"]
        )
        requests = [e for e in trace if e["event"] == "request"]
        responses = [e for e in trace if e["event"] == "response"]
        dtos = [e["validated_dto"] for e in trace if e["event"] == "validated"]
        expected_version = "2.0" if r.get("version") == "v2" else "1.1"
        assert all(e["prompt_template_version"] == expected_version for e in requests)
        assert (
            len(requests) == r["k"]
            and len(responses) == r["responses"]
            and len(dtos) == r["valid"]
        )
        counts = Counter()
        for e in trace:
            if e["event"] == "REJECTED":
                counts[e.get("reason", "schema")] += 1
            if e["event"] == "GUARDRAIL_AUDITED":
                counts[
                    "ast"
                    if e["ast_violations"]
                    else "allowed"
                    if e["opa_result"]
                    else "policy"
                ] += 1
            if e["event"] == "SANDBOX":
                counts["pass" if e["passed"] else "test_failure"] += 1
            if e["event"] == "provider_error":
                counts[e["error"]] += 1
        if r.get("error"):
            counts["terminal_" + r["error"]] += 1
        all_counts.update(counts)
        passed = r["state"] == "REPORTED"
        equivalent = r.get("equivalent")
        if run in verdicts:
            equivalent = verdicts[run]["equivalent"]
        judge_models = (
            {"gemini-4-helium", "gemini-helium"}
            if generator == "qwen4-35b-a3b"
            else {"gemini-3.1-flash-lite"}
        )
        full_source = generator == "qwen4-35b-a3b"
        judge_run = run + "-judge2" if full_source else run
        judge_events = [e for e in logs[judge_run] if e["model"] in judge_models]
        if equivalent is not None:
            assert sum(e["event"] == "validated" for e in judge_events) == 1
            assert len({e["model"] for e in judge_events}) == 1
            # Earlier requests may have hit rate limits or failed validation.
            judge_events = judge_events[-3:]
            assert passed and [e["event"] for e in judge_events] == [
                "request",
                "response",
                "validated",
            ]
            prompt, reply, validation = judge_events
            verdict = validation["validated_dto"]
            assert (
                json.loads(reply["raw_llm_output"]) == verdict
                and verdict["equivalent"] is equivalent
            )
            assert prompt["prompt_template_version"] == (
                "judge-2" if full_source else "judge-1"
            )
            if run in verdicts:
                assert verdicts[run]["judge_model"] == prompt["model"]
            if r.get("equivalent") is not None:
                assert (
                    r["equivalent"] is equivalent
                    and r["judge_model"] == prompt["model"]
                )
        else:
            assert not any(e["event"] == "validated" for e in judge_events)
        same = None
        if passed:
            folder = root / "reports" / run
            report = load(folder / "report.json")
            patch = (folder / "change.diff").read_bytes()
            gate = [t for t in trace if t["event"] == "GUARDRAIL_AUDITED"][-1]
            assert gate["opa_result"] and not gate["ast_violations"]
            assert trace[-2]["event"] == "SANDBOX_VERIFIED"
            assert (
                report["TSR"]["passed"] and report["TIR"]["incident_id"] == "TIR-" + run
            )
            assert (
                hashlib.sha256(patch).hexdigest()
                == r["patch_sha256"]
                == gate["patch_sha256"]
                == report["TSR"]["patch_sha256"]
            )
            dto = dtos[-1]
            code = case["source"]
            assert code.count(dto["original_code_block"]) == 1
            candidate = code.replace(
                dto["original_code_block"], dto["patched_code_block"], 1
            )
            diff = "".join(
                difflib.unified_diff(
                    code.splitlines(True),
                    candidate.splitlines(True),
                    "a/src/task.py",
                    "b/src/task.py",
                )
            )
            assert diff.encode() == patch
            reference = code.replace(case["old"], case["new"])
            if sources is not None:
                sources[run] = (reference, candidate)
            same = ast.dump(ast.parse(candidate)) == ast.dump(ast.parse(reference))
            if equivalent is not None:
                assert json.loads(prompt["rendered_user_prompt"]) == dict(
                    reference=reference,
                    candidate=candidate
                    if full_source
                    else code + "\nApply this diff:\n" + diff,
                )
                reviews.append(
                    dict(
                        case=r["case"],
                        run_id=run,
                        judge_model=prompt["model"],
                        equivalent=equivalent,
                        reference_ast_match=same,
                        explanation=verdict["explanation"],
                        patch_sha256=r["patch_sha256"],
                        prompt_tokens=reply.get("prompt_tokens"),
                        completion_tokens=reply.get("completion_tokens"),
                        latency_ms=round(reply["latency_ms"], 2),
                    )
                )
        data.append(
            dict(
                case=r["case"],
                run_id=run,
                seconds=r["seconds"],
                attempts=r["k"],
                passed=passed,
                reference_ast_match=same,
                gemini_equivalent=equivalent,
                requests=len(requests),
                responses=len(responses),
                valid=len(dtos),
                input_tokens=sum(e["prompt_tokens"] for e in responses),
                output_tokens=sum(e["completion_tokens"] for e in responses),
                response_s=round(sum(e["latency_ms"] for e in responses) / 1000, 4),
                decisions=json.dumps(counts),
            )
        )

    def stats(batch):
        return dict(
            n=len(batch),
            first=sum(d["passed"] and d["attempts"] == 1 for d in batch),
            passed=sum(d["passed"] for d in batch),
        )

    times = sorted(d["seconds"] for d in data)
    elapsed = sum(times)
    totals = {
        key: sum(d[key] for d in data)
        for key in (
            "requests",
            "responses",
            "valid",
            "input_tokens",
            "output_tokens",
            "response_s",
        )
    }
    metrics = dict(
        **stats(data),
        **totals,
        median=median(times),
        p95=times[ceil(len(times) * 0.95) - 1],
        elapsed=elapsed,
        ast_matches=sum(d["reference_ast_match"] is True for d in data),
        judged=sum(d["gemini_equivalent"] is not None for d in data),
        equivalent=sum(d["gemini_equivalent"] is True for d in data),
        judge_rate=sum(r["equivalent"] for r in reviews) / len(reviews)
        if reviews and len(reviews) == stats(data)["passed"]
        else None,
        judge_by_ast={
            group: {
                "equivalent": sum(
                    r["reference_ast_match"] == flag and r["equivalent"]
                    for r in reviews
                ),
                "non_equivalent": sum(
                    r["reference_ast_match"] == flag and not r["equivalent"]
                    for r in reviews
                ),
            }
            for group, flag in [("same", True), ("different", False)]
        },
        decisions=dict(all_counts),
        groups=[stats(data[a:b]) for a, b in [(0, 10), (10, 25), (25, 40), (40, 50)]],
    )
    if final:
        if reviews:
            with (root / "gemini_reviews.csv").open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(reviews[0]))
                writer.writeheader()
                writer.writerows(reviews)
        (root / "evidence.json").write_text(json.dumps(metrics, indent=2))
        with (root / "evidence.csv").open("w") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    return metrics, data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--colab-dir", type=Path, help="Completed Qwen4 run directory")
    args = parser.parse_args()
    if args.colab_dir:
        metrics, _ = analyze(root=args.colab_dir, generator="qwen4-35b-a3b")
    else:
        metrics, _ = analyze()
    print(json.dumps(metrics, indent=2))
