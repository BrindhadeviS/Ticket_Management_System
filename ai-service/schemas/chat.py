from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1000)


class TicketDraftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: Optional[int] = Field(None, gt=0)
    category_name: Optional[str] = Field(None, max_length=100)
    sub_category_id: Optional[int] = Field(None, gt=0)
    sub_category_name: Optional[str] = Field(None, max_length=150)
    item_id: Optional[int] = Field(None, gt=0)
    item_name: Optional[str] = Field(None, max_length=150)
    priority: Optional[Literal["Low", "Medium", "High", "Critical"]] = None
    title: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)


class MasterDataPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["category", "subCategory", "item"]
    name: str = Field(..., min_length=2, max_length=100)
    departments: List[str] = Field(default_factory=list, max_length=20)
    category_id: Optional[int] = Field(None, gt=0)
    sub_category_id: Optional[int] = Field(None, gt=0)


class WorkflowDraftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_type: Literal[
        "clarification_response",
        "clarification_request",
        "approval_comment",
        "rejection_reason",
        "internal_note",
    ]
    ticket_id: str = Field(..., max_length=50)
    text: str = Field(..., min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["Admin", "Approver", "Support Team", "Employee"]
    page: Literal[
        "my_dashboard",
        "all_dashboard",
        "ticket_detail",
        "new_ticket",
        "master_data",
        "employees",
        "notifications",
    ]
    message: str = Field(..., min_length=1, max_length=1000)
    conversation_history: List[ChatMessage] = Field(default_factory=list, max_length=8)
    context_data: Dict[str, Any] = Field(default_factory=dict)


class ChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply: str = Field(..., max_length=4000)
    referenced_ticket_ids: List[str] = Field(default_factory=list, max_length=200)
    remaining_ticket_ids: List[str] = Field(default_factory=list, max_length=200)
    is_ticket_list: bool = Field(default=False)
    total_matching_count: Optional[int] = Field(default=None, ge=0)
    follow_up_questions: List[str] = Field(default_factory=list, max_length=3)
    scope_choices: List[str] = Field(default_factory=list, max_length=4)
    needs_more_info: bool = Field(default=False)
    has_sufficient_data: bool = Field(default=True)
    draft_patch: Optional[TicketDraftPatch] = None
    master_data_patch: Optional[MasterDataPatch] = None
    workflow_draft: Optional[WorkflowDraftPatch] = None
