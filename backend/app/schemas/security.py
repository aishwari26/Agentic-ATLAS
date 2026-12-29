from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SecurityEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    timestamp: datetime
    trace_id: UUID | None = None
    event_type: str
    severity: str
    route: str | None = None
    rule_id: str | None = None
    detector: str | None = None
    action_taken: str
    detail: str
