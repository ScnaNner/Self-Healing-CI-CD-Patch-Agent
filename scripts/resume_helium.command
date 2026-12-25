#!/bin/zsh
set -eu
cd "$(dirname "$0")/.."
./scripts/judge_helium.command "$@"
export PATH="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override:$PATH"
export REF="$HOME/Downloads/Final IEEE format_template.docx"
unset INTERIM
runtime="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python"
render="$HOME/.codex/plugins/cache/openai-primary-runtime/documents/26.1123.11515/skills/documents/render_docx.py"
dest=docs/final_report_ieee_trans_2022
stem=22290035_IEEE_Transactions
.venv/bin/python - <<'PY'
from benchmarks.helium import export
if export()["judged"] != 35:
    raise SystemExit("Reviews incomplete. Checkpoint saved. Final report unchanged.")
PY
"$runtime" scripts/report.py
work=$(mktemp -d)
"$runtime" "$render" "$dest/$stem.docx" --output_dir "$work" --emit_pdf --dpi 110
cp "$work/$stem.pdf" "$dest/$stem.pdf"
python3 scripts/log_step.py 7 'Reconciled 35 Helium verdicts and regenerated both IEEE documents.' "$dest/$stem.docx" "$dest/$stem.pdf"
echo "Updated $dest/$stem.docx and PDF."
