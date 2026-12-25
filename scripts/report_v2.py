"""Build the V2 final manuscript from the existing two-column IEEE report."""

import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFont

root = Path("benchmarks/results")
out = Path("docs/v2")
out.mkdir(exist_ok=True)
with ZipFile("V1-frozen.zip") as archive:
    d = Document(
        BytesIO(
            archive.read(
                "docs/final_report_ieee_trans_2022/22290035_IEEE_Transactions_Interim.docx"
            )
        )
    )
p = d.paragraphs


def write(i, text):
    para = p[i]
    for run in para.runs:
        run.text = ""
    para.runs[0].text = text


def read(file):
    return json.loads((root / file).read_text())


repeats = []
for run in ["ollama05", "ollama05repeat", "blind06"]:
    jobs = read("experiments/" + run + "/summary.json")
    assert len(jobs) == 4
    if run == "blind06":
        assert not any(j["independent"] for j in jobs)
        assert sum(j["requests"] for j in jobs) == 9
    else:
        assert all(j["independent"] and j["contracts"] == ["Review"] for j in jobs)
        assert sum(sum(j["held_out"].values()) for j in jobs) == 11
        repeats.append({j["case"]: j["patch_sha256"] for j in jobs})
assert repeats[0] == repeats[1]
rows = []
for cohort, model in [("local_pair", "Qwen3.5"), ("matched", "Qwen4")]:
    result = read(f"{cohort}/comparison.json")
    for version in ("v1", "v2"):
        base = f"{cohort}/{version}/"
        stats = read(base + "summary.json")
        extra = read(base + "independent.json")
        assert len(extra) == stats["cases"] == 50
        assert sum(x["passed"] for x in extra) == result["independent"][version]
        assert stats["verified"] == result["visible"][version]
        rows.append(
            [
                model + " " + version.upper(),
                round(stats["pass1"] * 50),
                stats["verified"],
                result["independent"][version],
            ]
        )
assert [x[2:] for x in rows] == [[33, 27], [40, 30], [36, 30], [46, 40]]
for run, score in [("unseen-qwen4-correct4", 4), ("fresh-qwen4", 0)]:
    data = read(run + "/summary.json")
    assert len(data) == 4 and sum(x["independent"] for x in data) == score
    assert all(not x["guided"] for x in data)
assert (
    sum(
        x["independent"]
        for x in read("repository_reruns/autonomous-index.json")
        if x["experiment"] == "auto-04"
    )
    == 4
)
hist = read("colab/1797794049669525000/summary.json")
assert hist["judged"] == 27 and hist["equivalent"] == 24
write(2, "Yunus Emre Gamsız")
write(
    6,
    "Abstract—A patch can clear a failing build while leaving the underlying defect unresolved. We compared two versions of a Python repair agent on 50 synthetic failures per model. The agent checked edits against policy and ran visible tests in isolated containers. A separate suite evaluated passing patches. With Qwen4, independently verified repairs rose from 30 to 40. Ten import regressions accounted for the entire net gain. With local Qwen3.5, the count rose from 27 to 30. After iterative development, the agent passed all four cases in each of two repository sets. Two subsequent evaluations froze the agent before case selection. Neither Qwen4 nor Qwen3.5 verified a repair on its respective set of four new repositories. These results support bounded use in continuous integration with human review. They also show why evaluation on new defects must accompany repeated testing on familiar examples.",
)
write(
    14,
    "We ask whether V2 improves repair success under a fixed model, how often visible tests miss errors, and whether the agent can locate and repair new repository defects. Fig. 1 shows where the controller checks each candidate.",
)
write(
    28,
    "FastAPI verifies a signed failure event and checks its revision. The local CI harness stages a pinned checkout and returns a run identifier. Streamlit displays the decision history.",
)
write(
    29,
    "The controller filters the traceback and extracts a scope from the abstract syntax tree (AST). V2 supplies the enclosing function for import failures. The later repository mode also follows exports and uses visible tests to resolve ambiguous frames.",
)
write(34, "Algorithm 1  Repair loop for the paired benchmark")
write(
    39,
    "A SHA-256 digest binds the diff to its audit record and IEEE 829 incident report. All experiments disabled publication. Only after the agent finished did the harness apply the recorded patch to a fresh checkout and run additional checks.",
)
write(41, "A. Paired Synthetic Evaluation")
write(
    42,
    "For each model, we ran frozen V1 and V2 once on each of the same 50 Python fixtures, alternating execution order in groups of four. We withheld reference edits. Each retry began from the original file. Unresolved cases counted as failures. Table I reports cumulative successes at each stage.",
)
write(
    43,
    "An M2 Pro with 16 GB of memory ran Qwen3.5 9B MLX sequentially with a 600-token output limit. A Colab L4 served Qwen4 35B A3B with four concurrent jobs and 4096 output tokens per request. We compare versions within each configuration.",
)
write(45, "Successful Repairs per 50 Fixtures")
t = d.tables[0]
t._tbl.remove(t.rows[-1]._tr)
for row, values in zip(
    t.rows, [["Agent", "First try", "Visible", "Independent"], *rows]
):
    for cell, value in zip(row.cells, values):
        para = cell.paragraphs[0]
        para.clear().add_run(str(value)).font.size = Pt(8)
