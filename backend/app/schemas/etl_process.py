from pydantic import BaseModel, Field

from app.models.enums import FileFormat


class EtlProcessOptionsInput(BaseModel):
    medicalOnly: bool = False
    removeDuplicates: bool = False
    deduplicateColumns: list[str] = Field(default_factory=list, max_length=200)
    dropEmptyColumns: bool = False
    missingValues: dict | None = None


class EtlProcessStageResponse(BaseModel):
    key: str
    label: str
    state: str
    detail: str


class EtlProcessLogResponse(BaseModel):
    time: str
    level: str
    stage: str
    message: str
    details: dict = Field(default_factory=dict)


class EtlProcessJobListItem(BaseModel):
    id: str
    title: str
    originalFilename: str
    fileFormat: FileFormat
    status: str
    currentStage: str
    progress: int
    rowsIn: int
    rowsOut: int
    columnsIn: int
    columnsOut: int
    startedAt: str
    finishedAt: str | None = None
    createdAt: str
    errorMessage: str | None = None
    repositoryDatasetId: str | None = None
    availableFormats: list[str] = Field(default_factory=list)
    stages: list[EtlProcessStageResponse] = Field(default_factory=list)
    progressStageKey: str | None = None
    progressStageLabel: str | None = None
    progressStageStatus: str | None = None
    progressStageStartedAt: str | None = None
    progressLastUpdatedAt: str | None = None
    progressDetails: dict = Field(default_factory=dict)
    activityState: str = "active"
    activityMessage: str | None = None
    workerAlive: bool | None = None


class EtlProcessJobResponse(EtlProcessJobListItem):
    checksumSha256: str
    processedChecksumSha256: str | None = None
    options: dict = Field(default_factory=dict)
    logs: list[EtlProcessLogResponse] = Field(default_factory=list)
    summary: dict = Field(default_factory=dict)
    etlQualityReport: dict = Field(default_factory=dict)


class EtlProcessListResponse(BaseModel):
    items: list[EtlProcessJobListItem]
    total: int
    page: int
    pageSize: int


class EtlProcessPreviewResponse(BaseModel):
    columns: list[str]
    rows: list[dict]
    rowCount: int
    columnCount: int
    truncated: bool


class EtlProcessReportResponse(BaseModel):
    jobId: str
    title: str
    originalFilename: str
    fileFormat: FileFormat
    status: str
    createdAt: str
    finishedAt: str | None = None
    checksumSha256: str
    processedChecksumSha256: str | None = None
    options: dict = Field(default_factory=dict)
    summary: dict = Field(default_factory=dict)
    etlQualityReport: dict = Field(default_factory=dict)
    logs: list[EtlProcessLogResponse] = Field(default_factory=list)
