from pydantic import BaseModel, Field

from app.models.enums import RequestStatus, UserRole


class AccessRequestInput(BaseModel):
    projectTitle: str = Field(min_length=3, max_length=250)
    purpose: str = Field(min_length=10, max_length=3000)


class AccessDecisionInput(BaseModel):
    status: str = Field(pattern="^(Approved|Rejected)$")
    note: str = Field(default="", max_length=1000)


class AccessRequestResponse(BaseModel):
    id: str
    datasetId: str
    datasetTitle: str
    requester: str
    role: UserRole
    organisation: str
    purpose: str
    projectTitle: str
    requestedAt: str
    status: RequestStatus
    decidedAt: str | None
    reviewer: str | None
    decisionNote: str | None
    direction: str