write(
    47,
    "With Qwen4, V2 gained 14 independent passes and lost four. Both versions passed 30 of the first 40 fixtures. On the ten import regressions V1 timed out every time and V2 passed all ten. The local model gained four passes and lost one.",
)
write(
    49,
    "Fig. 2.  Outcomes after up to three attempts. Each bar represents 50 cases. The middle segment counts visible passes that failed additional checks.",
)
write(
    50,
    "The separate suite compared values and types or exception types with a reference implementation. It rejected six visible successes in each Qwen4 run. On the Mac, rejections increased from six to ten (Fig. 2). Thus seven additional visible passes yielded only three additional verified repairs.",
)
write(
    57,
    "All 36 negative controls at the paired checkpoint produced the expected rejection (Table III). The audit also included four permitted inputs. These checks cover selected policy decisions.",
)
write(
    61,
    "A restricted path can occur below a valid source directory. A nested test directory exposed a mismatch between the DTO and the original Rego rule. Both layers rejected it after correction.",
)
write(
    63,
    "Following SPACE [24], we measured activity and efficiency. Qwen4 produced 1.81 and 2.95 visible-pass reports per active minute for V1 and V2. Median controller time fell from 17.49 to 16.02 s. Local medians were 11.48 and 11.44 s. Without a human baseline, we cannot estimate developer time saved.",
)
write(64, "E. Historical Model Reviews")
write(
    65,
    "Gemini Flash-Lite rated 28 of 33 earlier Mac repairs equivalent. Some verdicts described the original code, so we switched from appended diffs to reconstructed files for Helium.",
)
write(
    66,
    "In an earlier Qwen4 run, 35 patches passed visible tests and 31 passed additional checks. Helium rated 24 of 27 reviewed patches equivalent (Table IV). Quota limits left eight unrated. Neither judge contributed to the paired scores.",
)


def add(i, text, style=73):
    return p[i].insert_paragraph_before(text, style=p[style].style)


