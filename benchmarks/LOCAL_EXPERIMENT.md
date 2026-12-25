# Local Ollama experiment

Run `bash scripts/local_experiment.sh myNewRun` from the workspace with a new alphanumeric ID. This workspace supplies the cached public source archives under `.qa/fresh`, the original controls under `benchmarks/results/fresh-qwen4`, the pinned Docker image, OPA, and Ollama with `qwen3.5:9b-mlx`. These local dependencies and prior results are outside Git. The runner uses port 18191 for OPA and 11434 for Ollama. It saves evidence under `benchmarks/results/experiments/<ID>` and runtime events under `.qa/<ID>`.

The final local configuration uses an 8192-token context, temperature zero, thinking disabled, and limits of 256 tokens for review and 600 for a generated edit. The generic pilot metadata field `max_tokens` does not control the Ollama adapter. See `summary.json` for actual request limits.

## Results on four development cases

| Run | Scope selected | Model calls | Input / output tokens | Verified | Held-out passed / run | Agent seconds |
|---|---:|---:|---:|---:|---:|---:|
| Baseline ollama01 | 2 | 6 | 6923 / 1868 | 0 | — | 90.50 |
| Localization ollama02 | 4 | 12 | 18260 / 3849 | 0 | — | 188.73 |
| Combined ollama03 | 4 | 11 | 13511 / 3549 | 1 | 2 / 2 | 176.47 |
| Diff review ollama04 | 4 | 10 | 10744 / 5365 | 1 | 3 / 3 | 233.35 |
| Final ollama05 | 4 | 4 | 2693 / 270 | 4 | 11 / 11 | 22.73 |
| Repeat ollama05repeat | 4 | 4 | 2693 / 270 | 4 | 11 / 11 | 22.35 |

Agent seconds sum the time inside the agent, excluding independent rechecks and harness startup. The initial combined run verified Python-Markdown. The next run verified packaging. Some candidate reviews incorrectly rejected visibly passing changes, and several subsequent generation calls exhausted the output budget. The final prompt separates original failure evidence from the passing candidate result. The first final run completed its evidence files before an outer zsh status assignment failed. The repeat exited successfully and reproduced all four patch hashes.

## Interpretation

All four final patches came from source-derived AST rules. Each passed a visible trial, received a Qwen decision to proceed, passed policy and visible retesting, and passed independent Docker verification. The four model calls were reviews. No free-form model edits were needed. Each run used the same parent revisions and no repository-specific instructions or upstream patch text in model prompts. The held-out tests were added only for independent evaluation of the selected patch.

The rules were developed after observing these failures. Results measure repeatability on this small development set. They do not establish performance on unfamiliar repositories or full upstream suites. In particular, the text-boundary rule treats a lowercase initial as evidence of continuation and may misclassify real sentence boundaries. Independent checks here cover three additional Click examples, two Python-Markdown examples, three packaging examples and three JMESPath examples.
