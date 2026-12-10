"""Score a diagnosis against a scenario's ground truth."""

from pydantic import BaseModel

from agent.types import Diagnosis, FaultType
from scripts.common import setting


class GroundTruthLabel(BaseModel):
    service: str
    fault_type: FaultType


class Score(BaseModel):
    top1: bool
    top3: bool
    service_top1: bool
    rank: int | None  # 1-based position of the correct answer, if any


def matches(service: str, fault_type: FaultType, truth: GroundTruthLabel) -> bool:
    return service == truth.service and fault_type == truth.fault_type


def score(diagnosis: Diagnosis, truth: GroundTruthLabel) -> Score:
    rank = next(
        (
            i + 1
            for i, c in enumerate(diagnosis.candidates[:3])
            if matches(c.service, c.fault_type, truth)
        ),
        None,
    )
    first = diagnosis.candidates[0] if diagnosis.candidates else None
    return Score(
        top1=rank == 1,
        top3=rank is not None,
        service_top1=bool(first and first.service == truth.service),
        rank=rank,
    )


def usd_to_inr() -> float:
    return float(setting("USD_TO_INR", "88.0"))
