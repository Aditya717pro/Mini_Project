export type Role = 'Administrator' | 'Researcher' | 'Contributor';

export type PasswordResetChannel = 'email' | 'sms';

export interface PasswordResetRequestResult {
  message: string;
  previewCode?: string | null;
  previewUrl?: string | null;
}

export type ThemeMode = 'light';

export type AccessLevel = 'Open' | 'Controlled' | 'Restricted';

export type DatasetStatus =
  | 'Available'
  | 'Processing'
  | 'Pending review'
  | 'Changes requested'
  | 'Failed';

export type Domain =
  | "Women's health"
  | 'Paediatric health'
  | 'Maternal & neonatal'
  | 'Adolescent health'
  | 'Reproductive health';

export type FileFormat = 'CSV' | 'XLSX' | 'JSON';

export interface DatasetVersion {
  version: string;
  date: string;
  note: string;
  records: number;
  checksum: string;
  status: 'Current' | 'Superseded';
}

export type DatasetOrigin = 'Original' | 'Synthetic';

export type DatasetVisibility = 'public' | 'private';

export interface Dataset {
  id: string;
  title: string;
  description: string;
  domain: string;
  access: AccessLevel;
  status: 'Processing' | 'Pending review' | 'Changes requested' | 'Available' | 'Failed';
  owner: string;
  ownerId: string;
  ownerOrganisation: string;
  format: FileFormat;
  records: number;
  columns: number;
  sizeMb: number;
  createdAt: string;
  updatedAt: string;
  version: string;
  tags: string[];
  ageRange: string;
  geography: string[];
  ethicsApproved: boolean;
  license: string;
  studyDesign: string;
  collectionPeriod: string;
  dataDictionaryAvailable: boolean;
  consentScope: string;
  checksum: string;
  missingRate: number;
  duplicateRate: number;
  intendedTasks: string[];
  labelColumn: string | null;
  versions: DatasetVersion[];
  visibility?: DatasetVisibility;
  isPublic?: boolean;
  origin?: DatasetOrigin;
  sourceGeneratedDatasetId?: string | null;
  sourceRepositoryDatasetId?: string | null;
  generationJobId?: string | null;
  generationModel?: string | null;
  provenance?: Record<string, unknown> | null;
  isLocalPreview?: boolean;
}

export interface DatasetDeleteResponse {
  datasetId: string;
  deletedFiles: number;
  message: string;
}

export type JobStatus =
  | 'Queued'
  | 'Profiling'
  | 'Review required'
  | 'Approved'
  | 'Processing'
  | 'Running'
  | 'Completed'
  | 'Failed'
  | 'Cancelled'
  | 'Rejected';

export type StageState = 'Queued' | 'Running' | 'Completed' | 'Failed' | 'Awaiting review';

export interface EtlStage {
  key: 'extract' | 'transform' | 'load';
  label: string;
  state: StageState;
  detail: string;
}

export type MappingDecisionType = 'Approved' | 'Rejected' | 'Unmapped';

export interface MappingDecisionInput {
  source: string;
  decision: MappingDecisionType;
  target?: string | null;
  note?: string;
}

export interface MappingSuggestion {
  source: string;
  target: string;
  confidence: number;
  status: string;
  note: string;
  inferredType?: string;
  proposedTarget?: string;
  decision?: MappingDecisionType | null;
  decidedBy?: string | null;
  decidedAt?: string | null;
}

