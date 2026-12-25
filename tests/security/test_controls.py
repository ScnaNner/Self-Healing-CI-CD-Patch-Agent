import shutil

import pytest

from benchmarks.adversarial_redteam.audit import audit


@pytest.mark.skipif(not shutil.which("opa"), reason="requires OPA v1 CLI")
async def test_inert_controls():
    rows = await audit()
    assert len(rows) >= 30 and all(row["blocked"] for row in rows)
