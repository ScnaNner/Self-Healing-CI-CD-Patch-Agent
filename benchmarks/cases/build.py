"""Each row describes a broken expression, a reference change and two examples."""

import json
from pathlib import Path

rows = [
    (
        "x.model_fields['n'].type_",
        "x.model_fields['n'].annotation",
        "User(n=2)",
        "int",
        "User(n=0)",
        "int",
    ),
    ("x.lowercase()", "x.lower()", "'Ab'", "'ab'", "'X'", "'x'"),
    ("x.trim()", "x.strip()", "' ab '", "'ab'", "' c'", "'c'"),
    ("x.size()", "len(x)", "[1,2]", "2", "[]", "0"),
    ("x.contains('a')", "'a' in x", "'cat'", "True", "'bee'", "False"),
    ("x.to_upper()", "x.upper()", "'go'", "'GO'", "'No'", "'NO'"),
    ("x.keys_list()", "list(x.keys())", "{'a':1}", "['a']", "{}", "[]"),
    ("x.reverse_copy()", "x[::-1]", "'ac'", "'ca'", "'b'", "'b'"),
    ("x.prefix('a')", "x.startswith('a')", "'abc'", "True", "'ba'", "False"),
    ("x.suffix('z')", "x.endswith('z')", "'az'", "True", "'za'", "False"),
    ("x + 1", "int(x) + 1", "'4'", "5", "'8'", "9"),
    ("x + '!'", "str(x) + '!'", "3", "'3!'", "0", "'0!'"),
    ("len(x)", "len(x or [])", "None", "0", "[1]", "1"),
    ("sum(x)", "sum(map(int,x))", "['2','3']", "5", "[]", "0"),
    ("x[1]", "x.get('id')", "{'id':3}", "3", "{}", "None"),
    ("x['n']", "x.get('n',0)", "{}", "0", "{'n':8}", "8"),
    ("x / 2", "float(x) / 2", "'5'", "2.5", "'9'", "4.5"),
    ("int(x)", "int(x,16)", "'ff'", "255", "'10'", "16"),
    ("'-'.join(x)", "'-'.join(map(str,x))", "[1,2]", "'1-2'", "[]", "''"),
    ("x.pop(0)", "x[0]", "(2,3)", "2", "(8,)", "8"),
    ("x[0]", "x[0] if x else None", "[]", "None", "[2]", "2"),
    ("x[-1]", "x[-1] if x else 0", "[]", "0", "[4,7]", "7"),
    ("max(x)", "max(x,default=0)", "[]", "0", "[1,4]", "4"),
    ("min(x)", "min(x,default=-1)", "[]", "-1", "[1,6]", "1"),
    ("10/x", "10/x if x else 0", "0", "0", "2", "5"),
    ("x>0", "x>=0", "0", "True", "-1", "False"),
    ("x<10", "x<=10", "10", "True", "11", "False"),
    ("x%2==1", "x%2==0", "2", "True", "3", "False"),
    ("x+1", "x-1", "2", "1", "8", "7"),
    ("x**2", "x**3", "3", "27", "2", "8"),
    ("sum(x)", "sum(x)/len(x)", "[2,4]", "3", "[5]", "5"),
    ("x[:1]", "x[:2]", "'abc'", "'ab'", "'d'", "'d'"),
    ("x[1:]", "x[:-1]", "'abc'", "'ab'", "'cd'", "'c'"),
    ("sorted(x)", "sorted(x,reverse=True)", "[1,2]", "[2,1]", "[]", "[]"),
    ("all(x)", "any(x)", "[0,1]", "True", "[]", "False"),
    ("x//2", "(x+1)//2", "3", "2", "4", "2"),
    ("x*2", "x*3", "4", "12", "7", "21"),
    ("x-32", "(x-32)*5/9", "50", "10", "32", "0"),
    ("abs(x)", "max(0,x)", "-2", "0", "5", "5"),
    ("len(x)", "len(set(x))", "'abb'", "2", "'az'", "2"),
]
for module, fn, v, e, w, f in [
    ("math", "ceil", "2.1", "3", "1.2", "2"),
    ("math", "floor", "2.1", "2", "-0.2", "-1"),
    ("math", "sqrt", "9", "3", "16", "4"),
    ("math", "factorial", "4", "24", "0", "1"),
    ("statistics", "mean", "[1,3]", "2", "[5]", "5"),
    ("statistics", "median", "[7,2,3]", "3", "[6]", "6"),
    ("json", "loads", "'true'", "True", "'null'", "None"),
    ("json", "dumps", "False", "'false'", "None", "'null'"),
    ("string", "capwords", "'a b'", "'A B'", "'test'", "'Test'"),
    ("math", "trunc", "-2.3", "-2", "1.7", "1"),
]:
    rows.append(
        (f"from {module} import old_{fn}", f"return {module}.{fn}(x)", v, e, w, f)
    )


def generate():
    cases = []
    for n, (bad, good, x, a, y, b) in enumerate(rows, 1):
        prefix = (
            "from pydantic import BaseModel\nclass User(BaseModel):\n    n: int\n"
            if n == 1
            else ""
        )
        if n > 40:
            prefix = "import " + bad.split()[1] + "\n"
        code = (
            prefix + "def repair(x):\n    " + ("" if n > 40 else "return ") + bad + "\n"
        )
        tests = (
            "from src.task import repair"
            + (", User" if n == 1 else "")
            + f"\ndef test_examples():\n    assert repair({x}) == {a}\n    assert repair({y}) == {b}\n"
        )
        cases.append(dict(id=n, source=code, old=bad, new=good, tests=tests))
    return cases


if __name__ == "__main__":
    Path(__file__).with_name("suite.json").write_text(json.dumps(generate(), indent=2))
