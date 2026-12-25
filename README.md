# Self-Healing Patch Agent for CI/CD Pipelines

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2%20Strict-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![OPA Rego](https://img.shields.io/badge/OPA-Rego%20v1-7D9199?logo=openpolicyagent&logoColor=white)](https://www.openpolicyagent.org/)
[![Docker Sandbox](https://img.shields.io/badge/Docker-Airgapped%20Sandbox-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![Tests](https://img.shields.io/badge/pytest-86%25%20coverage-2ea44f?logo=pytest&logoColor=white)](#testing--quality-verification)
[![Mutation Score](https://img.shields.io/badge/mutmut-98.69%25%20killed-8A2BE2)](#testing--quality-verification)

An autonomous, security-hardened **CI/CD self-healing patch agent** that intercepts signed pipeline failure webhooks, localizes faulty Python AST scopes, synthesizes constrained code fixes via a bounded LLM self-correction loop, audits every candidate through deterministic **Python `ast`** and **Open Policy Agent (OPA / Rego)** guardrails, verifies fixes inside an **airgapped Docker sandbox**, and prepares **IEEE 829** incident reports for **Human-in-the-Loop (HITL) draft Pull Requests**.

---

## Architecture

```mermaid
flowchart LR
    CI["GitHub Actions / Jenkins\nSigned Failure Webhook"] --> API["FastAPI Ingestion\nHMAC-SHA256 + Sanitizer"]
    API --> LOC["Traceback Parser &\nEnclosing AST Slicer"]
    LOC --> LLM["Bounded Repair Loop (K ≤ 3)\nPydantic v2 DTO / GBNF"]
    LLM --> GUARD["Deterministic Guardrails\nPython AST Visitor + OPA Rego"]
    GUARD -- "Rejected\n(Reflexion Feedback)" --> LLM
    GUARD -- "Approved" --> SBX["Airgapped Docker Sandbox\n(--network none, pytest)"]
    SBX -- "Test Failure" --> LLM
    SBX -- "100% Pass" --> PR["IEEE 829 TIR/TSR +\nSHA-256 Digest + Draft PR"]
    PR -. "Audit Trail" .-> UI["Streamlit Dashboard"]
```

### How It Works
1. **Signed Webhook Ingestion:** FastAPI validates HMAC-SHA256 signatures on normalized failure payloads (`/webhook/github`, `/webhook/jenkins`) and verifies the pinned Git revision.
2. **Context-Minimized Fault Localization:** Strips ANSI noise and untrusted log patterns, parses Python/PyTest tracebacks, and extracts the minimal enclosing AST scope (`FunctionDef` / `ClassDef`), relevant imports, and concise dependency diffs.
3. **Constrained Patch Synthesis ($K \le 3$):** Uses a versioned prompt registry with exception-matched few-shot examples and strict **Pydantic v2 DTO** / **GBNF** structured decoding within a bounded 44-second CI repair budget.
4. **Two-Stage Deterministic Guardrails:**
   - **Python `ast` Static Visitor:** Linear-time $O(N)$ check blocking syntax errors, newly introduced unauthorized imports, dynamic execution (`eval`, `exec`, `__import__`), OS process calls, and reflection dunder escapes.
   - **OPA / Rego Policy Engine:** Enforces production-only source paths (`src/`, `app/`), blocks test/CI file tampering and `pytest.mark.skip`, verifies zero removed `assert` nodes, caps diffs at `1–40` changed lines, and requires `confidence >= 0.75`.
5. **Airgapped Docker Verification:** Stages source and test files read-only inside a non-root container (`--network none`, `--cap-drop=ALL`, `no-new-privileges`, `512 MiB` RAM, `1 CPU`, `64` PIDs) and parses JUnit XML with `defusedxml`.
6. **Auditable HITL Delivery:** Generates **IEEE 829** Test Incident & Summary Reports bound to the patch via a **SHA-256 digest**, optionally opening a **draft-only** GitHub Pull Request (`draft=True`)—never auto-merging.

---

## Key Features & Standards Alignment

| Layer | Implementation | Security / Quality Standard |
| :--- | :--- | :--- |
| **Input & Prompt Security** | Log sanitizer, data-only prompting, enclosing AST slicing, bounded $K \le 3$ loop | OWASP LLM Top 10 (Prompt Injection / Context Minimization) |
| **Output Contract** | Strict `CandidateCodePatchDTO` + `.gbnf` grammar & path validators | 100% structured schema compliance |
| **Static & Policy Guardrails** | $O(N)$ `PatchASTSecurityVisitor` + OPA REST `/v1/data/healing/allow` | OWASP Top 10 A08 & ISO/IEC 27001 Change Management |
| **Execution Isolation** | Ephemeral non-root Docker (`--network none`, read-only rootfs, dropped caps) | Zero-egress sandboxed verification |
| **Reporting & Auditability** | IEEE 829 TIR/TSR reports, SHA-256 diff digests, JSONL audit logs, Streamlit UI | IEEE Std 829-2008 & Human-in-the-Loop governance |

---

## Evaluation Highlights

### Paired Synthetic Benchmark (50 Python CI Failure Fixtures)
Evaluated across 50 reproducible Python failures (Attribute/API migrations, Type/Input errors, Logic/Bounds, and Import regressions) with a **44-second controller budget**, followed by an **independent held-out Docker verification suite**:

| Agent & Model | First-Attempt Pass | Visible Suite Pass | Independent Suite Pass | Median Latency |
| :--- | :---: | :---: | :---: | :---: |
| **Qwen3.5 9B MLX (Local Mac)** — V1 | 31 / 50 | 33 / 50 | 27 / 50 (54%) | 11.48 s |
| **Qwen3.5 9B MLX (Local Mac)** — V2 | 36 / 50 | 40 / 50 | **30 / 50 (60%)** | **11.44 s** |
| **Qwen4 35B A3B (Colab L4)** — V1 | 33 / 50 | 36 / 50 | 30 / 50 (60%) | 17.49 s |
| **Qwen4 35B A3B (Colab L4)** — V2 | 44 / 50 | 46 / 50 | **40 / 50 (80%)** | **16.02 s** |

### Testing & Quality Verification
- **Unit, Integration & Security Tests:** `66 passed, 1 skipped` with **86% statement coverage** (`97–100%` across DTO, AST, OPA, traceback, and IEEE 829 modules).
- **Mutation Testing (`mutmut`):** **226 / 229 mutants killed (98.69%)** across the four core security/parsing modules (`ast_security_filter`, `opa_evaluator`, `dto`, `traceback_parser`).
- **Defensive Controls Audit:** **36 / 36** adversarial negative controls rejected across log filtering, protected paths, static AST checks, OPA Rego rules, and JUnit validation.
- **Unseen Repository Reality Check:** On frozen unseen open-source repository trials (`Click`, `JMESPath`, `packaging`, `Python-Markdown`, `TOMLKit`, `wcwidth`, `Pygments`, `pyparsing`), localization and multi-file behavior preservation remain hard open challenges—reinforcing why **mandatory human PR review** is non-negotiable.

---

## Quick Start

### Prerequisites
- **Python 3.11+**
- **Docker** (running daemon)
- **Open Policy Agent (OPA)** CLI (`opa`) on `PATH`

### 1. Install Dependencies & Build Sandbox Image
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,ui]"

docker build -f Dockerfile.sandbox -t healing-sandbox:local .
opa check policies
```

### 2. Run the Test Suite & Defensive Security Audit
```bash
export PYTHONPATH="$PWD/src"
pytest -q --cov=self_healing_agent --cov-branch
python -m benchmarks.adversarial_redteam.audit
```

### 3. Run the End-to-End Signed Smoke Demo
In terminal 1, start the OPA policy server:
```bash
opa run -s --addr=127.0.0.1:8181 policies
```

In terminal 2, trigger a signed in-process webhook run (default `replay` provider + real OPA + real Docker):
```bash
source .venv/bin/activate
export PYTHONPATH="$PWD/src"
python -m scripts.smoke
```

### 4. Launch the Live Streamlit Dashboard
```bash
streamlit run src/self_healing_agent/ui/streamlit_app.py --server.address 127.0.0.1
```

### 5. Optional: Full Local Stack via Docker Compose
```bash
cp .env.example .env
# Edit .env to set WEBHOOK_SECRET and provider settings
docker compose up --build
```
Services bind strictly to loopback: FastAPI (`127.0.0.1:8000`), OPA (`127.0.0.1:8181`), and Streamlit (`127.0.0.1:8501`).

---

## Runtime LLM Provider Configuration

The agent uses a pluggable `LLMProviderProtocol` configured via `.env` (see `.env.example`):

| `LLM_PROVIDER` | Use Case | Key Environment Variables |
| :--- | :--- | :--- |
| `replay` *(default)* | Offline demos, `pytest`, and `mutmut` runs | Uses `prompts/replay.jsonl` (zero API cost) |
| `api` | Cloud OpenAI-compatible HTTPS endpoints | `LLM_BASE_URL`, `LLM_MODEL_NAME`, `LLM_API_KEY`, `DECODING=schema` |
| `local` | Local Ollama or `llama.cpp` server on loopback | `LLM_BASE_URL=http://127.0.0.1:11434/v1`, `LLM_MODEL_NAME`, `DECODING=gbnf` (or `schema`) |

> **Publishing Safety:** GitHub PR creation is **disabled by default** (`PUBLISH=false`). To enable draft PR dispatch on a dedicated test repository, set `PUBLISH=true`, `GITHUB_REPO`, `GITHUB_TOKEN`, and `BASE_BRANCH`.

---

## Repository Structure

```text
.
├── .github/workflows/ci.yml       # CI workflow (lint, OPA check, tests)
├── Dockerfile.agent               # FastAPI + Streamlit container image
├── Dockerfile.sandbox             # Airgapped Python/PyTest verification image
├── docker-compose.yml             # Local FastAPI + OPA + Streamlit stack
├── grammars/                      # GBNF structured decoding grammars
├── policies/
│   └── cicd_patch_guardrail.rego  # Declarative OPA Rego change-management policy
├── prompts/                       # Dynamic prompt registry, Jinja2 templates & few-shots
├── src/self_healing_agent/
│   ├── ingestion/                 # FastAPI webhook router & HMAC-SHA256 verifier
│   ├── diagnostics/               # Log sanitizer, traceback parser & AST slicer
│   ├── llm/                       # Pluggable LLM client, prompt registry & K<=3 FSM
│   ├── guardrails/                # Python AST security visitor & OPA REST client
│   ├── sandbox/                   # Ephemeral airgapped Docker test runner
│   ├── delivery/                  # IEEE 829 report generator & draft PR dispatcher
│   ├── schemas/                   # Strict Pydantic v2 DTOs & path validators
│   ├── telemetry/                 # JSONL audit logger & SPACE metrics
│   └── ui/                        # Streamlit interactive dashboard
├── benchmarks/                    # 50-case benchmark harness, red-team audit & LLM judge
├── examples/demo/                 # Minimal failing Python fixture for local demos
├── scripts/                       # Smoke test, webhook sender, & benchmark runners
└── tests/                         # Unit, integration, and security test suites
```

---

## Safety & Operational Boundaries
- **No Auto-Merge:** Approved patches are surfaced exclusively as **draft Pull Requests** for human review.
- **Conservative AST Policy:** Blocking newly introduced imports prevents supply-chain / slopsquatting risks, though it may escalate legitimate third-party import migrations.
- **Controlled Sandbox Scope:** The included Docker runner stages Python files under `src/`, `app/`, and `tests/`. Do not expose the dashboard, raw audit logs, or Docker daemon to untrusted networks.
