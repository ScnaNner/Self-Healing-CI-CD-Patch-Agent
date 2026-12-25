import json
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from self_healing_agent.schemas.dto import CandidateCodePatchDTO


def render(context, feedback, *, repository=False):
    root = Path("prompts")
    if repository:
        auto = context.get("autonomous", False)
        return dict(
            prompt_template_version="2.9-auto" if auto else "2.1-repository",
            few_shot_ids=[],
            rendered_system_prompt=(
                root / ("autonomous.j2" if auto else "repository.j2")
            ).read_text(),
            rendered_user_prompt=json.dumps(
                dict(context=context, previous_attempt=feedback)
            ),
        )
    registry = yaml.safe_load((root / "registry.yaml").read_text())
    items = json.loads((root / registry["examples"]).read_text())
    examples = [i for i in items if i["type"] == context["exception"]]
    template = Environment(
        loader=FileSystemLoader(root), undefined=StrictUndefined
    ).get_template(registry["template"])
    return dict(
        prompt_template_version=registry["version"],
        few_shot_ids=[i["id"] for i in examples],
        rendered_system_prompt=template.render(
            examples=examples, schema=CandidateCodePatchDTO.model_json_schema()
        ),
        rendered_user_prompt=json.dumps(
            dict(context=context, previous_attempt=feedback)
        ),
    )
