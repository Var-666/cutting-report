"""Delegated roles. Built-in administrator and worker privileges remain separate."""
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.device_config import ConfigText


class Permission(BaseModel):
    key: str
    name: str
    page: str


# Only named pages are assignable. Account and system settings remain administrator-only.
PAGES = {
    "admin-home": "首页", "cutting-home": "切割产线概览",
    "leadership-report": "领导报表", "workshop-report": "车间报表",
    "equipment-report": "设备报表", "welding-report": "焊接报表",
    "profile-cutting-report": "型材切割报表", "alarm-center": "智能告警中心",
    "pdm-statistics": "CSS 资料统计", "cutting-dispatch": "文件派发",
    "automation": "报表推送",
    "model-usage": "模型用量", "worker-tasks": "我的任务确认",
}
REPORTS = ("leadership", "workshop", "equipment", "welding")
PERMISSIONS = {key: Permission(key=key, name=name, page=key) for key, name in PAGES.items()}


class SaveRole(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    permissions: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_permissions(self) -> Self:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("请输入角色名称")
        keys = set(self.permissions)
        if self.name.casefold() in {"admin", "worker", "member", "管理员", "超级管理员", "工人"}:
            raise ValueError("角色名称已保留")
        if len(keys) != len(self.permissions) or keys.difference(PERMISSIONS):
            raise ValueError("权限重复或不存在")
        if "worker-tasks" in keys and len(keys) != 1:
            raise ValueError("工人确认和管理端权限须分开授予")
        return self


class AccessRole(SaveRole):
    role_id: str
    revision: int


class ChangeRole(SaveRole):
    revision: int = Field(ge=1)


class RemoveRole(BaseModel):
    revision: int = Field(ge=1)


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr | None = Field(default=None, min_length=1, max_length=128)
    user_id: ConfigText | None = None
    external_id: ConfigText | None = None
    expected_role_id: ConfigText | None
    role_id: ConfigText | None
    revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_target(self) -> Self:
        if bool(self.user_id) == bool(self.external_id) or (not self.role_id and self.external_id):
            raise ValueError("授权请选择一个账号，解除授权须使用本站账号 ID")
        if bool(self.role_id) != bool(self.revision):
            raise ValueError("授权时须确认角色版本")
        return self


class AccessAudit(BaseModel):
    audit_id: str
    actor_id: str
    actor_name: str
    action: str
    subject_id: str
    previous: AccessRole | None
    updated: AccessRole | None
    operated_at: str


class AccessCatalog(BaseModel):
    permissions: list[Permission]
    roles: list[AccessRole]


class DeletedRole(BaseModel):
    deleted: bool
