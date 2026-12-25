"""Second public cohort. Reuse the original control and live harness in a separate process."""

import argparse
from pathlib import Path

from . import unseen

OUT = Path("benchmarks/results/fresh-qwen4")
CACHE = Path(".qa/fresh")
CASES = {
    3865: (
        "click67",
        "src/click/utils.py",
        """from click.utils import make_default_short_help
def test_help():
    assert make_default_short_help("Compare red vs. blue.", 40) == "Compare red vs. blue."
""",
        """def test_sentence():
    assert make_default_short_help("Open file. Save changes.", 40) == "Open file."
def test_limit():
    assert make_default_short_help("Weigh apples vs. pears and plums.", 20) == "Weigh apples vs...."
def test_other():
    assert make_default_short_help("A sample e.g. bananas", 40) == "A sample e.g. bananas"
""",
    ),
    1712: (
        "markdown28",
        "markdown/extensions/toc.py",
        """from markdown import Markdown
def test_heading():
    md = Markdown(extensions=['markdown.extensions.attr_list','markdown.extensions.toc'])
    assert md.convert('# Hello {: data-toc-label }') == '<h1 id="hello">Hello</h1>'
""",
        """def test_label():
    md = Markdown(extensions=['markdown.extensions.attr_list','markdown.extensions.toc'])
    md.convert('## World {: data-toc-label }')
    assert md.toc_tokens[0]['name'] == 'World'
    assert md.toc_tokens[0]['data-toc-label'] == ''
def test_explicit():
    md = Markdown(extensions=['markdown.extensions.attr_list','markdown.extensions.toc'])
    md.convert('# Page {: data-toc-label="Intro" }')
    assert md.toc_tokens[0]['name'] == 'Intro'
""",
    ),
    1485: (
        "packaging69",
        "src/packaging/specifiers.py",
        """from packaging.specifiers import SpecifierSet
def test_contains():
    assert SpecifierSet([">=1.0"]).contains("1.5")
""",
        """def test_mixed():
    from packaging.specifiers import Specifier
    assert SpecifierSet([Specifier('>=2'), '<4']) == SpecifierSet('>=2,<4')
def test_generator():
    assert SpecifierSet(iter(['!=3.*'])).contains('3.1') is False
def test_invalid():
    import pytest
    from packaging.specifiers import InvalidSpecifier
    with pytest.raises(InvalidSpecifier):
        SpecifierSet(['>=1,<3'])
""",
    ),
    4301: (
        "jmespath.py43",
        "jmespath/visitor.py",
        """import jmespath
def test_comparison():
    assert jmespath.search('a == b', {'a': True, 'b': 1.0}) is False
""",
        """def test_reverse():
    assert jmespath.search('a != b', {'a': 0.0, 'b': False}) is True
def test_numeric():
    assert jmespath.search('a == b', {'a': 1, 'b': 1.0}) is True
def test_boolean():
    assert jmespath.search('a == b', {'a': True, 'b': True}) is True
""",
    ),
}


def job(n, live, dest=OUT, *, local=False):
    if (dest / str(n) / "controls.json").exists() and not live:
        raise FileExistsError(n)
    unseen.job(
        n,
        live,
        dest,
        cases=CASES,
        cache=CACHE,
        controls_root=OUT,
        blind=True,
        local=local,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["controls", "live"])
    parser.add_argument("case", type=int, choices=CASES)
    args = parser.parse_args()
    job(args.case, args.mode == "live")
