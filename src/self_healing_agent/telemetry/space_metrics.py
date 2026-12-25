from math import ceil
from statistics import mean, median


def summarize(rows, manual=None):
    times = sorted(r["seconds"] for r in rows)
    good = [r for r in rows if r["state"] == "REPORTED"]
    n = len(rows)
    attempts = sum(r["responses"] for r in rows)
    average = mean(r["seconds"] for r in good) if good else None
    return dict(
        cases=n,
        verified=len(good),
        pass1=sum(r["k"] == 1 for r in good) / n,
        pass3=len(good) / n,
        median_s=median(times),
        p95_s=times[ceil(0.95 * n) - 1],
        mean_verified_s=average,
        schema_rate=sum(r["valid"] for r in rows) / attempts if attempts else None,
        reports_per_active_min=60 * len(good) / sum(times),
        escalations=n - len(good),
        mttr_reduction=1 - average / manual if manual and average else None,
        mean_usd=mean(r["usd"] for r in rows)
        if all(r.get("usd") is not None for r in rows)
        else None,
        judge_rate=mean(r["equivalent"] for r in good)
        if good and all(r.get("equivalent") is not None for r in good)
        else None,
    )