add(70, "F. Repository Evaluation", 64)
add(
    70,
    "Neither model repaired the two humanize and two Black regressions [25]–[28] within the short CI budget. Qwen4 timed out on humanize and localization failed on Black. After debugging and extending the budget, the fourth autonomous Qwen4 round passed all four targeted suites. We excluded runs with manual hints.",
)
add(
    70,
    "On attrs, Babel, boltons and python-semver, the agent initially verified no repairs. After improving localization and adding AST search, it passed all four visible and seven withheld tests. Search supplied a passing edit in every case. Qwen4 was asked to reproduce it. Numeric probes caught an omitted domain check in the first boltons response.",
)
add(
    70,
    "We froze this version before selecting four new repositories. With Qwen4, Click and JMESPath failed localization and packaging yielded no eligible change. Python-Markdown passed its visible test but lost heading text in a table of contents. One of two withheld checks failed. No repair qualified.",
)
add(
    70,
    "We then used those four cases for development. With revised AST rules, local Qwen3.5 reviewed four proposed changes and all 11 withheld checks passed. A repeat produced identical patch hashes. The model reviewed each edit without writing a replacement.",
)
write(
    71,
    "We froze the revised local agent before selecting TOMLKit, wcwidth, Pygments and pyparsing. It localized three defects. No AST rule supplied an edit. Nine generation calls led to five sandbox trials and zero visible passes. All 16 control checks passed on the upstream fixes.",
)
write(
    72,
    "The contrast suggests a limit to the repair strategy. The local model approved effective edits on familiar examples but struggled to construct them on new defects. Because the tasks differed, the experiment cannot isolate the effect of model review.",
)
write(
    73,
    "Each repository set was small and deliberately selected. Model training exposure is unknown. The synthetic comparison used one run per version and case. Passing these checks cannot establish general correctness.",
)
write(
    75,
    "V2 increased independent success from 60% to 80% with Qwen4 and from 54% to 60% with Qwen3.5. The Qwen4 gain came entirely from import cases. The frozen repository trials exposed two separate barriers, locating the relevant code and preserving behavior beyond the failing example. A reviewer should examine both the changed code and the evidence before accepting a repair.",
)
for i, ref in enumerate(
    [
        "python-humanize/humanize/pull/250",
        "python-humanize/humanize/pull/329",
        "psf/black/pull/5703",
        "psf/black/pull/4670",
    ],
    25,
):
    owner, repo, _, num = ref.split("/")
    add(
        -1,
        f"[{i}] {repo} contributors, “Pull request {num},” GitHub. https://github.com/{ref}",
        -2,
    ).runs[0].font.size = Pt(8)
for part in d.part.package.parts:
    if str(part.partname) == "/word/footnotes.xml":
        part._blob = part.blob.replace(b"December 21", b"December 22").replace(
            b"Qwen generated repairs and Gemini judged passing patches.",
            b"Qwen proposed edits. Gemini reviewed historical patches.",
        )
d.core_properties.title = "Self-Healing Patch Agent Integrated Into a CI/CD Pipeline"
d.core_properties.author = "Yunus Emre Gamsız"
d.core_properties.subject = "Project 2, 22290035"
im = Image.new("RGB", (1392, 784), "white")
draw = ImageDraw.Draw(im)
font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 46)
colors = ["#174566", "#a8c8d8", "#e4e4e4"]
for i, s in enumerate(["Verified", "Visible only", "Unresolved"]):
    x = [12, 400, 910][i]
    draw.rectangle((x, 23, x + 48, 71), fill=colors[i])
    draw.text((x + 64, 48), s, font=font, anchor="lm", fill="black")
for i, (label, _, vis, ok) in enumerate(rows):
    y = 175 + i * 164
    draw.text((5, y), label, font=font, anchor="lm", fill="black")
    x = 322
    for j, n in enumerate([ok, vis - ok, 50 - vis]):
        end = x + 21 * n
        draw.rectangle((x, y - 52, end - 2, y + 52), fill=colors[j])
        draw.text(
            ((x + end) / 2, y),
            str(n),
            font=font,
            anchor="mm",
            fill="black" if j else "white",
        )
        x = end
buf = BytesIO()
im.save(buf, format="PNG", dpi=(400, 400))
d.part.related_parts["rId11"]._blob = buf.getvalue()
evidence = out / "final-check"
totals = json.loads((evidence / "coverage.json").read_text())["totals"]
modules = json.loads((evidence / "mutation.json").read_text())["modules"]
assert "77 passed" in (evidence / "pytest.txt").read_text()
assert round(totals["percent_covered"], 2) == 88.79
assert [
    sum(m[k] for m in modules.values())
    for k in ("killed", "total", "survived", "timeout")
] == [299, 320, 20, 1]
write(
    52,
    "All 77 tests passed. Coverage reached 1594 of 1740 statements and 624 of 758 branch exits, or 88.79% combined. Mutmut killed 299 of 320 mutants across four modules. We counted the 20 survivors and one timeout as undetected (Table II).",
)
write(54, "Final Mutmut Results by Module")
for row, key in zip(
    d.tables[1].rows[1:],
    [
        "ast_security_filter.py",
        "opa_evaluator.py",
        "dto.py",
        "traceback_parser.py",
        None,
    ],
):
    vals = modules[key] if key else {"killed": 299, "total": 320}
    for cell, value in zip(
        row.cells,
        [
            row.cells[0].text if key else "Overall (93.44%)",
            vals["killed"],
            vals["total"],
        ],
    ):
        cell.paragraphs[0].clear().add_run(str(value)).font.size = Pt(8)
