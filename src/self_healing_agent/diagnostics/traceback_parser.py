import re

from self_healing_agent.schemas.dto import source_path

from .log_sanitizer import clean

FRAME = re.compile(
    r'^\s*(?:File ")?((?:src|app)/[\w./]+\.py)(?::|", line )(\d+)(?:[:,] in (\w+))?',
    re.M,
)
ERROR = re.compile(r"^(?:E +)?(\w*(?:Error|Exception)):\s*(.*)$", re.M)


def parse(log):
    text = clean(log)
    frames = FRAME.findall(text)
    errors = ERROR.findall(text)
    if not errors:
        errors = re.findall(
            r"^E +(?:[A-Za-z_]\w*\.)+([A-Z]\w*):[ \t]*(.*)$", text, re.M
        )
    if not errors:
        errors = [
            ("AssertionError", msg)
            for msg in re.findall(r"^E +(assert .+)$", text, re.M)
        ]
    if not frames or not errors:
        raise ValueError("missing failure context")
    path, line, func = frames[-1]
    kind, msg = errors[-1]
    assertion = re.search(r"^>?\s*(assert .+)$", text, re.M)
    return dict(
        path=source_path(path),
        line=int(line),
        function=func,
        exception=kind,
        message=msg,
        assertion=assertion[1] if assertion else "",
    )
