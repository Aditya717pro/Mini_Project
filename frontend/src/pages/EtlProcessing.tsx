import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  CircleDashed,
  Database,
  Download,
  FileText,
  Layers,
  Loader2,
  PlayCircle,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  UploadCloud,
  XCircle,
} from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  PageHeader,
  ProgressBar,
  StatCard,
  StepNav,
  Tabs,
  type Tone,
} from '../components/ui';
import { MajorityCleanupSummary, type MajorityCleanupReport } from '../components/MajorityCleanupSummary';
import { EtlComparison } from '../components/EtlComparison';
import { EtlMissingValues } from '../components/EtlMissingValues';
import { useDemo } from '../store/DemoStore';
import { formatDateTime, formatNumber } from '../lib/format';
import type {
  EtlComparisonFormat,
  EtlJob,
  EtlProfileIssue,
  JobStatus,
  StageState,
} from '../types';

const activeStatuses: JobStatus[] = [
  'Queued',
  'Profiling',
  'Review required',
  'Approved',
  'Processing',
  'Running',
];
const failedStatuses: JobStatus[] = ['Failed', 'Cancelled', 'Rejected'];

const statusTone = (status: JobStatus): Tone => {
  if (status === 'Completed') return 'success';
  if (status === 'Processing' || status === 'Running' || status === 'Profiling' || status === 'Approved') return 'info';
  if (status === 'Review required') return 'warning';
  if (status === 'Failed' || status === 'Rejected') return 'danger';
  if (status === 'Cancelled') return 'neutral';
  return 'neutral';
};

const progressTone = (status: JobStatus): Tone => {
  if (status === 'Completed') return 'success';
  if (status === 'Failed' || status === 'Rejected') return 'danger';
  if (status === 'Review required') return 'warning';
  return 'info';
};

const stageIcon = (state: StageState) => {
  if (state === 'Completed') return <CheckCircle2 size={18} />;
  if (state === 'Running') return <Loader2 size={18} className="spin" />;
  if (state === 'Failed') return <XCircle size={18} />;
  if (state === 'Awaiting review') return <AlertTriangle size={18} />;
  return <CircleDashed size={18} />;
};

const stageClass = (state: StageState) => {
  if (state === 'Completed') return 'stage-completed';
  if (state === 'Running') return 'stage-running';
  if (state === 'Failed') return 'stage-failed';
  if (state === 'Awaiting review') return 'stage-review';
  return 'stage-queued';
};

const stageIcons = [
  <UploadCloud size={18} />,
  <SlidersHorizontal size={18} />,
  <Database size={18} />,
  <ShieldCheck size={18} />,
];

const count = (value: number | null | undefined) => (value == null ? '—' : formatNumber(value));

const issueField = (issue: EtlProfileIssue) => issue.field || issue.detail || 'dataset';

