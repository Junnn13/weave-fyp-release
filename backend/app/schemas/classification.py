from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Trigger(StrEnum):
    EXTERNAL = "external"
    INTERNAL = "internal"


class Recurrence(StrEnum):
    ONE_TIME = "one_time"
    RECURRING = "recurring"
    AD_HOC_RECURRING = "ad_hoc_recurring"


class InformationDependency(StrEnum):
    EXTERNAL_ONLY = "external_only"
    INTERNAL_ONLY = "internal_only"
    HYBRID = "hybrid"


class Beneficiary(StrEnum):
    CLIENT_FACING = "client_facing"
    INTERNAL = "internal"
    REGULATORY_FACING = "regulatory_facing"


class ExecutionComplexity(StrEnum):
    ATOMIC = "atomic"
    SEQUENTIAL = "sequential"
    CONDITIONAL = "conditional"


class ClassificationResult(BaseModel):
    """Canonical TRIBE v2 classification contract."""

    model_config = ConfigDict(extra="forbid")

    trigger: Trigger
    recurrence: Recurrence
    information_dependency: InformationDependency
    beneficiary: Beneficiary
    execution_complexity: ExecutionComplexity
