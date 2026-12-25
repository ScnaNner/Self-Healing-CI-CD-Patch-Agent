import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def source_path(path: str) -> str:
    if not re.fullmatch(
        r"(?:src|app)/(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*\.py", path, re.ASCII
    ):
        raise ValueError("invalid source path")
    parts = path.lower().split("/")
    if any(
        p in {"test", "tests", "conftest.py", "test.py"}
        or p.startswith("test_")
        or p.endswith("_test.py")
        for p in parts
    ):
        raise ValueError("protected path")
    return path


Source = Annotated[str, AfterValidator(source_path)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Failure(Strict):
    conclusion: Literal["failure"]
    log: str = Field(min_length=1, max_length=100000)
    revision: str = Field(pattern="^[a-f0-9]{40}$")
    dependency_diff: str = Field(default="", max_length=4096)


class IEEE829IncidentMetadata(Strict):
    incident_id: str = Field(pattern=r"^TIR-[A-Za-z0-9-]+$")
    exception_type: str = Field(pattern=r"^\w+$")
    faulty_file_path: Source
    faulty_line_number: int = Field(ge=1)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class CandidateCodePatchDTO(Strict):
    diagnosis: str = Field(min_length=30, max_length=600)
    root_cause_category: Literal[
        "DEPENDENCY_API_BREAKING_CHANGE",
        "TYPE_MISMATCH_OR_ATTRIBUTE_ERROR",
        "LOGIC_OR_BOUNDARY_REGRESSION",
        "CONFIGURATION_OR_IMPORT_ERROR",
    ]
    ieee829_incident: IEEE829IncidentMetadata
    target_file_path: Source
    original_code_block: str = Field(min_length=1, max_length=12000)
    patched_code_block: str = Field(min_length=1, max_length=12000)
    confidence_score: float = Field(ge=0, le=1)


class Verdict(Strict):
    equivalent: bool
    explanation: str = Field(min_length=1, max_length=600)