const displayValue = (value: unknown): string => {
  if (value == null || value === '') return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

const detailRows = (value: unknown): Array<[string, string]> =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? Object.entries(value).map(([key, item]) => [key, displayValue(item)])
    : [];

const QUALITY_KEYS = ['completeness', 'uniqueness', 'validity', 'consistency'] as const;
const qualityPercent = (value: number | null | undefined) =>
  value == null ? 'Not evaluated' : `${value}%`;

export const EtlProcessing = () => {
  const {
    datasets,
    jobs,
    role,
    refresh,
    getJobDetails,
    profileJob,
    publishJob,
    cancelJob,
    rejectJob,
    downloadDataset,
    downloadProcessedExcel,
    downloadEtlQualityReport,
    downloadEtlTransformationHistory,
    downloadEtlDatasetSummaryReport,
    downloadEtlMissingValueReport,
    downloadEtlDuplicateReport,
    downloadEtlDataQualityReport,
    downloadEtlComparisonReport,
  } = useDemo();
  const [searchParams] = useSearchParams();
  const jobParam = searchParams.get('job') || '';
  const [tab, setTab] = useState('all');
  const [selectedId, setSelectedId] = useState<string | null>(
    jobParam || (jobs.find((job) => job.status === 'Review required')?.id ?? jobs[0]?.id ?? null),
  );
  const [rejectReason, setRejectReason] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<EtlJob | null>(null);

  const selected = jobs.find((job) => job.id === selectedId) ?? jobs[0] ?? null;
  const selectedDataset = datasets.find((dataset) => dataset.id === selected?.datasetId);
  const activeSelectedId = selected?.id ?? null;

  useEffect(() => {
    if (jobParam) setSelectedId(jobParam);
  }, [jobParam]);

  useEffect(() => {
    if (!activeSelectedId) {
      setSelectedDetail(null);
      return;
    }
    let active = true;
    void getJobDetails(activeSelectedId)
      .then((job) => {
        if (active) setSelectedDetail(job);
      })
      .catch(() => {
        if (active) setSelectedDetail(null);
      });
    return () => {
      active = false;
    };
  }, [activeSelectedId, getJobDetails]);

  useEffect(() => {
    setRejectReason('');
  }, [selected?.id]);

  const tabs = [
    { id: 'all', label: 'All jobs', count: jobs.length },
    { id: 'active', label: 'Active', count: jobs.filter((job) => activeStatuses.includes(job.status)).length },
    { id: 'review', label: 'Review required', count: jobs.filter((job) => job.status === 'Review required').length },
    { id: 'completed', label: 'Completed', count: jobs.filter((job) => job.status === 'Completed').length },
    { id: 'closed', label: 'Closed', count: jobs.filter((job) => failedStatuses.includes(job.status)).length },
  ];

  const filtered = useMemo(
    () =>
      jobs.filter((job) => {
        if (tab === 'active') return activeStatuses.includes(job.status);
        if (tab === 'review') return job.status === 'Review required';
        if (tab === 'completed') return job.status === 'Completed';
        if (tab === 'closed') return failedStatuses.includes(job.status);
        return true;
      }),
    [jobs, tab],
  );

  const storedDetail = selected && 'logs' in selected ? (selected as EtlJob) : null;
  const detail = storedDetail ?? (selectedDetail?.id === selected?.id ? selectedDetail : null);
  const medicalFilter = detail?.medicalFilter ?? detail?.profile?.medicalFilter;
  const summary = detail?.transformationSummary ?? {};
  const preservation =
    detail?.preservation ??
    detail?.profile?.preservation ??
    detail?.etlQualityReport?.preservation;
  const etlOptions = detail?.etlOptions ?? detail?.profile?.etlOptions ?? detail?.etlQualityReport?.options;
  const quality = detail?.etlQualityReport ?? summary.etlQualityReport;
  const retainedColumns = quality?.retainedColumns ?? medicalFilter?.retainedColumns ?? [];
  const retainedCount = retainedColumns.length || medicalFilter?.columnsRetained;

  const profile = detail?.profile;
  const profileIssues = profile?.issues ?? [];
  const rowIssues = summary.rowIssues ?? [];
  const errors = Object.entries(summary.errors ?? {});
  const warnings = Object.entries(summary.warnings ?? {});
  const dataQuality = quality?.dataQuality ?? summary.etlQualityReport?.dataQuality ?? {};
  const transformationHistory =
    quality?.transformationHistory ??
    summary.etlQualityReport?.transformationHistory ??
    [];
  const missingBefore = quality?.missingBeforeByColumn ?? summary.etlQualityReport?.missingBeforeByColumn ?? {};
  const missingAfter = quality?.missingAfterByColumn ?? summary.etlQualityReport?.missingAfterByColumn ?? {};

  const runAction = async (key: string, action: () => Promise<void> | void) => {
    setBusy(key);
    try {
      await action();
    } finally {
      setBusy(null);
    }
  };

  const downloadComparison = (format: EtlComparisonFormat) =>
    void runAction(`compare-${format}`, () => downloadEtlComparisonReport(selected!.id, format));

  return (
    <>
      <PageHeader
        eyebrow="Pipeline"
        title="ETL Job Review"
        description="Profile uploads, preserve all source columns and rows by default, apply approved mappings, then run an atomic load that keeps original files and values. Medical-only filtering and duplicate removal are opt-in."
        actions={
          <>
            <Button
              variant="secondary"
              icon={<RefreshCw size={16} />}
              onClick={() => void runAction('refresh', refresh)}
              disabled={busy === 'refresh'}
            >
              Refresh
            </Button>
            <Link to="/upload">
              <Button icon={<UploadCloud size={16} />}>New upload</Button>
            </Link>
          </>
        }
      />

      <div className="stats-grid">
        <StatCard
          label="In progress"
          value={jobs.filter((job) => job.status === 'Profiling' || job.status === 'Processing' || job.status === 'Running').length}
          hint="Backend-owned job state"
          icon={<Loader2 size={20} />}
          tone="info"
        />
        <StatCard
          label="Auto-approved jobs"
          value={jobs.filter((job) => job.status === 'Approved').length}
          hint="Mappings applied during profiling"
          icon={<ShieldCheck size={20} />}
          tone="info"
        />
        <StatCard
          label="Completed jobs"
          value={jobs.filter((job) => job.status === 'Completed').length}
          hint="Processed outputs staged"
          icon={<CheckCircle2 size={20} />}
          tone="success"
        />
        <StatCard
          label="Closed jobs"
          value={jobs.filter((job) => failedStatuses.includes(job.status)).length}
          hint="Failed, cancelled or rejected"
          icon={<XCircle size={20} />}
          tone="danger"
        />
      </div>

      <div className="etl-layout">
        <Card className="etl-list-card">
          <CardHeader title="Pipeline jobs" subtitle="Select a job to inspect its state" />
          <Tabs tabs={tabs} active={tab} onChange={setTab} />
          <StepNav
            steps={tabs}
            active={tab}
            onChange={setTab}
            ariaLabel="ETL job review step navigation"
            backTestId="etl-review-step-back"
          />
          <div className="job-list">
            {filtered.length === 0 ? (
              <EmptyState title="No jobs in this state" description="Choose another filter to see other pipeline jobs." />
            ) : (
              filtered.map((job) => (
                <button
                  key={job.id}
                  className={`job-list-item ${selected?.id === job.id ? 'selected' : ''}`}
                  onClick={() => setSelectedId(job.id)}
                >
                  <div className="job-list-top">
                    <strong>{job.datasetTitle}</strong>
                    <Badge tone={statusTone(job.status)}>{job.status}</Badge>
                  </div>
                  <span className="job-list-sub">
                    {job.id} · {job.currentStage || job.stages[0]?.detail || ''}
                  </span>
                  <ProgressBar value={job.progress} height={5} tone={progressTone(job.status)} />
                  <div className="job-list-meta">
                    <span>{formatDateTime(job.startedAt)}</span>
                    <span>{job.progress}%</span>
                  </div>
                </button>
              ))
            )}
          </div>
        </Card>

        <div className="etl-detail">
          {selected ? (
            <>
              <Card>
                <CardHeader
                  title={selected.datasetTitle}
                  subtitle={`${selected.id} · stage ${selected.currentStage || '—'} · started ${formatDateTime(selected.startedAt)}`}
                  action={<Badge tone={statusTone(selected.status)}>{selected.status}</Badge>}
                />
                <div className="pipeline">
                  {selected.stages.map((stage, index) => (
                    <div key={stage.key} className={`pipeline-stage ${stageClass(stage.state)}`}>
                      <div className="stage-head">
                        <span className="stage-icon">{stageIcons[index]}</span>
                        <span className="stage-state-icon">{stageIcon(stage.state)}</span>
                      </div>
                      <strong>{stage.label}</strong>
                      <span className="stage-state">{stage.state}</span>
                      <p>{stage.detail}</p>
                      {index < selected.stages.length - 1 ? <ArrowRight className="stage-arrow" size={16} /> : null}
                    </div>
                  ))}
                </div>
                <div className="job-progress-row">
                  <ProgressBar value={selected.progress} tone={progressTone(selected.status)} height={10} />
                  <span>{selected.progress}%</span>
                </div>
                <div className="job-facts">
                  <div><span>Rows before</span><strong>{count(selected.rowsIn)}</strong></div>
                  <div><span>Rows after</span><strong>{count(selected.rowsOut)}</strong></div>
                  <div><span>Duplicates detected</span><strong>{count(quality?.duplicatesDetected ?? summary.duplicates)}</strong></div>
                  <div><span>Duplicates removed</span><strong>{count(quality?.duplicatesRemoved ?? summary.duplicatesRemoved ?? 0)}</strong></div>
                  <div>
                    <span>Dataset</span>
                    <Link to={`/datasets/${selected.datasetId}`} className="inline-link">{selected.datasetId}</Link>
                  </div>
                </div>

                {selected.errorMessage ? (
                  <Alert tone="danger" title="Pipeline failed">
                    {selected.errorMessage} Original files and source values were preserved.
                  </Alert>
                ) : null}
                {selected.rejectionReason ? (
                  <Alert tone="danger" title="Job rejected">{selected.rejectionReason}</Alert>
                ) : null}
                {selected.status === 'Approved' ? (
                  <Alert tone="success" title="Mappings approved automatically">
                    Column mappings were approved during profiling by {selected.approvedBy || 'the pipeline'} at{' '}
                    {formatDateTime(selected.approvedAt || selected.startedAt)}. No reviewer action is required.
                  </Alert>
                ) : null}

                <div className="form-actions">
                  {selected.status === 'Queued' ? (
                    <Button
                      icon={<PlayCircle size={16} />}
                      onClick={() => void runAction('profile', () => profileJob(selected.id))}
                      disabled={busy === 'profile'}
                    >
                      Start profiling
                    </Button>
                  ) : null}
                  {selected.status === 'Approved' ? (
                    <Button
                      icon={<Layers size={16} />}
                      onClick={() => void runAction('run', () => publishJob(selected.id))}
                      disabled={busy === 'run'}
                    >
                      Run approved ETL
                    </Button>
                  ) : null}
                  {selected.status === 'Completed' && selectedDataset ? (
                    <Button
                      variant="secondary"
                      icon={<Download size={16} />}
                      onClick={() => void runAction('download', () => downloadDataset(selectedDataset))}
                      disabled={busy === 'download'}
                    >
                      Download processed output
                    </Button>
                  ) : null}
                  {['Queued', 'Profiling', 'Review required', 'Approved', 'Failed'].includes(selected.status) ? (
                    <Button
                      variant="ghost"
                      onClick={() => void runAction('cancel', () => cancelJob(selected.id))}
                      disabled={busy === 'cancel'}
                    >
                      Cancel job
                    </Button>
                  ) : null}
                </div>
                {role === 'Administrator' && !['Running', 'Processing', 'Completed'].includes(selected.status) ? (
                  <div className="form-actions">
                    <input
                      className="input"
                      value={rejectReason}
                      maxLength={1000}
                      placeholder="Rejection reason"
                      onChange={(event) => setRejectReason(event.target.value)}
                    />
                    <Button
                      variant="danger"
                      onClick={() => void runAction('reject', () => rejectJob(selected.id, rejectReason))}
                      disabled={busy === 'reject' || !rejectReason.trim()}
                    >
                      Reject job
                    </Button>
                  </div>
                ) : null}
              </Card>

              <Card>
                <CardHeader
                  title="Extract profile"
                  subtitle="Profiling findings are recorded before any mapping decision"
                  action={<Badge tone={profileIssues.length ? 'warning' : 'success'}>{profileIssues.length} findings</Badge>}
                />
                <div className="job-facts">
                  <div><span>Rows</span><strong>{count(profile?.row_count)}</strong></div>
                  <div><span>Columns</span><strong>{count(profile?.column_count)}</strong></div>
                  <div><span>Missing cells</span><strong>{count(profile?.missing_cells)}</strong></div>
                  <div><span>Duplicate rows</span><strong>{count(profile?.duplicate_rows)}</strong></div>
                </div>
                {profileIssues.length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Field</th>
                          <th>Finding</th>
                          <th>Severity</th>
                          <th className="num">Affected</th>
                        </tr>
                      </thead>
                      <tbody>
                        {profileIssues.map((issue, index) => (
                          <tr key={`${issueField(issue)}-${issue.code}-${index}`}>
                            <td><code className="code">{issueField(issue)}</code></td>
                            <td>{issue.message}</td>
                            <td>
                              <Badge tone={issue.severity === 'error' ? 'danger' : issue.severity === 'review' ? 'warning' : 'neutral'}>
                                {issue.severity ?? 'info'}
                              </Badge>
                            </td>
                            <td className="num">{count(issue.affected)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="field-hint">No profiling findings are available yet. Start profiling for queued jobs.</p>
                )}
              </Card>

              <Card>
                <CardHeader
                  title="Column mapping & preservation"
                  subtitle={
                    preservation?.medicalOnly
                      ? 'Medical-only column selection was explicitly enabled for this job.'
                      : 'All source columns are preserved unless filtering or drops are explicitly requested.'
                  }
                  action={<Badge tone="neutral">{(detail?.mappings.length ?? 0)} mappings</Badge>}
                />
                <div className="profile-summary">
                  <div>
                    <span>Source columns</span>
                    <strong>{count(quality?.columnsBefore ?? profile?.column_count)}</strong>
                  </div>
                  <div>
                    <span>Columns retained</span>
                    <strong>{count(retainedCount)}</strong>
                  </div>
                  <div>
                    <span>Columns excluded</span>
                    <strong>{count(preservation?.columnsDropped ?? medicalFilter?.columnsExcluded ?? 0)}</strong>
                  </div>
                  <div>
                    <span>Duplicates detected</span>
                    <strong>{count(quality?.duplicatesDetected ?? summary.duplicates)}</strong>
                  </div>
                  <div>
                    <span>Duplicates removed</span>
                    <strong>{count(quality?.duplicatesRemoved ?? summary.duplicatesRemoved ?? 0)}</strong>
                  </div>
                  <div>
                    <span>Mappings applied</span>
                    <strong>{count((detail?.mappings.length ?? 0))}</strong>
                  </div>
                </div>
                <p className="field-hint">
                  {retainedColumns.length ? `Retained: ${retainedColumns.join(', ')}. ` : ''}
                  {etlOptions?.medicalOnly
                    ? 'Medical-only filtering was requested. '
                    : 'All original columns are preserved by default. '}
                  Duplicate rows are reported, not removed, unless removal is explicitly requested. Original files remain unchanged.
                </p>
              </Card>

              <EtlMissingValues
                jobId={selected.id}
                jobStatus={selected.status}
                report={quality}
                busy={busy}
                onRun={() => publishJob(selected.id)}
              />

              {(selected.status === 'Completed' || errors.length > 0 || warnings.length > 0 || rowIssues.length > 0) ? (
              <Card>
                <CardHeader
                  title="ETL quality report"
                  subtitle="Backend-derived preservation, deduplication, column selection, and post-load verification"
                />
                <div className="job-facts">
                  <div><span>Rows before</span><strong>{count(quality?.rowsBefore ?? selected.rowsIn)}</strong></div>
                  <div><span>Rows after</span><strong>{count(quality?.rowsAfter ?? selected.rowsOut)}</strong></div>
                  <div><span>Rows preserved</span><strong>{quality?.rowsPreserved == null ? '—' : quality.rowsPreserved ? 'Yes' : 'No'}</strong></div>
                  <div><span>Columns before</span><strong>{count(quality?.columnsBefore)}</strong></div>
                  <div><span>Columns after</span><strong>{count(quality?.columnsAfter)}</strong></div>
                  <div><span>Columns preserved</span><strong>{quality?.columnsPreserved == null ? '—' : quality.columnsPreserved ? 'Yes' : 'No'}</strong></div>
                  <div><span>Duplicates detected</span><strong>{count(quality?.duplicatesDetected ?? summary.duplicates)}</strong></div>
                  <div><span>Duplicates removed</span><strong>{count(quality?.duplicatesRemoved ?? summary.duplicatesRemoved ?? 0)}</strong></div>
                  <div><span>Verification</span><strong>{quality?.verificationPassed ? 'Passed' : selected.status === 'Completed' ? 'Unknown' : 'Pending'}</strong></div>
                </div>
                {quality?.unexpectedDropDetected ? <Alert tone="warning" title="Unexpected data loss detected">Columns or rows changed even though no column filtering or duplicate removal was enabled.</Alert> : null}
                {Object.keys(dataQuality).length > 0 ? (
                  <>
                    <div className="table-wrap">
                      <table className="table">
                        <thead><tr><th>Dimension</th><th className="num">Numerator</th><th className="num">Denominator</th><th className="num">Score</th><th>Formula</th><th>Validation rule</th></tr></thead>
                        <tbody>
                          {QUALITY_KEYS.map((key) => {
                            const metric = (dataQuality as any)[key];
                            if (!metric) return null;
                            return (
                              <tr key={key}>
                                <td><strong>{metric.label || key}</strong>{metric.notEvaluated ? <><br /><Badge tone="neutral">not evaluated</Badge></> : null}</td>
                                <td className="num">{metric.numerator ?? '—'}</td>
                                <td className="num">{metric.denominator ?? '—'}</td>
                                <td className="num">{qualityPercent(metric.percentage)}</td>
                                <td>{metric.formula || '—'}</td>
                                <td>{metric.rule || '—'}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    {QUALITY_KEYS.map((key) => {
                      const metric = (dataQuality as any)[key];
                      const byColumn: Record<string, any> = metric?.byColumn ?? {};
                      const issues: any[] = metric?.issues ?? [];
                      if (!Object.keys(byColumn).length && !issues.length) return null;
                      return (
                        <div key={`${key}-detail`} className="quality-detail">
                          <h4>{metric.label || key} — column scores &amp; issues</h4>
                          {Object.keys(byColumn).length ? (
                            <div className="table-wrap">
                              <table className="table">
                                <thead><tr><th>Column</th><th className="num">Evaluated</th><th className="num">Flagged</th><th className="num">Score</th><th>Rule / note</th></tr></thead>
                                <tbody>
                                  {Object.entries(byColumn).map(([col, score]) => (
                                    <tr key={`${key}-${col}`}>
                                      <td><code className="code">{col}</code></td>
                                      <td className="num">{score.evaluated ?? '—'}</td>
                                      <td className="num">{score.invalid ?? score.duplicateValues ?? score.mismatches ?? score.missing ?? 0}</td>
                                      <td className="num">{score.ruleApplied === false && score.percentage == null ? 'Not evaluated' : qualityPercent(score.percentage)}</td>
                                      <td>{score.rule || score.note || '—'}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          ) : null}
                          {issues.length ? (
                            <div className="table-wrap">
                              <table className="table">
                                <thead><tr><th>Issue</th><th>Column / check</th><th>Severity</th><th className="num">Affected</th><th>Detail</th></tr></thead>
                                <tbody>
                                  {issues.map((issue, index) => (
                                    <tr key={`${key}-issue-${index}`}>
                                      <td>{issue.code ?? '—'}</td>
                                      <td><code className="code">{issue.column ?? issue.target ?? issue.check ?? '—'}</code></td>
                                      <td><Badge tone={issue.severity === 'error' ? 'danger' : 'warning'}>{issue.severity ?? 'warning'}</Badge></td>
                                      <td className="num">{issue.affected ?? '—'}</td>
                                      <td>{issue.message ?? '—'}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </>
                ) : null}
                {Object.keys(missingAfter).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Column</th><th className="num">Missing before</th><th className="num">Missing % before</th><th className="num">Missing after</th><th className="num">Missing % after</th></tr></thead>
                      <tbody>
                        {Object.keys(missingAfter).slice(0, 30).map((col) => {
                          const b: any = (missingBefore as any)[col] || {};
                          const a: any = (missingAfter as any)[col] || {};
                          return <tr key={`miss-${col}`}><td><code className="code">{col}</code></td><td className="num">{b.missing ?? '—'}</td><td className="num">{b.missingPct ?? '—'}</td><td className="num">{a.missing ?? '—'}</td><td className="num">{a.missingPct ?? '—'}</td></tr>;
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                <div className="profile-summary">
                  <p><strong>Retained columns:</strong> {retainedColumns.join(', ') || '—'}</p>
                  <p><strong>Dedup compared:</strong> {(quality?.columnsComparedForDuplicates ?? []).join(', ') || '—'}</p>
                  <p><strong>Medical-only:</strong> {etlOptions?.medicalOnly ? 'Yes' : 'No'} · <strong>Duplicate removal:</strong> {etlOptions?.removeDuplicates ? 'Yes' : 'No'}</p>
                  <p><strong>Steps:</strong> {(quality?.processingSteps ?? []).join(' → ') || '—'}</p>
                  <p><strong>Timestamp:</strong> {quality?.timestamp ?? '—'}</p>
                  <p><strong>Source:</strong> {displayValue(quality?.source?.originalFilename ?? quality?.source ?? '—')}</p>
                  <p><strong>Lineage:</strong> {(quality?.lineage ?? []).map((step) => displayValue(step.stage)).join(' → ') || '—'}</p>
                </div>
                <div className="table-wrap">
                  <table className="table">
                    <thead><tr><th>Deduplication policy</th><th>Detail</th></tr></thead>
                    <tbody>
                      {detailRows(quality?.deduplication).length ? (
                        detailRows(quality?.deduplication).map(([key, value]) => (
                          <tr key={`dedup-${key}`}><td>{key}</td><td>{value}</td></tr>
                        ))
                      ) : (
                        <tr>
                          <td>Exact match policy</td>
                          <td>
                            {quality?.deduplicationEnabled
                              ? 'Compared across every retained column; duplicates removed as explicitly requested.'
                              : 'Duplicates are reported across every retained column; no rows are removed unless removal is explicitly enabled.'}
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                {quality?.majorityCleanup ? (
                  <MajorityCleanupSummary
                    report={quality.majorityCleanup as MajorityCleanupReport}
                  />
                ) : null}
                {detailRows(quality?.preservation).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Preservation</th><th>Result</th></tr></thead>
                      <tbody>
                        {detailRows(quality?.preservation).map(([key, value]) => (
                          <tr key={`preservation-${key}`}><td>{key}</td><td>{value}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {detailRows(quality?.options).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>ETL option</th><th>Value</th></tr></thead>
                      <tbody>
                        {detailRows(quality?.options).map(([key, value]) => (
                          <tr key={`option-${key}`}><td>{key}</td><td>{value}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {detailRows(detail?.etlQualityReport?.verification).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Post-load verification</th><th>Result</th></tr></thead>
                      <tbody>
                        {detailRows(detail?.etlQualityReport?.verification).map(([key, value]) => (
                          <tr key={`verify-${key}`}><td>{key}</td><td>{value}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {(detail?.etlQualityReport?.excludedColumns ?? []).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Excluded column</th><th>Classification</th><th>Reason</th></tr></thead>
                      <tbody>
                        {(detail?.etlQualityReport?.excludedColumns ?? []).map((entry, index) => (
                          <tr key={`excluded-${index}`}>
                            <td><code className="code">{entry.sourceColumn ?? '—'}</code></td>
                            <td>{entry.classification ?? '—'}</td>
                            <td>{entry.reason ?? '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {(detail?.etlQualityReport?.derivedChecks ?? []).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Derived check</th><th>Status</th><th>Rationale</th><th className="num">Mismatches</th></tr></thead>
                      <tbody>
                        {(detail?.etlQualityReport?.derivedChecks ?? []).map((entry, index) => (
                          <tr key={`derived-${index}`}>
                            <td>{displayValue(entry.check)}</td>
                            <td>{displayValue(entry.status)}</td>
                            <td>{displayValue(entry.reason)}</td>
                            <td className="num">{displayValue(entry.mismatches)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {(detail?.etlQualityReport?.normalizations ?? []).length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Source</th><th>Target</th><th>Safe representation changes</th></tr></thead>
                      <tbody>
                        {(detail?.etlQualityReport?.normalizations ?? []).map((entry, index) => (
                          <tr key={`normalization-${index}`}>
                            <td><code className="code">{displayValue(entry.sourceColumn)}</code></td>
                            <td><code className="code">{displayValue(entry.targetColumn)}</code></td>
                            <td>{displayValue(entry.notes)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                <div className="job-facts">
                  <div><span>Error flags</span><strong>{errors.reduce((sum, [, value]) => sum + value, 0)}</strong></div>
                  <div><span>Review flags</span><strong>{warnings.reduce((sum, [, value]) => sum + value, 0)}</strong></div>
                  <div><span>Duplicate records</span><strong>{count(summary.duplicates)}</strong></div>
                  <div><span>Originals preserved</span><strong>Yes</strong></div>
                </div>
                  {(errors.length > 0 || warnings.length > 0) ? (
                    <div className="table-wrap">
                      <table className="table">
                        <thead><tr><th>Column</th><th>Severity</th><th className="num">Count</th></tr></thead>
                        <tbody>
                          {errors.map(([target, value]) => (
                            <tr key={`error-${target}`}>
                              <td><code className="code">{target}</code></td>
                              <td><Badge tone="danger">error</Badge></td>
                              <td className="num">{value}</td>
                            </tr>
                          ))}
                          {warnings.map(([target, value]) => (
                            <tr key={`warning-${target}`}>
                              <td><code className="code">{target}</code></td>
                              <td><Badge tone="warning">review</Badge></td>
                              <td className="num">{value}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                  {rowIssues.length ? (
                    <div className="table-wrap">
                      <table className="table">
                        <thead><tr><th className="num">Row</th><th>Field</th><th>Code</th><th>Value</th><th>Severity</th></tr></thead>
                        <tbody>
                          {rowIssues.slice(0, 50).map((issue, index) => (
                            <tr key={`${issue.row}-${issue.target}-${index}`}>
                              <td className="num">{issue.row ?? '—'}</td>
                              <td><code className="code">{issue.source ?? issue.target ?? '—'}</code></td>
                              <td>{issue.code ?? issue.message ?? '—'}</td>
                              <td>{issue.value == null ? '—' : String(issue.value)}</td>
                              <td>
                                <Badge tone={issue.severity === 'error' ? 'danger' : 'warning'}>
                                  {issue.severity ?? 'review'}
                                </Badge>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                </Card>
              ) : null}

              {quality ? (
                <EtlComparison
                  report={quality}
                  busy={busy}
                  onDownloadProcessed={() =>
                    void runAction('csv', () => selectedDataset && downloadDataset(selectedDataset))
                  }
                  onDownloadComparison={downloadComparison}
                />
              ) : null}

              {selected.status === 'Completed' ? (
                <Card>
                  <CardHeader
                    title="Reports & downloads"
                    subtitle="Processed data and each governance report are available separately"
                  />
                  <p className="field-hint">
                    The original uploaded file is never modified. Every artifact below is generated from the
                    processed copy and can be downloaded independently.
                  </p>
                  <div className="form-actions">
                    <Button
                      variant="secondary"
                      icon={<Download size={16} />}
                      onClick={() => void runAction('csv', () => downloadDataset(selectedDataset!))}
                      disabled={busy === 'csv' || !selectedDataset}
                    >
                      Processed CSV
                    </Button>
                    <Button
                      variant="secondary"
                      icon={<Download size={16} />}
                      onClick={() => void runAction('xlsx', () => downloadProcessedExcel(selectedDataset!))}
                      disabled={busy === 'xlsx' || !selectedDataset}
                    >
                      Processed Excel
                    </Button>
                  </div>
                  <div className="form-actions">
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('summary', () => downloadEtlDatasetSummaryReport(selected.id))} disabled={busy === 'summary'}>Dataset summary</Button>
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('missing', () => downloadEtlMissingValueReport(selected.id))} disabled={busy === 'missing'}>Missing-value report</Button>
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('duplicates', () => downloadEtlDuplicateReport(selected.id))} disabled={busy === 'duplicates'}>Duplicate report</Button>
                  </div>
                  <div className="form-actions">
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('quality', () => downloadEtlDataQualityReport(selected.id))} disabled={busy === 'quality'}>Four-dimension quality report</Button>
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('history', () => downloadEtlTransformationHistory(selected.id))} disabled={busy === 'history'}>Transformation history</Button>
                    <Button variant="ghost" icon={<FileText size={16} />} onClick={() => void runAction('full-report', () => downloadEtlQualityReport(selected.id))} disabled={busy === 'full-report'}>Full ETL report</Button>
                  </div>
                </Card>
              ) : null}

              <Card>
                <CardHeader
                  title="Transformation history"
                  subtitle="Every safe change with its column, reason and affected record count"
                  action={<Badge tone="neutral">{transformationHistory.length} entries</Badge>}
                />
                {transformationHistory.length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Time</th><th>Column</th><th>Transformation</th><th>Reason</th><th className="num">Affected records</th></tr></thead>
                      <tbody>
                        {transformationHistory.map((entry: any, index: number) => (
                          <tr key={`transform-${index}`}>
                            <td>{entry.timestamp ? formatDateTime(entry.timestamp) : '—'}</td>
                            <td><code className="code">{entry.column ?? '—'}</code></td>
                            <td>{entry.transformation ?? '—'}</td>
                            <td>{entry.reason ?? '—'}</td>
                            <td className="num">{count(entry.affectedRecords)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="field-hint">No transformations were applied. All original values were preserved as-is.</p>
                )}
              </Card>

              <Card>
                <CardHeader
                  title="Job log"
                  subtitle="Every state transition and decision is recorded"
                  action={<Badge tone="neutral">{(detail?.logs.length ?? 0)} entries</Badge>}
                />
                <div className="log-view">
                  {(detail?.logs ?? []).map((log, index) => (
                    <div key={`${log.time}-${index}`} className="log-row">
                      <span className="log-time">{new Date(log.time).toLocaleTimeString('en-GB')}</span>
                      <Badge tone={log.level === 'ERROR' ? 'danger' : log.level === 'WARN' ? 'warning' : 'neutral'}>
                        {log.level}
                      </Badge>
                      <span className="log-stage">{log.stage}</span>
                      <span className="log-message">
                        {log.message}
                        {Object.keys(log.details ?? {}).length
                          ? ` ${JSON.stringify(log.details)}`
                          : ''}
                      </span>
                    </div>
                  ))}
                </div>
              </Card>

              <Card>
                <div className="callout-icon"><FileText size={18} /></div>
                <p>
                  Raw files are immutable. Processed outputs are staged atomically after automatic mappings, with
                  validation, preservation reporting and rollback. Invalid values are flagged, not corrected; missing
                  values are never imputed; ambiguous dates are never guessed. All original columns and rows are kept by
                  default; medical-only filtering and duplicate removal are opt-in and never identify patients.
                </p>
              </Card>
            </>
          ) : (
            <Card>
              <EmptyState
                title="No pipeline jobs"
                description="Upload a dataset to create a queued ETL job."
                action={<Link to="/upload"><Button>Upload dataset</Button></Link>}
              />
            </Card>
          )}
        </div>
      </div>
    </>
  );
};
