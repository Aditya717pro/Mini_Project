from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import AccessClassification, DatasetStatus, DatasetVisibility, FileFormat

DOMAIN_PATTERN = r"^[A-Za-z][A-Za-z &'-]{1,99}$"


class DatasetMetadataInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(min_length=3, max_length=250)
    description: str = Field(default="", max_length=5000)
    domain: str = Field(pattern=DOMAIN_PATTERN)
    access: AccessClassification = AccessClassification.CONTROLLED
    visibility: DatasetVisibility = DatasetVisibility.PRIVATE
    tags: list[str] = Field(default_factory=list, max_length=30)
    age_range: str = Field(default="", alias="ageRange", max_length=100)
    geography: list[str] = Field(default_factory=list, max_length=50)
    study_design: str = Field(default="", alias="studyDesign", max_length=120)
    license: str = Field(default="", max_length=100)
    ethics_approved: bool = Field(default=False, alias="ethicsApproved")
    data_dictionary_available: bool = Field(default=False, alias="dataDictionaryAvailable")
    intended_tasks: list[str] = Field(default_factory=list, alias="intendedTasks", max_length=20)
    label_column: str | None = Field(default=None, alias="labelColumn", max_length=120)
    research_task: str = Field(default="", alias="researchTask", max_length=250)
    medical_only: bool = Field(default=False, alias="medicalOnly")
    remove_duplicates: bool = Field(default=False, alias="removeDuplicates")
    deduplicate_columns: list[str] = Field(
        default_factory=list, alias="deduplicateColumns", max_length=200
    )
    drop_empty_columns: bool = Field(default=False, alias="dropEmptyColumns")


class DatasetVisibilityInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    visibility: DatasetVisibility | None = None
    is_public: bool | None = Field(default=None, alias="isPublic")

    def resolved_visibility(self) -> DatasetVisibility | None:
        if self.visibility is not None:
            if self.is_public is not None and (self.is_public != (self.visibility == DatasetVisibility.PUBLIC)):
                return None
            return self.visibility
        if self.is_public is None:
            return None
        return DatasetVisibility.PUBLIC if self.is_public else DatasetVisibility.PRIVATE


class DatasetDeleteRequest(BaseModel):
    confirmation: str


class DatasetDeleteResponse(BaseModel):
    datasetId: str
    deletedFiles: int
    message: str


class DatasetVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: str
    date: str
    note: str
    records: int
    checksum: str
    status: str


class DatasetSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str
    domain: str
    access: AccessClassification
    status: DatasetStatus
    visibility: DatasetVisibility = DatasetVisibility.PRIVATE
    isPublic: bool = False
    owner: str
    ownerId: str
    ownerOrganisation: str
    format: FileFormat
    records: int
    columns: int
    sizeMb: float
    createdAt: str
    updatedAt: str
    version: str
    tags: list[str] = Field(default_factory=list)
    ageRange: str = ""
    geography: list[str] = Field(default_factory=list)
    ethicsApproved: bool = False
    license: str = ""
    studyDesign: str = ""
    collectionPeriod: str = ""
    dataDictionaryAvailable: bool = False
    consentScope: str = ""
    checksum: str
    origin: str = "Original"
    sourceGeneratedDatasetId: str | None = None
    sourceRepositoryDatasetId: str | None = None
    generationJobId: str | None = None
    generationModel: str | None = None
    provenance: dict = Field(default_factory=dict)
    missingRate: float = 0.0
    duplicateRate: float = 0.0
    intendedTasks: list[str] = Field(default_factory=list)
    labelColumn: str | None = None
    versions: list[DatasetVersionResponse] = Field(default_factory=list)


class DatasetPreviewResponse(BaseModel):
    datasetId: str
    versionId: str
    versionLabel: str
    kind: str
    columns: list[str]
    rows: list[dict[str, Any]]
    totalRows: int
    totalColumns: int
    truncated: bool
    etlQualityReport: dict = Field(default_factory=dict)
    verification: dict = Field(default_factory=dict)


class DatasetDetailResponse(DatasetSummary):
    profile: dict = Field(default_factory=dict)


class UploadResponse(BaseModel):
    dataset: DatasetSummary
    jobId: str
    message: str


class DatasetDecisionInput(BaseModel):
    reason: str = Field(default="", max_length=1000)


class DatasetVersionItemResponse(BaseModel):
    id: str
    versionNumber: int
    versionLabel: str
    kind: str
    recordCount: int
    columnCount: int
    createdAt: str
    creator: str
    checksumSha256: str
    isCurrent: bool
    rawFilePath: str
    processedFilePath: str | None = None
    parentVersionId: str | None = None
    transformationHistory: list[dict[str, Any]] = Field(default_factory=list)
    validationSummary: dict[str, Any] = Field(default_factory=dict)
    fileAvailable: bool = False
    datasetSchema: list[dict[str, Any]] | dict[str, Any] = Field(default_factory=dict)
    missingSummary: dict[str, Any] = Field(default_factory=dict)
    distributionSummary: dict[str, Any] = Field(default_factory=dict)
    restoredFromVersionId: str | None = None
    note: str = ""


class DatasetVersionHistoryResponse(BaseModel):
    datasetId: str
    datasetName: str
    datasetType: str
    ownerId: str
    currentVersion: str
    totalVersions: int
    lastUpdatedAt: str
    versions: list[DatasetVersionItemResponse] = Field(default_factory=list)


class DatasetLineageEventResponse(BaseModel):
    type: str
    parentVersionId: str | None = None
    childVersionId: str | None = None
    timestamp: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class DatasetLineageResponse(BaseModel):
    datasetId: str
    versions: list[DatasetVersionItemResponse] = Field(default_factory=list)
    lineage: list[DatasetLineageEventResponse] = Field(default_factory=list)
    events: list[DatasetLineageEventResponse] = Field(default_factory=list)


class DatasetVersionCreateInput(BaseModel):
    note: str = Field(default="", max_length=1000)


class DatasetVersionCompareInput(BaseModel):
    versionAId: str
    versionBId: str


class DatasetVersionCompareResponse(BaseModel):
    datasetId: str
    datasetName: str
    a: dict[str, Any]
    b: dict[str, Any]
    comparison: dict[str, Any]
