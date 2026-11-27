from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, field_validator, model_validator

from app.services.file_source import normalize_relative_path


CatalogId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128, pattern=r'^[^\x00-\x1f\x7f]+$')]
CatalogText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class _CatalogPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')

    @field_validator('*')
    @classmethod
    def validate_text(cls, value: Any) -> Any:
        if isinstance(value, str) and '\x00' in value:
            raise ValueError('NUL character is not supported')
        return value


class PdmCatalogDirectory(_CatalogPayload):
    catalog_id: CatalogId
    parent_id: CatalogId | None
    title: CatalogText
    catalog_type: str | int | None = None
    classification_type: str | int | None = None
    sort_sn: FiniteFloat | None = None


class _CatalogFileVersion(_CatalogPayload):
    version_id: CatalogId
    file_path: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    version: str | None = None
    physical_file_id: CatalogId | None = None
    physical_version_id: CatalogId | None = None
    physical_version_no: str | int | None = None
    physical_file_type: str | int | None = None
    physical_file_name: str | None = None
    physical_file_date: str | None = None
    physical_file_operator: str | None = None
    physical_file_operator_job_no: str | None = None
    physical_page_size: str | None = None
    physical_version_code: str | None = None
    physical_file_count: int | None = Field(default=None, ge=0)

    @field_validator('file_path')
    @classmethod
    def validate_path(cls, value: str) -> str:
        return normalize_relative_path(value)

    @model_validator(mode='after')
    def validate_version(self) -> Self:
        if self.physical_version_id is not None and self.physical_version_id != self.version_id:
            raise ValueError('Physical file version must match version_id')
        return self


class PdmCatalogFile(_CatalogFileVersion):
    document_id: CatalogId
    catalog_id: CatalogId
    document_no: CatalogText
    document_cname: str | None = None
    document_ename: str | None = None
    document_state: str | int | None = None
    pbs_info: str | None = None
    operator: str | None = None
    operator_job_no: str | None = None
    operate_time: str | None = None
    operation_type: str | None = None
    downloaded_by: str | None = None
    downloaded_by_job_no: str | None = None
    downloaded_at: str | None = None
    downloaded_version: str | None = None
    custom6: str | None = None


class PdmCatalogFileUpdate(_CatalogFileVersion):
    project_id: CatalogId
    document_id: CatalogId
    expected_version_id: CatalogId


class PdmCatalogFilesRequest(_CatalogPayload):
    request_id: CatalogId
    revision: int = Field(strict=True, ge=1, le=2**63 - 1)
    files: list[PdmCatalogFileUpdate] = Field(min_length=1, max_length=100)


class PdmCatalogFilesReceipt(BaseModel):
    request_id: str
    revision: int
    updated_count: int


class PdmCatalogProject(_CatalogPayload):
    project_id: CatalogId
    project_name: CatalogText
    ship_no: CatalogText | None
    state: str | int | None = None
    catalogs: list[PdmCatalogDirectory]
    files: list[PdmCatalogFile]


class PdmCatalogSnapshotRequest(_CatalogPayload):
    snapshot_id: CatalogId
    revision: int = Field(strict=True, ge=1, le=2**63 - 1)
    projects: list[PdmCatalogProject]


class PdmCatalogSnapshotReceipt(BaseModel):
    snapshot_id: str
    revision: int
