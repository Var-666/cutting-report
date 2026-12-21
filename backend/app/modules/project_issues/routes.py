"""Shared project checklist for the administration home page."""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import require_admin
from app.api.route_policy import scoped_route
from app.api.runtime import application_state
from app.api.workloads import snapshot_requests
from app.models.contracts import ApiEnvelope
from app.modules.project_issues.repository import ProjectIssues

router = APIRouter(prefix="/api/v1/project-issues", tags=["project-issues"], route_class=scoped_route("none"))


class ProjectIssueDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00\r\n]+$")
    notes: str = Field(default="", max_length=2000, pattern=r"^[^\x00]*$")


class ProjectIssueUpdate(ProjectIssueDraft):
    completed: bool
    revision: int = Field(ge=1, le=2**63 - 1)


class ProjectIssue(ProjectIssueDraft):
    issue_id: UUID
    author_id: str
    author_name: str
    created_at: datetime
    completed_at: datetime | None
    revision: int


def respond(request: Request, data: object) -> dict:
    if data is None or data is False:
        raise HTTPException(status_code=409, detail="问题已被修改或删除，请刷新清单后重试")
    return {"success": True, "data": data, "request_id": request.state.request_id}


@snapshot_requests.route(router.get("", response_model=ApiEnvelope[list[ProjectIssue]]))
def list_issues(request: Request, user: dict = Depends(require_admin)) -> dict:
    return respond(request, ProjectIssues(application_state(request).database).list_all())


@snapshot_requests.route(router.post("", response_model=ApiEnvelope[ProjectIssue]))
def create_issue(payload: ProjectIssueDraft, request: Request, user: dict = Depends(require_admin)) -> dict:
    issues = ProjectIssues(application_state(request).database)
    return respond(request, issues.create(user["user_id"], user["display_name"] or user["username"], payload.title, payload.notes))


@snapshot_requests.route(router.put("/{issue_id}", response_model=ApiEnvelope[ProjectIssue]))
def update_issue(
    issue_id: UUID, payload: ProjectIssueUpdate, request: Request, user: dict = Depends(require_admin),
) -> dict:
    issues = ProjectIssues(application_state(request).database)
    return respond(request, issues.update(
        issue_id, payload.revision, title=payload.title, notes=payload.notes, completed=payload.completed,
    ))


@snapshot_requests.route(router.delete("/{issue_id}", response_model=ApiEnvelope[bool]))
def delete_issue(
    issue_id: UUID, request: Request, revision: int = Query(ge=1, le=2**63 - 1), user: dict = Depends(require_admin),
) -> dict:
    issues = ProjectIssues(application_state(request).database)
    try:
        return respond(request, issues.delete(user["user_id"], issue_id, revision))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
