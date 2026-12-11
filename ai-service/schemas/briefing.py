from typing import List, Optional
from pydantic import BaseModel, Field, ConfigDict


class TicketSummaryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., max_length=50)
    title: str = Field(..., max_length=255)
    category: str = Field(..., max_length=100)
    sub_category: Optional[str] = Field(None, max_length=100)
    item: Optional[str] = Field(None, max_length=100)
    priority: str = Field(..., max_length=20)
    status: str = Field(..., max_length=50)
    stage_wait_hours: float = Field(..., ge=0.0)
    is_approximate: bool = Field(default=False)
    is_direct: Optional[bool] = Field(default=None)
    creator_name: Optional[str] = Field(None, max_length=100)
    creator_dept: Optional[str] = Field(None, max_length=100)


class SuggestedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., max_length=50)
    text: str = Field(..., max_length=200)
    context_hint: Optional[str] = Field(None, max_length=100)


class CategoryTrendMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(..., max_length=100)
    current_7d: int = Field(..., ge=0)
    previous_7d: int = Field(..., ge=0)
    change_pct: Optional[float] = None
    change_display: str = Field(..., max_length=50)


class RejectionReasonMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., max_length=200)
    count: int = Field(..., ge=1)


class ApprovalCategoryMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(..., max_length=100)
    approved_30d: int = Field(..., ge=0)
    rejected_30d: int = Field(..., ge=0)


class ApprovalPatternsSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved_30d: int = Field(default=0, ge=0)
    rejected_30d: int = Field(default=0, ge=0)
    total_decisions_30d: int = Field(default=0, ge=0)
    approval_rate_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    rejection_rate_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    has_sufficient_data: bool = Field(default=False)
    common_rejection_reasons: List[RejectionReasonMetric] = Field(default_factory=list, max_length=5)
    category_breakdown: List[ApprovalCategoryMetric] = Field(default_factory=list, max_length=10)


class RepeatedIssueGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue: str = Field(..., max_length=255)
    category: str = Field(default="Others", max_length=100)
    count: int = Field(..., ge=2)
    ticket_ids: List[str] = Field(default_factory=list, max_length=10)


class MetricsSummaryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_active_tickets: int = Field(..., ge=0)
    longest_wait_hours: float = Field(..., ge=0.0)
    longest_waiting_ticket_id: Optional[str] = Field(None, max_length=50)
    category_trends: List[CategoryTrendMetric] = Field(default_factory=list, max_length=15)
    approval_rate_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    approval_patterns: Optional[ApprovalPatternsSummary] = None
    repeated_groups: List[RepeatedIssueGroup] = Field(default_factory=list, max_length=5)
    urgent_count: int = Field(default=0, ge=0)
    direct_count: int = Field(default=0, ge=0)
    clarification_count: int = Field(default=0, ge=0)


class BriefingTicketRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., max_length=50)
    title: str = Field(..., max_length=150)
    status: str = Field(..., max_length=50)


class BriefingInsight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insight_id: str = Field(..., max_length=50)
    type: str = Field(..., max_length=50)
    headline: str = Field(..., max_length=150)
    summary: str = Field(..., max_length=500)
    metric_tag: str = Field(..., max_length=50)
    referenced_ticket_ids: List[str] = Field(default_factory=list, max_length=10)
    relevant_tickets: List[BriefingTicketRef] = Field(default_factory=list, max_length=5)
    has_sufficient_data: bool = Field(default=True)
    suggested_questions: List[SuggestedQuestion] = Field(default_factory=list, max_length=2)


class BriefingGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(..., pattern="^(Admin|Approver|Support Team|Employee)$")
    employee_id: int = Field(..., gt=0)
    department: Optional[str] = Field(None, max_length=100)
    tickets: List[TicketSummaryRecord] = Field(default_factory=list, max_length=200)
    metrics_summary: MetricsSummaryPayload


class BriefingGenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    insights: List[BriefingInsight] = Field(default_factory=list, max_length=4)