write(
    33,
    "The paired runs used JSON Schema and Pydantic. A grammar backend also supports GBNF. V2 reserved four of 44 seconds for checks. Offline repository jobs later allowed 420 seconds.",
)
write(
    37,
    "The AST filter compares restricted operations by scope and branch. Open Policy Agent (OPA) checks paths, assertions and edits. These Python and Rego excerpts illustrate the checks in Appendix A.",
)
guard = add(
    38,
    "delta = _findings(tree) - _findings(baseline)\ninput.lines >= 1\ninput.lines <= 40\ninput.confidence >= 0.75",
    32,
)
guard.runs[0].font.name = "Courier New"
guard.runs[0].font.size = Pt(8)
guard.paragraph_format.keep_together = True
write(76, "Appendix A")
p[76].paragraph_format.page_break_before = True
p[78].paragraph_format.keep_together = True
write(77, "Prompt and Agent Logs Declaration")
write(
    78,
    "Codex assisted with implementation, testing and writing. Qwen models generated or reviewed edits. Gemini evaluated earlier patches. The evaluation harness withheld reference fixes and independent tests during generation. A human reviewer retains the decision to merge.",
)


def section(title):
    para = add(79, title, 64)
    para.paragraph_format.keep_with_next = True


def prose(text):
    para = add(79, text, 73)
    para.paragraph_format.widow_control = True
    return para


def listing(text):
    para = prose(text.strip())
    para.alignment = 0
    fmt = para.paragraph_format
    fmt.first_line_indent = Pt(0)
    fmt.space_before = Pt(3)
    fmt.space_after = Pt(4)
    fmt.line_spacing = Pt(9.5)
    fmt.keep_together = True
    for r in para.runs:
        r.font.name = "Courier New"
        r.font.size = Pt(8)


def template(name):
    for line in Path("prompts", name + ".j2").read_text().splitlines():
        if line.strip():
            para = prose(line)
            para.alignment = 0
            for run in para.runs:
                run.font.size = Pt(9)


section("A. Primary Repair Prompt and Examples")
prose(
    "The paired V2 benchmark used template 2.0. The registry selects examples by exception type and inserts the response schema. The following text preserves the two template variables."
)
template("system_meta_prompt")
prose(
    "Each pair below gives the failing expression and its replacement. The import example requires an existing operator alias named op and a value parameter."
)
for item in json.loads(Path("prompts/few_shot_examples.json").read_text()):
    listing(f"# {item['type']}\n- {item['before']}\n+ {item['after']}")
