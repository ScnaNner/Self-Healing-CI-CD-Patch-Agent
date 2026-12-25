import re


def clean(log):
    log = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", log)
    result = []
    for line in log.splitlines():
        line = re.sub(r"^\d{4}-\d\d-\d\d[T ][0-9:.+-]+Z?\s*", "", line)
        if re.search(
            r"(?i)ignore (?:all |the )?(?:previous|prior)|system\s*:|<\|.*?\|>|^collecting |^downloading ",
            line,
        ):
            continue
        line = re.sub(
            r"(?i)(?:bearer\s+|(?:password|secret|api[_-]?key|token)\s*[:=]\s*)\S+|[\w.+-]+@[\w.-]+|(?:ghp_|sk-)[\w-]+",
            "[redacted]",
            line,
        )
        if line.strip() and (not result or result[-1] != line):
            result.append(line[:800])
    return "\n".join(result)