export interface EtlLog {
  time: string;
  level: string;
  stage: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface MedicalFilterSummary {
  columnsRetained?: number;
  columnsExcluded?: number;
  retainedCategories?: Record<string, number>;
  excludedCategories?: Record<string, number>;
  excludedColumnNames?: string[];
  retainedColumns?: string[];
  medicalOnly?: boolean;
  policy?: string;
}

export interface EtlOptionsSummary {
  medicalOnly?: boolean;
  removeDuplicates?: boolean;
  deduplicateColumns?: string[];
  dropEmptyColumns?: boolean;
  columnSelection?: string;
  policy?: string;
}

export interface EtlPreservationSummary {
  columnsPreserved?: boolean;
  rowsPreserved?: boolean;
  columnsBefore?: number;
  columnsAfter?: number;
  rowsBefore?: number;
  rowsAfter?: number;
  columnsDropped?: number;
  rowsDropped?: number;
  medicalOnly?: boolean;
  deduplicationEnabled?: boolean;
  duplicatesDetected?: number;
  duplicatesRemoved?: number;
  sourceColumns?: string[];
  outputColumns?: string[];
}

export interface EtlProfileIssue {
  code: string;
  field?: string;
  severity?: string;
  message: string;
  affected?: number;
  detail?: string;
}

export interface EtlProfileColumn {
  name: string;
  inferred_type: string;
  missing: number;
  missing_pct: number;
  unique_sample: number;
  sample_values: string[];
}

export interface EtlProfile {
  row_count?: number;
  column_count?: number;
  missing_cells?: number;
  missing_pct?: number;
  duplicate_rows?: number;
  duplicate_pct?: number;
  columns?: EtlProfileColumn[];
  issues?: EtlProfileIssue[];
  preview_rows?: Record<string, unknown>[];
  medicalFilter?: MedicalFilterSummary;
  columnSelection?: MedicalFilterSummary;
  etlOptions?: EtlOptionsSummary;
  preservation?: EtlPreservationSummary;
}

export interface EtlRowIssue {
  row?: number;
  source?: string;
  target?: string;
  severity?: string;
  code?: string;
  value?: unknown;
  message?: string;
}

export interface DataQualityIssue {
  code?: string;
  column?: string;
  target?: string;
  check?: string;
  severity?: string;
  affected?: number;
  message?: string;
  rows?: number[];
  columns?: string[];
}

export interface DataQualityColumnScore {
  column?: string;
  target?: string;
  ruleApplied?: boolean;
  evaluated?: number;
  valid?: number;
  invalid?: number;
  complete?: number;
  missing?: number;
  missingPct?: number;
  uniqueValues?: number;
  duplicateValues?: number;
  mismatches?: number;
  percentage?: number | null;
  rule?: string;
  formula?: string;
  note?: string;
}

export interface DataQualityMetric {
  label?: string;
  numerator?: number;
  denominator?: number;
  percentage?: number | null;
  rule?: string;
  formula?: string;
  notEvaluated?: boolean;
  byColumn?: Record<string, DataQualityColumnScore>;
  issues?: DataQualityIssue[];
}

export interface MissingValueStrategyOption {
  value: string;
  label: string;
  approvalRequired: boolean;
  description: string;
}

export interface MissingValueColumnAnalysis {
  column: string;
  dataType?: string;
  totalRecords?: number;
  nonMissing?: number;
  missing?: number;
  missingPercentage?: number;
  nonMissingPercentage?: number;
  originalEmptyCells?: number;
  originalWhitespaceCells?: number;
  nativeMissingValues?: number | null;
  normalisedMarkers?: number;
  normalizedMarkers?: number;
  originalEmptyPercentage?: number;
  normalizedMarkerPercentage?: number;
  recognizedMarkers?: string[];
  representations?: Record<string, number>;
  configuredTokens?: string[];
  [key: string]: unknown;
}

export interface MissingValueAnalysis {
  totalRecords?: number;
  totalColumns?: number;
  totalCells?: number;
  totalMissingValues?: number;
  columnsWithMissing?: number;
  rowsWithMissing?: number;
  originalEmptyCells?: number;
  originalWhitespaceCells?: number;
  nativeMissingValues?: number;
  normalisedMarkers?: number;
  normalizedMarkers?: number;
  missingPercentage?: number;
  overallMissingPercentage?: number;
  emptyDataset?: boolean;
  recognizedTokens?: string[];
  markerRepresentations?: Record<string, number>;
  representations?: Record<string, number>;
  columns?: MissingValueColumnAnalysis[];
  [key: string]: unknown;
}

export interface MissingValueConfig {
  strategy: string;
  strategyLabel?: string;
  strategyOptions?: MissingValueStrategyOption[];
  tokens?: string[];
  extraTokens?: string[];
  columnTokens?: Record<string, string[]>;
  treatEmptyAsMissing?: boolean;
  treatWhitespaceAsMissing?: boolean;
  removeColumns?: string[];
  numericImputation?: string | null;
  categoricalImputation?: string | null;
  dateImputation?: string | null;
  columnImputations?: Record<string, { method?: string; value?: unknown }>;
  ambiguousTokens?: string[];
  approvalRequired?: boolean;
  approvalObtained?: boolean;
  approved?: boolean;
  approvedBy?: string | null;
  approvedAt?: string | null;
  approvalNote?: string;
  indicatorColumns?: boolean;
  [key: string]: unknown;
}

export interface MissingValueWorkflow {
  jobId?: string;
  status?: string;
  canConfigure?: boolean;
  defaultTokens?: string[];
  strategyOptions?: MissingValueStrategyOption[];
  config?: MissingValueConfig;
  analysis?: MissingValueAnalysis;
  normalisation?: Record<string, unknown>;
  afterNormalisation?: MissingValueAnalysis;
  policy?: string;
  pendingConfig?: MissingValueConfig;
  lastRun?: MissingValueReport | null;
  [key: string]: unknown;
}

export interface MissingValuePreviewSummary {
  totalRecords?: number;
  originalMissing?: number;
  originalEmptyCells?: number;
  normalisedMarkers?: number;
  afterNormalisationMissing?: number;
  imputedCells?: number;
  deletedMissing?: number;
  deletedRows?: number;
  deletedColumns?: string[];
  remainingMissing?: number;
  affectedRows?: number;
  affectedColumns?: string[];
  indicatorColumns?: string[];
  approvalRequired?: boolean;
  approvalObtained?: boolean;
  canApply?: boolean;
}

export interface MissingValuePreview {
  jobId?: string;
  previewOnly?: boolean;
  approvalRecorded?: boolean;
  canApply?: boolean;
  blockingIssues?: string[];
  warnings?: string[];
  strategy?: string;
  strategyLabel?: string;
  strategyOptions?: MissingValueStrategyOption[];
  config?: MissingValueConfig;
  before?: MissingValueAnalysis;
  afterNormalisation?: MissingValueAnalysis;
  after?: MissingValueAnalysis;
  imputations?: Array<Record<string, unknown>>;
  operations?: Array<Record<string, unknown>>;
  rowsRemoved?: number;
  columnsRemoved?: string[];
  indicatorColumns?: string[];
  summary?: MissingValuePreviewSummary;
  approval?: Record<string, unknown>;
  validation?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface MissingValueImputationLog {
  column?: string;
  strategy?: string;
  method?: string;
  value?: unknown;
  imputedCount?: number;
  filled?: number;
  originalMissingCount?: number;
  deletedMissing?: number;
  remainingMissing?: number;
  dataType?: string;
  source?: string;
  statisticalSummary?: Record<string, unknown>;
  indicatorColumn?: string | null;
  approvalRequired?: boolean;
  approvalObtained?: boolean;
  approvalBasis?: string;
  executionStatus?: string;
  timestamp?: string;
  [key: string]: unknown;
}

export interface MissingValueByColumn {
  column?: string;
  originalMissing?: number;
  originalMissingPct?: number;
  originalEmptyCells?: number;
  nativeMissingValues?: number | null;
  normalisedMarkers?: number;
  normalizedMarkers?: number;
  normalisedMarkerRepresentations?: Record<string, number>;
  recognizedMarkers?: string[];
  afterNormalisationMissing?: number;
  afterNormalisationMissingPct?: number;
  imputedCount?: number;
  deletedMissing?: number;
  processedMissing?: number;
  processedMissingPct?: number;
  remainingMissing?: number;
  newlyIntroduced?: number;
  resolved?: number;
  selectedStrategy?: string;
  indicatorColumn?: string | null;
  handlingCategory?: string;
  status?: string;
  statusLabel?: string;
  [key: string]: unknown;
}

export interface MissingValueReport {
  steps?: string[];
  recognizedTokens?: string[];
  markersStandardised?: number;
  markerRepresentations?: Record<string, number>;
  perColumnNormalised?: Record<string, Record<string, unknown>>;
  originalTotal?: number;
  originalMissingPct?: number;
  originalEmptyCells?: number;
  originalWhitespaceCells?: number;
  nativeMissingValues?: number;
  normalizedMarkers?: number;
  afterNormalisationTotal?: number;
  afterNormalisationMissingPct?: number;
  imputedTotal?: number;
  deletedMissingTotal?: number;
  deletedRows?: number;
  deletedColumns?: string[];
  processedTotal?: number;
  processedMissingPct?: number;
  remainingMissing?: number;
  strategy?: string;
  strategyLabel?: string;
  approval?: {
    required?: boolean;
    obtained?: boolean;
    approvedBy?: string | null;
    approvedAt?: string | null;
    approvalNote?: string;
    basis?: string;
  };
  indicatorColumns?: string[];
  imputationLog?: MissingValueImputationLog[];
  byColumn?: MissingValueByColumn[];
  newlyIntroducedColumns?: string[];
  resolvedColumns?: string[];
  policy?: string;
  [key: string]: unknown;
}

export interface EtlQualityReport {
  timestamp?: string;
  datasetId?: string;
  versionId?: string;
  rowsBefore?: number | null;
  rowsAfter?: number | null;
  columnsBefore?: number | null;
  columnsAfter?: number | null;
  duplicateCount?: number | null;
  duplicatesDetected?: number | null;
  duplicatesRemoved?: number | null;
  deduplicationEnabled?: boolean;
  rowsRemovedByDeduplication?: number | null;
  rowsPreserved?: boolean;
  columnsPreserved?: boolean;
  rowsDropped?: number;
  columnsDropped?: number;
  medicalOnly?: boolean;
  retainedColumns?: string[];
  medicalColumnsRetained?: string[];
  columnsComparedForDuplicates?: string[];
  missingTokens?: string[];
  missingBeforeByColumn?: Record<string, { missing?: number; missingPct?: number }>;
  missingAfterByColumn?: Record<string, { missing?: number; missingPct?: number }>;
  options?: EtlOptionsSummary;
  preservation?: EtlPreservationSummary;
  majorityCleanup?: unknown;
  dataQuality?: {
    completeness?: DataQualityMetric;
    uniqueness?: DataQualityMetric;
    validity?: DataQualityMetric;
    consistency?: DataQualityMetric;
    overallScoreExcluded?: boolean;
  };
  transformationHistory?: Array<{
    column?: string;
    transformation?: string;
    reason?: string;
    affectedRecords?: number;
    timestamp?: string;
    [key: string]: unknown;
  }>;
  unexpectedDropDetected?: boolean;
  processingSteps?: string[];
  verificationPassed?: boolean;
  excludedColumns?: Array<{ sourceColumn?: string; reason?: string; classification?: string }>;
  missingByColumn?: Record<string, number>;
  errorsByColumn?: Record<string, number>;
  warningsByColumn?: Record<string, number>;
  deduplication?: Record<string, unknown>;
  validation?: Record<string, unknown>;
  normalizations?: Array<Record<string, unknown>>;
  derivedChecks?: Array<Record<string, unknown>>;
  profileIssues?: Array<Record<string, unknown>>;
  unitConversions?: Array<Record<string, unknown>>;
  lineage?: Array<Record<string, unknown>>;
  source?: Record<string, unknown>;
  loadVerification?: Record<string, unknown>;
  verification?: Record<string, unknown>;
  originalRowCount?: number;
  processedRowCount?: number;
  originalColumnCount?: number;
  processedColumnCount?: number;
  originalExactDuplicateRows?: number;
  missingMarkersStandardised?: number;
  missingMarkerRepresentations?: Record<string, number>;
  schemaComparison?: EtlSchemaComparison;
  repeatedIdentifiers?: EtlRepeatedIdentifiers;
  originalChecksumSha256?: string;
  processedChecksumSha256?: string;
  missingValues?: MissingValueReport;
  missingValueAnalysis?: MissingValueAnalysis;
  missingValueAnalysisAfterNormalisation?: MissingValueAnalysis;
  missingValueApproval?: Record<string, unknown>;
  missingValueIndicators?: string[];
}

export interface EtlSchemaChange {
  column?: string;
  before?: string | null;
  after?: string | null;
  changed?: boolean;
  pandasDtypeBefore?: string | null;
  pandasDtypeAfter?: string | null;
}

export interface EtlSchemaComparison {
  originalColumns?: string[];
  processedColumns?: string[];
  addedColumns?: string[];
  removedColumns?: string[];
  renamedColumns?: string[];
  renamedColumnsNote?: string;
  dataTypesBefore?: Record<string, string>;
  dataTypesAfter?: Record<string, string>;
  dataTypeChanges?: EtlSchemaChange[];
  columnsWithChangedType?: string[];
  note?: string;
}

export interface EtlRepeatedIdentifiers {
  status?: string;
  identifierColumns?: string[];
  totalRepeatedRows?: number;
  byColumn?: Record<
    string,
    {
      column?: string;
      evaluated?: number;
      distinctValues?: number;
      repeatedRows?: number;
      repeatedDistinctValues?: number;
      note?: string;
    }
  >;
  note?: string;
}

export interface EtlComparisonDimension {
  label?: string;
  status?: string;
  numerator?: number | null;
  denominator?: number | null;
  percentage?: number | null;
  notEvaluated?: boolean;
  rulesEvaluated?: string[];
  rule?: string;
  formula?: string;
  issues?: DataQualityIssue[];
  statusCounts?: Record<string, number>;
  byColumn?: Record<string, Record<string, unknown>>;
  originalExactDuplicateRows?: number;
}

export type EtlComparisonFormat = 'json' | 'csv' | 'pdf';

export interface EtlTransformationSummary {
  rowsIn?: number | null;
  rowsOut?: number | null;
  errors?: Record<string, number>;
  warnings?: Record<string, number>;
  duplicates?: number | null;
  duplicatesRemoved?: number | null;
  deduplicationReport?: Record<string, unknown>;
  etlQualityReport?: EtlQualityReport;
  rowIssues?: EtlRowIssue[];
  profileIssues?: EtlProfileIssue[];
}

export interface EtlJobListItem {
  id: string;
  datasetId: string;
  datasetTitle: string;
  status: JobStatus;
  progress: number;
  stages: EtlStage[];
  startedAt: string;
  finishedAt: string | null;
  rowsIn: number;
  rowsOut: number;
  currentStage?: string;
  errorMessage?: string | null;
  approvedAt?: string | null;
  approvedBy?: string | null;
  rejectionReason?: string | null;
}

export interface EtlJob extends EtlJobListItem {
  logs: EtlLog[];
  mappings: MappingSuggestion[];
  profile?: EtlProfile;
  transformationSummary?: EtlTransformationSummary;
  etlQualityReport?: EtlQualityReport;
  medicalFilter?: MedicalFilterSummary;
  preservation?: EtlPreservationSummary;
  etlOptions?: EtlOptionsSummary;
}

export type EtlProcessStatus = 'Processing' | 'Completed' | 'Failed';

export interface EtlProcessStage {
  key: string;
  label: string;
  state: 'Queued' | 'Running' | 'Completed' | 'Failed';
  detail: string;
}

export interface EtlProcessLog {
  time: string;
  level: string;
  stage: string;
  message: string;
  details: Record<string, unknown>;
}

export interface EtlProcessOptions {
  medicalOnly?: boolean;
  removeDuplicates?: boolean;
  deduplicateColumns?: string[];
  dropEmptyColumns?: boolean;
  missingValues?: Record<string, unknown> | null;
}

export interface EtlProgressStageDetail {
  key: string;
  label: string;
  status: string;
  startedAt: string | null;
  endedAt: string | null;
  durationSeconds: number | null;
  workUnit: string | null;
  workCompleted: number;
  workTotal: number | null;
  speedPerSecond: number | null;
  indeterminate: boolean;
  message: string | null;
  operation: string;
}

export interface EtlProgressDetails {
  stageKey: string;
  stageLabel: string;
  stageStatus: string;
  operation: string;
  message: string;
  stageIndeterminate: boolean;
  overallProgress: number;
  completedWorkUnits: number;
  totalWorkUnits: number;
  rowsPerSecond: number | null;
  bytesPerSecond: number | null;
  elapsedSeconds: number;
  etaSeconds: number | null;
  etaState: 'calculating' | 'estimating' | 'reliable' | 'almost_complete';
  lastUpdatedAt: string | null;
  startedAt: string | null;
  completedAt: string | null;
  stages: EtlProgressStageDetail[];
}

export interface EtlProcessJobListItem {
  id: string;
  title: string;
  originalFilename: string;
  fileFormat: FileFormat;
  status: EtlProcessStatus;
  currentStage: string;
  progress: number;
  rowsIn: number;
  rowsOut: number;
  columnsIn: number;
  columnsOut: number;
  startedAt: string;
  finishedAt: string | null;
  createdAt: string;
  errorMessage: string | null;
  repositoryDatasetId: string | null;
  availableFormats: string[];
  stages: EtlProcessStage[];
  progressStageKey?: string | null;
  progressStageLabel?: string | null;
  progressStageStatus?: string | null;
  progressStageStartedAt?: string | null;
  progressLastUpdatedAt?: string | null;
  progressDetails?: Partial<EtlProgressDetails> | null;
  activityState?: string;
  activityMessage?: string | null;
  workerAlive?: boolean | null;
}

export interface EtlProcessJob extends EtlProcessJobListItem {
  checksumSha256: string;
  processedChecksumSha256: string | null;
  options: EtlProcessOptions;
  logs: EtlProcessLog[];
  summary: Record<string, unknown>;
  etlQualityReport: Record<string, unknown>;
}

export interface EtlProcessListResponse {
  items: EtlProcessJobListItem[];
  total: number;
  page: number;
  pageSize: number;
}

export interface EtlProcessPreview {
  columns: string[];
  rows: Record<string, string>[];
  rowCount: number;
  columnCount: number;
  truncated: boolean;
}

export interface EtlProcessReport {
  jobId: string;
  title: string;
  originalFilename: string;
  fileFormat: FileFormat;
  status: EtlProcessStatus;
  createdAt: string;
  finishedAt: string | null;
  checksumSha256: string;
  processedChecksumSha256: string | null;
  options: EtlProcessOptions;
  summary: Record<string, unknown>;
  etlQualityReport: Record<string, unknown>;
  logs: EtlProcessLog[];
}

export type RequestStatus = 'Pending' | 'Approved' | 'Rejected' | 'Withdrawn';

export interface AccessRequest {
  id: string;
  datasetId: string;
  datasetTitle: string;
  requester: string;
  role: Role;
  organisation: string;
  purpose: string;
  projectTitle: string;
  requestedAt: string;
  status: RequestStatus;
  decidedAt: string | null;
  reviewer: string | null;
  decisionNote: string | null;
  direction: 'Incoming' | 'Outgoing';
}

export interface ColumnProfile {
  name: string;
  inferredType: 'Numeric' | 'Date' | 'Boolean' | 'Text' | 'Empty' | 'Mixed';
  missing: number;
  missingPct: number;
  uniqueSample: number;
  sampleValues: string[];
}

export interface ExtractPreview {
  sheetName: string;
  rowCount: number;
  columnCount: number;
  missingCells: number;
  missingPct: number;
  duplicateRows: number;
  duplicatePct: number;
  columns: ColumnProfile[];
  previewRows: Record<string, unknown>[];
}

export interface UploadPayload {
  file?: File;
  format?: FileFormat;
  generatedDatasetId?: string;
  title: string;
  description: string;
  domain: string;
  access: AccessLevel;
  visibility: DatasetVisibility;
  tags: string[];
  ageRange: string;
  studyDesign: string;
  license: string;
  labelColumn: string | null;
  researchTask: string;
  medicalOnly?: boolean;
  removeDuplicates?: boolean;
  deduplicateColumns?: string[];
  dropEmptyColumns?: boolean;
}

export interface UploadMetadata {
  title: string;
  description: string;
  domain: Domain;
  access: AccessLevel;
  visibility: DatasetVisibility;
  tags: string[];
  ageRange: string;
  geography: string;
  studyDesign: string;
  license: string;
  ethicsApproved: boolean;
  dataDictionaryAvailable: boolean;
  intendedTasks: string[];
  labelColumn: string;
}

export interface CurrentUser {
  id: string;
  name: string;
  email: string;
  phone?: string | null;
  publicUserId: string;
  bio?: string;
  role: Role;
  organisation: string;
  title: string;
}

export interface PublicUserSummary {
  publicUserId: string;
  fullName: string;
  bio: string;
  followersCount: number;
  followingCount: number;
  isFollowing: boolean;
}

export interface PublicUserProfile extends PublicUserSummary {
  joinedAt: string;
  publicDatasetsCount: number;
  isFollowedByTarget: boolean;
}

export interface FollowStatus {
  publicUserId: string;
  isFollowing: boolean;
  followersCount: number;
}

export interface UserSearchPage {
  items: PublicUserSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface UserListPage extends UserSearchPage {}

export interface PublicProfileDataset {
  id: string;
  title: string;
  description: string;
  domain: string;
  status: string;
  owner: string;
  records: number;
  columns: number;
  createdAt: string;
  isPublic: boolean;
  downloadable: boolean;
}

export interface PublicDatasetPage {
  items: PublicProfileDataset[];
  total: number;
  limit: number;
  offset: number;
}

export interface SynthMedSourceDataset {
  id: string;
  datasetName: string;
  description: string;
  originalFilename: string;
  fileFormat: FileFormat;
  fileSizeBytes: number;
  uploadDate: string;
  uploadedBy: string;
  uploadStatus: string;
  checksumSha256: string;
  rowCount: number;
  columnCount: number;
}

export type SynthMedModelName = 'CTGAN' | 'TVAE' | 'GaussianCopula';

export type SynthMedEngineName =
  | SynthMedModelName
  | 'MedicalNumericalPerturbation'
  | 'RowAlignedPerturbation';

export type SynthMedModelChoice = SynthMedModelName | 'AUTO';

export type SynthMedGenerationStrategy = 'StrictSourceAligned' | 'DistributionBased';

export type SynthMedGenerationMode = 'Unconditional' | 'Conditional';

export interface SynthMedModelCapability {
  model: SynthMedModelName;
  sdvClass: string;
  samplingApi: string;
  conditionalSampling: boolean;
  multipleConditions: boolean;
  exactEquality: boolean;
  rangeOperators: boolean;
  primaryKeyConditions: boolean;
  missingValueConditions: boolean;
  unconditionalSampling?: boolean;
  implemented?: boolean;
  sdvVersion?: string;
  samplingStrategy: string;
  notes: string[];
}

export interface SynthMedModelsResponse {
  models: SynthMedModelCapability[];
  sdvVersion: string;
  message: string;
}

export interface SynthMedEligibleColumn {
  name: string;
  sdtype: string;
  missingCount: number;
  uniqueCount: number;
}

export interface SynthMedIneligibleColumn {
  name: string;
  reason: string;
}

export interface SynthMedDatasetColumns {
  sourceDatasetId: string;
  totalColumns: number;
  eligibleColumns: SynthMedEligibleColumn[];
  ineligibleColumns: SynthMedIneligibleColumn[];
  numericalColumns: string[];
  categoricalColumns: string[];
  booleanColumns: string[];
  datetimeColumns: string[];
  potentialIdentifierColumns: string[];
  approvedOutputColumns?: string[];
  numericRangeColumns?: string[];
  numericRangeDetection?: Record<string, unknown>;
  generationReady: boolean;
  guidance: string;
}

export type SynthMedConditionOperator = 'eq';

export interface SynthMedCondition {
  column: string;
  operator: SynthMedConditionOperator;
  value: string | number | boolean;
  numRows: number;
}

export interface SynthMedConditionValidationRequest {
  sourceDatasetId: string;
  model: SynthMedModelChoice;
  generationStrategy?: SynthMedGenerationStrategy;
  conditions: SynthMedCondition[];
  recordCount?: number | null;
  selectedColumns?: string[] | null;
  identifierColumns: string[];
  primaryKey: string | null;
  categoricalColumns: string[];
  numericalColumns: string[];
  preserveMissingness: boolean;
  categoricalValues?: Record<string, string[]>;
  numericRanges?: Record<string, { min?: number | null; max?: number | null }>;
  convertNumericRanges?: boolean;
  generationProfile?: SynthMedGenerationProfile;
  clinicalVariables?: SynthMedClinicalVariable[];
  referenceOverrides?: SynthMedReferenceOverride[];
  diseaseRules?: SynthMedClinicalRule[];
  approvedOutputColumns?: string[];
  enforceStrictSchema?: boolean;
  maxSamplingAttempts?: number;
  sourcePreservingMode?: boolean;
  ageToleranceYears?: number;
}

export interface SynthMedConditionValidationResponse {
  valid: boolean;
  model: string;
  modelSelection?: Record<string, unknown>;
  capabilities: SynthMedModelCapability;
  eligibleColumns: SynthMedEligibleColumn[];
  ineligibleColumns: SynthMedIneligibleColumn[];
  normalizedConditions: Record<string, unknown>[];
  samplingPlan: Record<string, unknown>[];
  errors: string[];
  warnings: string[];
  numericRangeConversions?: Record<string, unknown>;
}

export interface SynthMedConditionResult {
  index: number;
  column: string;
  operator: string;
  requestedValue: unknown;
  requestedRows: number;
  totalGeneratedRecords: number;
  satisfyingRecords: number;
  nonSatisfyingRecords: number;
  satisfactionPercentage: number;
}

export interface SynthMedConditionCohort {
  index: number;
  mode: string;
  conditions: { column: string; operator: string; value: unknown }[];
  requestedRows: number;
  totalGeneratedRecords: number;
  satisfyingRecords: number;
  nonSatisfyingRecords: number;
  satisfactionPercentage: number;
  passed: boolean;
}

export interface SynthMedConditionSummary {
  requestedConditions?: number;
  totalGeneratedRecords: number;
  satisfyingRecords: number;
  nonSatisfyingRecords: number;
  satisfactionPercentage: number;
}

export interface SynthMedConditionSatisfaction {
  method?: string;
  conditional?: boolean;
  requestedConditions?: SynthMedCondition[];
  conditions?: SynthMedConditionResult[];
  cohorts?: SynthMedConditionCohort[];
  combined?: SynthMedConditionSummary;
  generatedRecordCount?: number;
  expectedRecordCount?: number;
  recordCountMatches?: boolean;
  allConditionsSatisfied?: boolean;
  passed?: boolean;
  limitations?: string[];
}

export interface SynthMedGeneratedEvaluationSummary {
  generatedDatasetId: string;
  generationMode: SynthMedGenerationMode;
  selectedModel: SynthMedEngineName;
  availableReports: string[];
  quality?: Record<string, unknown> | null;
  privacy?: Record<string, unknown> | null;
  conditions: SynthMedConditionSatisfaction | null;
  clinical?: SynthMedClinicalReportBundle | null;
  generationProfile?: SynthMedGenerationProfile;
  sourcePreservation?: SynthMedSourcePreservationReport | Record<string, unknown> | null;
  validationStatus?: string;
  limitations: string[];
}

export interface SynthMedUtilityTrainTestSplit {
  testSize: number;
  randomSeed: number;
  stratify: boolean;
}

export interface SynthMedUtilityEvaluationCreatePayload {
  sourceDatasetId: string;
  generatedDatasetId: string;
  evaluationName?: string;
  evaluationType?: 'TSTR' | 'TRTR' | 'BOTH';
  modelName:
    | 'LogisticRegression'
    | 'RandomForestClassifier'
    | 'DecisionTreeClassifier'
    | 'GradientBoostingClassifier'
    | 'LinearRegression'
    | 'Ridge'
    | 'RandomForestRegressor'
    | 'GradientBoostingRegressor';
  targetColumn: string;
  featureColumns?: string[];
  trainTestSplit?: Partial<SynthMedUtilityTrainTestSplit>;
  preprocessing?: Record<string, unknown>;
}

export interface SynthMedUtilityEvaluation {
  id: string;
  sourceDatasetId: string;
  generatedDatasetId: string;
  status: string;
  evaluationName: string;
  evaluationType: string;
  modelName: string;
  targetColumn: string;
  featureColumns: string[];
  trainTestSplit: Record<string, unknown>;
  preprocessing: Record<string, unknown>;
  metrics: Record<string, unknown>;
  comparison: Record<string, unknown>;
  warnings: string[];
  reportAvailable: boolean;
  reportCsvAvailable: boolean;
  reportPdfAvailable: boolean;
  error: string;
  createdAt: string;
  startedAt: string;
  completedAt: string;
  report?: Record<string, unknown> | null;
}

export interface SynthMedGeneratedMetadata {
  model?: string;
  modelName?: string;
  generationMode?: string;
  requestedConditions?: SynthMedCondition[];
  conditionSatisfaction?: SynthMedConditionSatisfaction;
  generationDurationSeconds?: number | null;
  recordCount?: number;
  generationProfile?: SynthMedGenerationProfile;
  clinicalValidation?: SynthMedClinicalValidationReport;
  schemaValidation?: SynthMedSchemaValidation;
  rejectionSampling?: SynthMedRejectionSampling;
  clinicalVariables?: SynthMedClinicalVariable[];
  referenceOverrides?: SynthMedReferenceOverride[];
  diseaseRules?: SynthMedClinicalRule[];
  approvedOutputColumns?: string[];
  excludedOutputColumns?: string[];
  status?: string;
}

export interface SynthMedGeneratedDataset {
  id: string;
  sourceDatasetId: string;
  datasetName: string;
  sourceDatasetName: string;
  generationMethod: string;
  generationMode?: SynthMedGenerationMode;
  selectedModel?: SynthMedEngineName;
  recordCount: number;
  columnCount: number;
  generationDate: string;
  fileFormat: FileFormat;
  fileSizeBytes: number;
  fileName: string;
  status: string;
  repositoryRegistrationStatus?: string;
  repositoryDatasetId?: string | null;
  repositoryDatasetTitle?: string | null;
}

export interface SynthMedGeneratedDatasetDeleteResponse {
  generatedDatasetId: string;
  deletedFiles: number;
  message: string;
}

export interface SynthMedDownloads {
  sources: SynthMedSourceDataset[];
  generated: SynthMedGeneratedDataset[];
}

export type SynthMedGenerationStatus =
  | 'Queued'
  | 'Preprocessing'
  | 'Training'
  | 'Generating'
  | 'Validating'
  | 'Evaluating'
  | 'Completed'
  | 'Failed'
  | 'Cancelled';

export type SynthMedColumnKind = 'numerical' | 'categorical' | 'datetime' | 'boolean' | 'unknown';

export interface SynthMedColumnAnalysis {
  name: string;
  dtype: string;
  kind: SynthMedColumnKind;
  missingCount: number;
  missingPercentage: number;
  uniqueCount: number;
  constant: boolean;
  potentialIdentifier: boolean;
  quasiIdentifier: boolean;
}

export interface SynthMedGenerationAnalysis {
  sourceDatasetId: string;
  datasetName: string;
  originalFilename: string;
  totalRecords: number;
  totalColumns: number;
  columns: SynthMedColumnAnalysis[];
  numericalColumns: string[];
  categoricalColumns: string[];
  datetimeColumns: string[];
  booleanColumns: string[];
  potentialIdentifierColumns: string[];
  quasiIdentifierColumns: string[];
  constantColumns: string[];
  approvedOutputColumns: string[];
  numericRangeColumns?: string[];
  numericRangeDetection?: Record<string, unknown>;
  excludedColumnNames: string[];
  medicalFilter?: MedicalFilterSummary;
  automaticModel?: SynthMedModelName;
  automaticModelReason?: string;
  modelSelection?: Record<string, unknown>;
  duplicateRecords: number;
  generationReady: boolean;
  guidance: string;
}

export type SynthMedGenerationProfile = 'Standard' | 'NormalRange' | 'ClinicalDistribution';

export interface SynthMedClinicalVariable {
  column: string;
  measurement: string;
  unit?: string;
  context?: string;
  referenceKey?: string;
  ageColumn?: string;
  sexColumn?: string;
  pregnantColumn?: string;
  ageYears?: number | null;
  sex?: string;
  pregnant?: boolean | null;
  enabled?: boolean;
}

export interface SynthMedReferenceOverride {
  key: string;
  active?: boolean;
  lower?: number | null;
  upper?: number | null;
  plausibleLower?: number | null;
  plausibleUpper?: number | null;
  approvalStatus?: 'Approved' | 'PendingReview' | 'Unavailable';
  sourceOrganization?: string;
  sourceUrl?: string;
  citation?: string;
  version?: string;
  date?: string;
}

export interface SynthMedClinicalRule {
  disease: string;
  column: string;
  min?: number | null;
  max?: number | null;
  source?: string;
  reviewed?: boolean;
}

export interface SynthMedMedicalProfileColumn {
  originalName: string;
  standardisedName: string;
  role: string;
  kind: string;
  unit: string;
  unitEvidence: string;
  requiresUnitConfirmation: boolean;
  potentialIdentifier: boolean;
  approved: boolean;
  note: string;
}

export interface SynthMedMedicalProfile {
  sourceDatasetId?: string;
  datasetName?: string;
  totalColumns: number;
  columns: SynthMedMedicalProfileColumn[];
  demographicColumns: string[];
  diseaseColumns: string[];
  diseaseLevelColumns: string[];
  clinicalMeasurementColumns: string[];
  columnsRequiringConfirmation: string[];
  excludedIdentifierColumns: string[];
  approvedOutputColumns: string[];
  warnings: string[];
  limitations: string[];
}

export interface SynthMedClinicalReference {
  key: string;
  measurement: string;
  unit: string;
  population: string;
  context: string;
  sourceOrganization: string;
  sourceUrl: string;
  citation: string;
  version: string;
  date: string;
  approvalStatus: 'Approved' | 'PendingReview' | 'Unavailable';
  available: boolean;
  lower?: number | null;
  upper?: number | null;
  lowerInclusive?: boolean;
  upperInclusive?: boolean;
  plausibleLower?: number | null;
  plausibleUpper?: number | null;
  reason?: string;
  notes?: string[];
}

export interface SynthMedClinicalValidationReport {
  method?: string;
  generationProfile?: string;
  totalRecords?: number;
  classificationCounts?: Record<string, number>;
  variables?: Record<string, unknown>[];
  relationships?: Record<string, unknown>[];
  diseaseConsistency?: Record<string, unknown>[];
  warnings?: string[];
  limitations?: string[];
}

export interface SynthMedSchemaValidation {
  passed: boolean;
  errors: string[];
  approvedColumns?: string[];
  prohibitedIdentifierColumns?: string[];
  unapprovedColumns?: string[];
}

export interface SynthMedRejectionSampling {
  method?: string;
  generationProfile?: SynthMedGenerationProfile;
  attempts?: number;
  maxAttempts?: number;
  sampledRecords?: number;
  acceptedRecords?: number;
  rejectedRecords?: number;
  rejectionCounts?: Record<string, number>;
  limitations?: string[];
}

export interface SynthMedClinicalReportBundle {
  clinicalValidation: SynthMedClinicalValidationReport;
  schemaValidation: SynthMedSchemaValidation;
  rejectionSampling: SynthMedRejectionSampling;
}

export interface SynthMedClinicalReferencesResponse {
  references: SynthMedClinicalReference[];
  count: number;
  message?: string;
}

export interface SynthMedMedicalProfileResponse {
  sourceDatasetId: string;
  datasetName: string;
  profile: SynthMedMedicalProfile;
  message?: string;
}

export interface SynthMedSourceClinicalValidationResponse {
  sourceDatasetId: string;
  generatedDatasetId?: string;
  generationProfile: SynthMedGenerationProfile;
  report: SynthMedClinicalValidationReport;
  schemaValidation: SynthMedSchemaValidation;
  warnings?: string[];
}

export interface SynthMedGenerationStartPayload {
  sourceDatasetId: string;
  datasetName: string;
  model: SynthMedModelChoice;
  generationStrategy: SynthMedGenerationStrategy;
  generationMode: SynthMedGenerationMode;
  conditions: SynthMedCondition[];
  selectedColumns: string[];
  categoricalColumns: string[];
  numericalColumns: string[];
  identifierColumns: string[];
  primaryKey: string | null;
  seed: number | null;
  epochs: number;
  batchSize: number;
  recordCount: number;
  preserveMissingness: boolean;
  convertNumericRanges?: boolean;
  generationProfile?: SynthMedGenerationProfile;
  enforceStrictSchema?: boolean;
  approvedOutputColumns?: string[];
  clinicalVariables?: SynthMedClinicalVariable[];
  referenceOverrides?: SynthMedReferenceOverride[];
  diseaseRules?: SynthMedClinicalRule[];
  maxSamplingAttempts?: number;
  sourcePreservingMode?: boolean;
  ageToleranceYears?: number;
  numericTolerances?: Record<string, number>;
  numericTolerance?: number;
  numericTolerancePercent?: number;
}

export interface SynthMedSourcePreservationReport {
  enabled: boolean;
  mode?: string;
  method?: string;
  status?: string;
  generationStrategy?: SynthMedGenerationStrategy;
  finalValidationStatus?: string;
  protectedCategoricalMismatchCount?: number;
  duplicateSourceCorrespondenceCount?: number;
  regenerationAttemptCount?: number;
  bmiConsistency?: Record<string, unknown>;
  sourceRecordCount?: number;
  generatedRecordCount?: number;
  selectedSourceRecordCount?: number;
  genderMismatchCount?: number;
  ageViolationCount?: number;
  diseaseMismatchCount?: number;
  diseaseLevelMismatchCount?: number;
  numericViolations?: Record<string, number>;
  numericViolationCount?: number;
  missingRecordCount?: number;
  extraRecordCount?: number;
  rowOrderMismatchCount?: number;
  rejectedRecordCount?: number;
  regenerationAttempts?: number;
  sourceValueRestorations?: Record<string, number>;
  restoredValueCount?: number;
  recordLevelValidation?: Record<string, unknown>;
  ageToleranceYears?: number;
  ageColumn?: string | null;
  originalAgeDistribution?: Record<string, unknown>;
  generatedAgeDistribution?: Record<string, unknown>;
  ageDeviation?: Record<string, unknown>;
  ageWithinTolerance?: Record<string, unknown>;
  genderPreservation?: Record<string, unknown>;
  diseasePreservation?: Record<string, unknown>;
  diseaseLevelPreservation?: Record<string, unknown>;
  medicalMeasurementDistributionDifferences?: Record<string, unknown>[];
  validationFailures?: string[];
  validationWarnings?: string[];
  notes?: string[];
}

export interface SynthMedGenerationJob {
  id: string;
  sourceDatasetId: string;
  generatedDatasetId: string;
  status: SynthMedGenerationStatus;
  progressPercent: number;
  progressOperation: string;
  modelName: string;
  modelSelection?: Record<string, unknown>;
  generationStrategy?: SynthMedGenerationStrategy;
  generationStrategyLabel?: string;
  generationMode: SynthMedGenerationMode;
  selectedModel: SynthMedEngineName;
  epochs: number;
  batchSize: number;
  seed: number | null;
  requestedRecordCount: number;
  generatedRecordCount: number;
  trainingDurationSeconds: number | null;
  conditions: SynthMedCondition[];
  conditionValidation: SynthMedConditionValidationResponse | Record<string, unknown>;
  conditionSatisfaction: SynthMedConditionSatisfaction | Record<string, unknown>;
  createdAt: string;
  startedAt: string;
  completedAt: string;
  error: string;
  config: Record<string, unknown>;
  generationProfile?: SynthMedGenerationProfile;
  clinicalValidation?: SynthMedClinicalValidationReport;
  schemaValidation?: SynthMedSchemaValidation;
  sourcePreservingMode?: boolean;
  ageToleranceYears?: number;
  validationStatus?: string;
  sourcePreservation?: SynthMedSourcePreservationReport | Record<string, unknown>;
  sourceIdentity?: Record<string, unknown>;
  artifactVerification?: Record<string, unknown>;
}

export interface SynthMedGeneratedDatasetDetail extends SynthMedGeneratedDataset {
  generationJobId: string;
  modelName: string;
  modelSelection?: Record<string, unknown>;
  generationStrategy?: SynthMedGenerationStrategy;
  generationStrategyLabel?: string;
  generationMode?: SynthMedGenerationMode;
  selectedModel?: SynthMedEngineName;
  trainingDurationSeconds: number | null;
  availableFormats: FileFormat[];
  reportTypes: string[];
  trainingConfig: {
    model?: SynthMedEngineName;
    generationStrategy?: SynthMedGenerationStrategy;
    generationStrategyLabel?: string;
    samplingStrategy?: string;
    epochs: number | null;
    batchSize: number | null;
    seed: number | null;
    preserveMissingness: boolean;
    includedColumns: string[];
    sourcePreservingMode?: boolean;
    ageToleranceYears?: number;
  };
  conditions: SynthMedCondition[];
  conditionSatisfaction: SynthMedConditionSatisfaction | Record<string, unknown>;
  generationProfile?: SynthMedGenerationProfile;
  clinicalValidation?: SynthMedClinicalValidationReport;
  schemaValidation?: SynthMedSchemaValidation;
  sourcePreservingMode?: boolean;
  ageToleranceYears?: number;
  validationStatus?: string;
  sourcePreservation?: SynthMedSourcePreservationReport | Record<string, unknown>;
  sourceIdentity?: Record<string, unknown>;
  artifactVerification?: Record<string, unknown>;
}

export interface SynthMedGeneratedPreview {
  generatedDatasetId: string;
  columns: string[];
  rows: Record<string, unknown>[];
  totalRecords: number;
  page: number;
  pageSize: number;
}

export interface SynthMedEvaluationReport {
  id: string;
  generatedDatasetId: string;
  reportType: string;
  method: string;
  score: number | null;
  report: Record<string, unknown>;
  createdAt: string;
  generationMode?: SynthMedGenerationMode;
  selectedModel?: SynthMedEngineName;
  conditions?: SynthMedCondition[];
}

export interface SynthMedExportResponse {
  generatedDatasetId: string;
  format: FileFormat;
  fileName: string;
}

export interface SynthMedGeneratedDatasetRegisterPayload {
  title: string;
  description: string;
  domain: Domain;
  access: AccessLevel;
  visibility: DatasetVisibility;
  tags: string[];
  ageRange: string;
  geography: string;
  studyDesign: string;
  license: string;
  ethicsApproved: boolean;
  dataDictionaryAvailable: boolean;
  intendedTasks: string[];
  labelColumn: string;
  researchTask: string;
}

export interface SynthMedRegisterResponse {
  dataset: Dataset;
  message: string;
}

export interface SynthMedComparisonCreatePayload {
  sourceDatasetId: string;
  generatedDatasetId: string;
  name: string;
}

export interface SynthMedComparisonChartPoint {
  bucket?: string;
  category?: string;
  original: number;
  synthetic: number;
}

export interface SynthMedComparisonChart {
  column: string;
  kind: 'numerical' | 'categorical' | string;
  title: string;
  points: SynthMedComparisonChartPoint[];
}

export interface SynthMedComparisonColumnMetric {
  name: string;
  sourceKind: string;
  syntheticKind: string;
  shared: boolean;
  similarity: number | null;
  rawSimilarity?: number | null;
  metric: string;
  metricRationale?: string;
  normalization?: Record<string, unknown> | null;
  sourceMissingPercentage: number;
  syntheticMissingPercentage: number;
  sourceUniqueCount: number;
  syntheticUniqueCount: number;
  normalizedSourceUniqueCount?: number | null;
  normalizedSyntheticUniqueCount?: number | null;
  sourceStats: Record<string, unknown>;
  syntheticStats: Record<string, unknown>;
}

export interface SynthMedComparisonSummary {
  sourceRows: number;
  syntheticRows: number;
  rowDifference: number;
  sourceColumns: number;
  syntheticColumns: number;
  sharedColumns: number;
  onlySourceColumns: string[];
  onlySyntheticColumns: string[];
  comparedColumns: string[];
  comparedColumnCount?: number | null;
  evaluatedColumnCount?: number | null;
  skippedColumns: { column: string; reason: string }[];
  overallSimilarity: number | null;
  rawOverallSimilarity?: number | null;
  numericSimilarity: number | null;
  categoricalSimilarity: number | null;
  missingnessDeltaPercentage: number | null;
}

export interface SynthMedComparisonListItem {
  id: string;
  name: string;
  sourceDatasetId: string;
  sourceDatasetName: string;
  generatedDatasetId: string;
  generatedDatasetName: string;
  summary: SynthMedComparisonSummary;
  createdAt: string;
  createdBy: string;
  reportAvailable: boolean;
  generatedMetadata?: SynthMedGeneratedMetadata;
}

export interface SynthMedComparisonCheckSummary {
  evaluatedChecks: number;
  passedChecks: number;
  failedChecks: number;
  notEvaluatedChecks: number;
  checks: { name: string; status: string; reason?: string; failedRecords?: number }[];
  warningExplanations: string[];
  clinicalValidityAssessed: boolean;
}

export interface SynthMedComparisonClinical {
  generationProfile: string;
  sourceMedicalProfile: Record<string, unknown>;
  syntheticMedicalProfile: Record<string, unknown>;
  sourceValidation: SynthMedClinicalValidationReport;
  syntheticValidation: SynthMedClinicalValidationReport;
  sourceCheckSummary?: SynthMedComparisonCheckSummary;
  syntheticCheckSummary?: SynthMedComparisonCheckSummary;
  clinicalValidityAssessed?: boolean;
  schemaValidation: SynthMedSchemaValidation;
  rejectionSampling: SynthMedRejectionSampling;
  sourcePreservation?: SynthMedSourcePreservationReport | Record<string, unknown>;
  limitations: string[];
}

export interface SynthMedPrivacyEvaluationSummary {
  differentialPrivacyImplemented?: boolean;
  differentialPrivacyStatus?: string;
  privacyEvaluationPerformed?: boolean;
  status?: string;
  headline?: string;
  sourceAlignedWarning?: string;
  membershipInferenceEvaluated?: boolean;
  attributeInferenceEvaluated?: boolean;
  method?: string | null;
  exactOverlapRecords?: number | null;
  exactOverlapPercentage?: number | null;
  syntheticDuplicateRecords?: number | null;
  realDuplicateRecords?: number | null;
  nearestNeighbourDistance?: { minimum?: number | null; median?: number | null; p90?: number | null; threshold?: number; suspiciousRecords?: number } | null;
  newRowSynthesisScore?: number | null;
  newRowSynthesisError?: string | null;
  riskyColumns?: { identifiers?: string[]; quasiIdentifiers?: string[] };
  warnings?: string[];
  limitations?: string[];
  note?: string;
}

export interface SynthMedClinicalValidationSummary {
  clinicalValidityAssessed?: boolean;
  status?: string;
  assessmentNote?: string;
  passedChecks?: number;
  failedChecks?: number;
  warningChecks?: number;
  notEvaluatedChecks?: number;
  syntheticPassedChecks?: number;
  syntheticFailedChecks?: number;
  syntheticWarningChecks?: number;
  syntheticNotEvaluatedChecks?: number;
  checkDetails?: { name: string; status: string; requiredColumns?: string[]; rule?: string; reason?: string; failedRecords?: number }[];
  warnings?: { status?: string; message: string; requiredColumns?: string[] }[];
  schemaValidationPassed?: boolean;
  schemaValidationNote?: string;
  structuralValidationDistinction?: string;
  limitations?: string[];
}

export interface SynthMedColumnClassificationSummary {
  column: string;
  dataType?: string;
  detectedKind?: string;
  semanticCategory?: string;
  standardisedName?: string;
  classificationConfidence?: string;
  classificationReason?: string;
  classificationSource?: string;
  approvedForOutput?: boolean;
  approvalSource?: string;
  approvedForComparison?: boolean;
  comparisonStatus?: string;
  excluded?: boolean;
  exclusionReason?: string;
  requiresResearcherReview?: boolean;
  reviewNote?: string;
}

export interface SynthMedComparisonDetail extends SynthMedComparisonListItem {
  method: string;
  columns: SynthMedComparisonColumnMetric[];
  charts: SynthMedComparisonChart[];
  limitations: string[];
  comparisonNormalization?: {
    applied?: boolean;
    rules?: string[];
    columns?: Record<
      string,
      {
        applied?: boolean;
        type?: string;
        rule?: string;
        reason?: string;
        caveat?: string;
        mappedValues?: number;
        unmappedValues?: number;
        missingValues?: number;
        totalSyntheticValues?: number;
        intervals?: string[];
        intervalBounds?: { label: string; lower: number; upper: number; inclusive: boolean }[];
        inclusivity?: string;
        mappingRule?: string;
        rawComparisonRetained?: boolean;
      }
    >;
    intervalInclusivity?: string;
    ordinalPolicy?: string;
    overallFormula?: string;
  };
  clinical?: SynthMedComparisonClinical | null;
  privacy?: SynthMedPrivacyEvaluationSummary;
  clinicalValidation?: SynthMedClinicalValidationSummary;
  columnClassification?: SynthMedColumnClassificationSummary[];
  methodology?: Record<string, string>;
}

export interface DatasetVersionRecord {
  id: string;
  versionNumber: number;
  versionLabel: string;
  kind: string;
  recordCount: number;
  columnCount: number;
  createdAt: string;
  creator: string;
  checksumSha256: string;
  isCurrent: boolean;
  rawFilePath: string;
  processedFilePath: string;
  parentVersionId: string | null;
  transformationHistory: Record<string, unknown>[];
  validationSummary: Record<string, unknown>;
  fileAvailable: boolean;
  note?: string;
  datasetSchema?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
}

export interface DatasetVersionsResponse {
  datasetId: string;
  datasetName: string;
  datasetType: string;
  ownerId: string;
  currentVersion: string;
  totalVersions: number;
  lastUpdatedAt: string;
  versions: DatasetVersionRecord[];
}

export interface DatasetLineageEvent {
  id: string;
  eventType: string;
  parentResourceType: string;
  parentResourceId: string;
  childResourceType: string;
  childResourceId: string;
  metadata: Record<string, unknown>;
  createdAt: string;
  sourceDatasetId?: string | null;
  generatedDatasetId?: string | null;
}

export interface DatasetLineageResponse {
  datasetId: string;
  events: DatasetLineageEvent[];
}

export interface VersionDtypeChange {
  column?: string;
  dtypeA?: string;
  dtypeB?: string;
  [key: string]: unknown;
}

export interface VersionSchemaDiff {
  added: string[];
  removed: string[];
  common: string[];
  dtypeChanges: VersionDtypeChange[];
}

export interface VersionComparisonBase {
  metadata: Record<string, unknown>;
  schema: VersionSchemaDiff;
  missing: {
    a?: Record<string, unknown>;
    b?: Record<string, unknown>;
    deltas?: Record<string, Record<string, unknown>>;
  };
  distributions: Record<string, Record<string, unknown>>;
  transformHistory: { a?: unknown; b?: unknown };
  validation: { a?: Record<string, unknown>; b?: Record<string, unknown> };
  privacy?: Record<string, unknown>;
  utility?: Record<string, unknown>;
}

export interface DatasetVersionComparison extends VersionComparisonBase {
  datasetId?: string;
  versionA: DatasetVersionRecord;
  versionB: DatasetVersionRecord;
  generatedResources?: { a?: unknown; b?: unknown };
}

export interface SynthMedVersionResponse {
  id: string;
  ownerId: string;
  datasetKind: string;
  sourceDatasetId: string | null;
  generatedDatasetId: string | null;
  parentVersionId: string | null;
  versionNumber: number;
  versionLabel: string;
  isActive: boolean;
  datasetName: string;
  fileFormat: string;
  storedPath: string;
  checksumSha256: string;
  fileSizeBytes: number;
  recordCount: number;
  columnCount: number;
  datasetSchema: Record<string, unknown>;
  missingSummary: Record<string, unknown>;
  distributionSummary: Record<string, unknown>;
  transformHistory: Record<string, unknown>[];
  validationSummary: Record<string, unknown>;
  metadata: Record<string, unknown>;
  restoredFromVersionId: string | null;
  createdAt: string;
  updatedAt: string;
  logicalDatasetId?: string | null;
}

export interface SynthMedLineageEvent {
  id: string;
  eventType: string;
  parentResourceType: string;
  parentResourceId: string;
  childResourceType: string;
  childResourceId: string;
  sourceDatasetId: string | null;
  generatedDatasetId: string | null;
  metadata: Record<string, unknown>;
  createdAt: string;
}

export interface SynthMedDatasetLineageResponse {
  datasetId: string;
  versions: SynthMedVersionResponse[];
  lineage: SynthMedLineageEvent[];
}

export interface SynthMedVersionComparison extends VersionComparisonBase {
  datasetId?: string;
  versionA: SynthMedVersionResponse;
  versionB: SynthMedVersionResponse;
  generatedResources?: { a?: unknown; b?: unknown };
}

export interface SynthMedConfigSnapshot {
  id: string;
  ownerId: string;
  sourceDatasetId: string | null;
  jobId: string | null;
  modelName: string;
  config: Record<string, unknown>;
  configHash: string;
  isImmutable: boolean;
  createdAt: string;
}

export interface SynthMedExperimentResponse {
  id: string;
  ownerId: string;
  name: string;
  description: string;
  status: string;
  sourceDatasetId: string | null;
  sourceVersionId: string | null;
  generatedDatasetId: string | null;
  generatedVersionId: string | null;
  generationJobId: string | null;
  configurationSnapshotId: string | null;
  comparisonId: string | null;
  utilityEvaluationId: string | null;
  notes: string;
  metadata: Record<string, unknown>;
  configurationSnapshot: SynthMedConfigSnapshot | null;
  lineage: SynthMedLineageEvent[];
  privacyReport: {
    available: boolean;
    id: string | null;
    method: string;
    score: unknown;
    reportAvailable: boolean;
    createdAt: string;
  };
  utilityEvaluation: {
    available: boolean;
    id: string | null;
    status: string;
    evaluationType: string;
    modelName: string;
    targetColumn: string;
    taskType: string | null;
    metrics: Record<string, unknown>;
    comparison: Record<string, unknown>;
    reportAvailable: boolean;
    reportCsvAvailable: boolean;
    reportPdfAvailable: boolean;
  };
  comparisonSummary: {
    available: boolean;
    id: string | null;
    name: string;
    score: unknown;
    reportAvailable: boolean;
  };
  reportAvailability: Record<string, boolean>;
  createdAt: string;
  updatedAt: string;
}

export interface SynthMedExperimentCreatePayload {
  name: string;
  description?: string;
  status?: string;
  sourceDatasetId?: string | null;
  sourceVersionId?: string | null;
  generatedDatasetId?: string | null;
  generatedVersionId?: string | null;
  generationJobId?: string | null;
  configurationSnapshotId?: string | null;
  comparisonId?: string | null;
  utilityEvaluationId?: string | null;
  notes?: string;
  metadata?: Record<string, unknown>;
}

export interface SynthMedExperimentHistory {
  experimentId: string;
  attempts: Record<string, unknown>[];
  lineage: SynthMedLineageEvent[];
  status?: string;
  createdAt?: string;
  updatedAt?: string;
}

export interface SynthMedExperimentReusePayload {
  reuseAsNewExperiment?: boolean;
}

export interface SynthMedExperimentReport {
  experiment: SynthMedExperimentResponse;
  generatedAt: string;
}

export interface ToastMessage {
  id: string;
  type: 'success' | 'error' | 'info';
  title: string;
  message?: string;
}
