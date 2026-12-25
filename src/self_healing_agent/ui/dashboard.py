import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
import streamlit as st

from self_healing_agent.config import Settings


def dashboard():
    st.set_page_config(page_title="CI repair review", layout="wide")
    st.title("CI repair review")
    st.caption("Project 2 · Yunus Emre Gamsız · 22290035")
    cfg = Settings()
    rows = (
        [json.loads(line) for line in cfg.audit.open() if line.endswith("\n")]
        if cfg.audit.exists()
        else []
    )
    ids = list(dict.fromkeys(r["run_id"] for r in rows))
    run = st.sidebar.selectbox("Recorded runs", ids[::-1])
    watch = st.sidebar.text_input("Follow an API run by ID", max_chars=32)
    if watch and len(watch) == 32 and watch.isalnum():
        with st.status("Following CI events"):
            with httpx.stream(
                "GET",
                os.getenv("API_URL", "http://localhost:8000") + "/events/" + watch,
                timeout=55,
            ) as response:
                if response.is_success:
                    for line in response.iter_lines():
                        if line.startswith("data: "):
                            event = json.loads(line[6:])
                            st.write(event["timestamp"], event["event"])
                    st.session_state["last"] = watch
                else:
                    st.warning("Unknown API run")
        run = watch
        rows = (
            [json.loads(line) for line in cfg.audit.open() if line.endswith("\n")]
            if cfg.audit.exists()
            else []
        )
    trace = [r for r in rows if r["run_id"] == run]
    pipeline, controls, prompts, stats = st.tabs(
        ["Pipeline", "AST and OPA", "Prompts", "SPACE and benchmark"]
    )
    with pipeline:
        if trace:
            result = trace[-1].get("outcome", {})
            elapsed = result.get(
                "seconds",
                (
                    datetime.now(timezone.utc)
                    - datetime.fromisoformat(trace[0]["timestamp"])
                ).total_seconds(),
            )
            a, b, c = st.columns(3)
            a.metric("Stage", trace[-1]["event"])
            b.metric("Elapsed / 45 s", f"{elapsed:.2f} s")
            c.metric("Provider", trace[0]["model"] or "Fixture replay")
            for record in trace:
                if record["event"] == "LOCALIZED":
                    st.write(
                        record["path"],
                        record["line"],
                        record.get("location", "traceback"),
                    )
            if "independent" in result:
                st.write(
                    "Independent tests",
                    result["independent"],
                    "Recommend review",
                    result["recommend"],
                )
                patch = Path("benchmarks/results/real/reports") / run / "change.diff"
                if run.isalnum() and patch.is_file():
                    st.code(patch.read_text(), language="diff")
            st.dataframe(
                [
                    {k: r[k] for k in ("timestamp", "iteration_k", "event")}
                    for r in trace
                ],
                hide_index=True,
            )
        else:
            st.info("Start a benchmark or submit a signed failure.")
    with controls:
        for r in trace:
            if r["event"] in ("GUARDRAIL_AUDITED", "REJECTED", "SANDBOX"):
                st.json(r)
    with prompts:
        for r in trace:
            if r["event"] in ("request", "response", "validated"):
                with st.expander(f"Attempt {r['iteration_k']} · {r['event']}"):
                    st.json(r)
    with stats:
        for folder in sorted(Path("benchmarks/results").glob("**/summary.json")):
            st.subheader(folder.parent.name.title())
            summary = json.loads(folder.read_text())
            st.json(summary)
            cases = folder.with_name("cases.json")
            if not cases.is_file():
                continue
            st.line_chart(
                [r["seconds"] for r in json.loads(cases.read_text())],
                y_label="Seconds",
                x_label="Case index",
            )