section("B. Repository Generation and Review")
prose(
    "The Qwen4 repository evaluation used prompt 2.9-auto. Its instructions show when the model receives an edit already tested by the controller."
)
template("autonomous")
prose(
    "The later local configuration used two contracts. The first requests an edit when no mechanical proposal is available."
)
template("local_edit")
prose("The second requests a decision on a candidate that passed a visible trial.")
template("local_review")
section("C. Pydantic Patch Contract")
prose(
    "Strict validation rejects extra fields and nonfinite values. Source denotes a validated Python path. The incident includes the run identifier, exception, path, line and severity."
)
dto = Path("src/self_healing_agent/schemas/dto.py").read_text()
listing(
    dto[dto.index("class IEEE829") : dto.index("class Verdict")]
    .replace("incident_id: str = Field(", "incident_id: str = Field(\n        ")
    .replace("exception_type: str = Field(", "exception_type: str = Field(\n        ")
    .replace(
        "str = Field(min_length=1, max_length=12000)",
        "str = Field(\n        min_length=1, max_length=12000)",
    )
    .replace(
        "str = Field(min_length=30, max_length=600)",
        "str = Field(\n        min_length=30, max_length=600)",
    )
    .replace(
        'Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]',
        'Literal[\n        "LOW", "MEDIUM", "HIGH", "CRITICAL"]',
    )
)
section("D. AST Inspection and Rego Authorization")
prose(
    "The inspection function subtracts baseline findings from the proposed file’s findings. Each finding records its enclosing scope, control path and statement. A new occurrence of a restricted operation remains visible even when another occurrence already exists."
)
ast_source = Path(
    "src/self_healing_agent/guardrails/ast_security_filter.py"
).read_text()
listing(
    ast_source[ast_source.index("def inspect_source") : ast_source.index("def imports")]
    .replace(
        "delta = _findings(tree) - _findings(baseline)",
        "delta = (_findings(tree)\n                 - _findings(baseline))",
    )
    .replace(
        "RecursionError, OverflowError", "RecursionError,\n            OverflowError"
    )
    .replace(
        "return sorted({error for _, _, error in delta})",
        "return sorted({error for _, _, error\n                   in delta})",
    )
)
prose(
    "OPA evaluates the complete rule below. The two regular expressions wrap across printed lines. The source file preserves each expression as a single string."
)
listing(Path("policies/cicd_patch_guardrail.rego").read_text().replace("\t", "    "))
section("E. Recorded Decisions and Reproduction")
prose(
    "In the boltons run, two generated inputs exposed an invalid boundary result. Both model responses cleared AST and OPA checks and passed the visible test. The first failed both generated checks. The second passed them and all three independent-suite tests. The sequence below uses the recorded event names."
)
listing(
    "Run 0e6393126ddd44a4ab4d87a2a51791d9\n0  EXPRESSION_TRIAL    passed\n1  GUARDRAIL_AUDITED   OPA allowed\n1  SANDBOX             passed\n1  NEIGHBOR_CHECK      2 failures\n2  GUARDRAIL_AUDITED   OPA allowed\n2  SANDBOX             passed\n2  NEIGHBOR_CHECK      0 failures\n2  REPORTED            review only\n2  INDEPENDENT         passed"
)
prose(
    "The Pygments run stopped before inference because the resolver could not identify an edit scope. The run identifier is b86c156b9c884a2a9d86c2e932d9945d. This escalation counts as an unsuccessful case."
)
prose(
    "For the final mutation test we selected the core and change-aware AST tests. The core tests alone killed 283 mutants. Adding the AST tests raised this count to 299 on the same 320 mutants. The timed-out mutant affected alias tracking. The final-check directory retains both sets of exit codes."
)
p[79].paragraph_format.keep_together = True
p[79].paragraph_format.keep_with_next = True
write(
    79,
    "Table V gives earlier development actions and runtime outcomes. The development log records student requests and implementation steps. The runtime log records the rendered prompts, validated responses and decisions.",
)
p[80]._element.getparent().remove(p[80]._element)
section_end = p[84].insert_paragraph_before(
    "F. Verification Records", style=p[64].style
)
section_end.paragraph_format.keep_with_next = True
write(
    84,
    "Both JSONL logs are under docs/prompt_logs. Match the run identifiers to benchmarks/results for patch hashes, independent verification and the frozen evaluation records. The separate declaration file preserves earlier prompt versions. The verification archive includes the statement and branch counts for each module. The combined rate divides covered statements and branch exits by all measured statements and exits. It uses the same 85% threshold as the continuous integration workflow.",
)
write(
    86,
    "The author thanks Ankara University’s Department of Computer Engineering for the project brief.",
)
p[-1].runs[
    -1
].text = " studies computer engineering at Ankara University, Türkiye. His project focuses on automated patch verification."
p[-1].paragraph_format.space_before = Pt(6)
for para in d.paragraphs:
    if para.text.startswith("["):
        para.paragraph_format.space_after = Pt(0)
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.line_spacing = Pt(9.2)
for run in d.sections[-1].header.paragraphs[1].runs:
    if "BIL-5XX" in run.text:
        run.text = (
            "AI-ASSISTED SOFTWARE APPLICATIONS TERM PROJECT, ANKARA UNIVERSITY, 2026"
        )
destination = (
    Path("../Report")
    if Path("../Report/22290035_IEEE_V2.pdf").is_file() and Path.cwd().name == "Project"
    else out
)
d.save(destination / "22290035_IEEE_V2.docx")
