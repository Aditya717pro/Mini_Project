import { useCallback, useEffect, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  CheckCircle2,
  CircleDashed,
  Download,
  FileSpreadsheet,
  FileText,
  Globe,
  History,
  Loader2,
  Lock,
  PlusCircle,
  RefreshCw,
  Search,
  ShieldCheck,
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
  Field,
  InfoRow,
  Modal,
  OperationProgressModal,
  PageHeader,
  Pagination,
  ProgressBar,
  SectionTitle,
  StatCard,
  StepNav,
  Tabs,
  type Tone,
} from '../components/ui';
import { MajorityCleanupSummary, type MajorityCleanupReport } from '../components/MajorityCleanupSummary';
import { api, type UploadTransferStats } from '../lib/api';
import { domains } from '../data/mockData';
import { extractFile, MAX_FILE_BYTES, UploadValidationError } from '../lib/extract';
import { formatBytes, formatDateTime, formatNumber } from '../lib/format';
import { formatEta, formatElapsed, formatRowsPerSecond, formatThroughput } from '../lib/progressEta';
import { useDemo } from '../store/DemoStore';
import type {
  AccessLevel,
  EtlProcessJob,
  EtlProcessJobListItem,
  EtlProcessListResponse,
  EtlProcessPreview,
  EtlProcessReport,
  EtlProcessStage,
  EtlProcessStatus,
  EtlProgressDetails,
  ExtractPreview,
  FileFormat,
} from '../types';

const ACTIVITY_MESSAGES: Record<string, string> = {
  active: '',
  waiting_for_persistence: 'Waiting for progress to be saved to the database…',
  stalled: 'Processing appears unresponsive. Your original file is intact; you can keep waiting or retry safely.',
  completed: 'Completed and verified.',
  failed: 'Processing failed. Your original file is intact.',
};

const statusTone = (status: EtlProcessStatus): Tone => {
  if (status === 'Completed') return 'success';
  if (status === 'Processing') return 'info';
  return 'danger';
};

const stageIcon = (state: EtlProcessStage['state']) => {
  if (state === 'Completed') return <CheckCircle2 size={16} />;
  if (state === 'Running') return <Loader2 size={16} className="spin" />;
  if (state === 'Failed') return <XCircle size={16} />;
  return <CircleDashed size={16} />;
};

const formatIcon = (format: FileFormat | null) => {
  if (format === 'CSV') return <FileText size={22} />;
  if (format === 'JSON') return <FileSpreadsheet size={22} />;
  return <FileSpreadsheet size={22} />;
};

const displayValue = (value: unknown): string => {
  if (value == null || value === '') return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

const detailRows = (value: unknown): Array<[string, string]> =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? Object.entries(value).map(([key, item]) => [key, displayValue(item)])
    : [];

const emptyHistory: EtlProcessListResponse = { items: [], total: 0, page: 1, pageSize: 10 };

export const EtlProcess = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { notify, refresh } = useDemo();
  const tab = location.pathname.endsWith('/history') ? 'history' : 'new';
  const setTab = (next: string) => navigate(next === 'history' ? '/etl-process/history' : '/etl-process');

  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<FileFormat | null>(null);
  const [extractPreview, setExtractPreview] = useState<ExtractPreview | null>(null);
  const [checksum, setChecksum] = useState('');
  const [title, setTitle] = useState('');
  // ETL Process runs with the same default preservation rules as upload (no optional destructive rules).
  const [fileError, setFileError] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState(0);
  const [transferStats, setTransferStats] = useState<UploadTransferStats | null>(null);
  const [activeJob, setActiveJob] = useState<EtlProcessJob | null>(null);
  const [connectionLost, setConnectionLost] = useState(false);
  const pollErrorsRef = useRef(0);
  const [processModalOpen, setProcessModalOpen] = useState(false);
  const [processError, setProcessError] = useState('');
  const [busy, setBusy] = useState('');

  const [history, setHistory] = useState<EtlProcessListResponse>(emptyHistory);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<EtlProcessStatus | ''>('');
  const [sort, setSort] = useState<'newest' | 'oldest' | 'title' | 'rows'>('newest');
  const [page, setPage] = useState(1);
  const [selectedHistoryJob, setSelectedHistoryJob] = useState<EtlProcessJob | null>(null);

  const [previewJobId, setPreviewJobId] = useState<string | null>(null);
  const [preview, setPreview] = useState<EtlProcessPreview | null>(null);
  const [previewError, setPreviewError] = useState('');
  const [reportJobId, setReportJobId] = useState<string | null>(null);
  const [report, setReport] = useState<EtlProcessReport | null>(null);
  const [reportError, setReportError] = useState('');

  const [publishJob, setPublishJob] = useState<EtlProcessJob | null>(null);
  const [publishTitle, setPublishTitle] = useState('');
  const [publishDescription, setPublishDescription] = useState('');
  const [publishDomain, setPublishDomain] = useState('');
  const [publishAccess, setPublishAccess] = useState<AccessLevel>('Controlled');
  const [publishVisibility, setPublishVisibility] = useState<'public' | 'private'>('private');
  const [publishStage, setPublishStage] = useState<'idle' | 'running' | 'success' | 'error'>('idle');
  const [publishError, setPublishError] = useState('');
  const [publishedDatasetId, setPublishedDatasetId] = useState('');
  const [publishedJobId, setPublishedJobId] = useState('');

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true);
    setHistoryError('');
    try {
      const response = await api.listEtlProcessJobs({
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        sort,
        page,
        pageSize: 10,
      });
      setHistory(response);
    } catch (error) {
      setHistoryError(error instanceof Error ? error.message : 'Could not load ETL Process history.');
    } finally {
      setHistoryLoading(false);
    }
  }, [search, statusFilter, sort, page]);

  useEffect(() => {
    if (tab === 'history') void loadHistory();
  }, [tab, loadHistory]);

  useEffect(() => {
    let cancelled = false;
    void api.getLatestEtlProcessJob()
      .then((latest) => {
        if (cancelled || !latest) return;
        setActiveJob(latest);
        if (latest.status === 'Processing') {
          setUploading(false);
          setProcessError('');
          setProcessModalOpen(true);
        } else if (latest.status === 'Failed') {
          setProcessError(latest.errorMessage || 'ETL Process failed.');
        }
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const jobId = activeJob?.id;
    if (!jobId || activeJob?.status !== 'Processing') return;
    let cancelled = false;
    let inFlight = false;
    let timer = 0;
    const schedule = () => {
      if (cancelled) return;
      const failures = pollErrorsRef.current;
      const delay = Math.min(2000 * 2 ** Math.max(0, failures - 1), 15000);
      timer = window.setTimeout(() => { void poll(); }, delay);
    };
    const poll = async () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      try {
        const updated = await api.getEtlProcessJob(jobId);
        if (cancelled) return;
        pollErrorsRef.current = 0;
        setConnectionLost(false);
        setActiveJob(updated);
        if (updated.status === 'Completed') {
          setProcessError('');
          notify('success', `ETL Process completed: ${formatNumber(updated.rowsOut)} rows verified.`);
          void refresh();
          if (tab === 'history') void loadHistory();
        } else if (updated.status === 'Failed') {
          setProcessError(updated.errorMessage || 'ETL Process failed.');
          if (tab === 'history') void loadHistory();
        }
      } catch (error) {
        if (cancelled) return;
        pollErrorsRef.current += 1;
        if (pollErrorsRef.current >= 2) setConnectionLost(true);
        console.warn('ETL status poll failed; will retry.', error);
      } finally {
        inFlight = false;
        schedule();
      }
    };
    void poll();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [activeJob?.id, activeJob?.status, notify, refresh, tab, loadHistory]);

  const onSelectFile = async (candidate: File | null) => {
    if (!candidate) return;
    setFileError('');
    setFile(null);
    setFormat(null);
    setExtractPreview(null);
    setChecksum('');
    if (candidate.size > MAX_FILE_BYTES) {
      setFileError(`File must be ${formatBytes(MAX_FILE_BYTES)} or smaller.`);
      return;
    }
    try {
      const extracted = await extractFile(candidate);
      setFile(candidate);
      setFormat(extracted.format);
      setExtractPreview(extracted.preview);
      setChecksum(extracted.checksum);
      if (!title.trim()) setTitle(candidate.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '));
    } catch (error) {
      if (error instanceof UploadValidationError) setFileError(error.message);
      else setFileError(error instanceof Error ? error.message : 'Could not read this file.');
    }
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    void onSelectFile(event.dataTransfer.files[0] ?? null);
  };

  const onFileInput = (event: ChangeEvent<HTMLInputElement>) => {
    void onSelectFile(event.target.files?.[0] ?? null);
    event.target.value = '';
  };

  const startProcess = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) {
      setFileError('Select a CSV, XLSX or JSON file to process.');
      return;
    }
    setUploading(true);
    setUploadPercent(0);
    setTransferStats(null);
    setProcessError('');
    setActiveJob(null);
    setConnectionLost(false);
    pollErrorsRef.current = 0;
    setProcessModalOpen(true);
    try {
      const created = await api.createEtlProcessJob(
        {
          file,
          title: title.trim() || undefined,
        },
        setUploadPercent,
        setTransferStats,
      );
      setActiveJob(created);
      if (created.status === 'Completed') {
        notify('success', `ETL Process completed: ${formatNumber(created.rowsOut)} rows verified.`);
        void refresh();
      } else if (created.status === 'Failed') {
        setProcessError(created.errorMessage || 'ETL Process failed.');
      }
      if (tab === 'history') void loadHistory();
    } catch (error) {
      setProcessError(error instanceof Error ? error.message : 'Could not start ETL Process.');
    } finally {
      setUploading(false);
    }
  };

  const openPreview = async (jobId: string) => {
    setPreviewJobId(jobId);
    setPreview(null);
    setPreviewError('');
    try {
      setPreview(await api.getEtlProcessPreview(jobId, 10));
    } catch (error) {
      setPreviewError(error instanceof Error ? error.message : 'Could not load preview.');
    }
  };

  const openReport = async (jobId: string) => {
    setReportJobId(jobId);
    setReport(null);
    setReportError('');
    try {
      setReport(await api.getEtlProcessReport(jobId));
    } catch (error) {
      setReportError(error instanceof Error ? error.message : 'Could not load ETL report.');
    }
  };

  const downloadProcessed = async (job: EtlProcessJob | EtlProcessJobListItem) => {
    setBusy(`download-${job.id}`);
    try {
      await api.downloadEtlProcessJob(job.id, job.title);
    } catch (error) {
      notify('error', error instanceof Error ? error.message : 'Could not download the processed file.');
    } finally {
      setBusy('');
    }
  };

  const openPublish = (job: EtlProcessJob | EtlProcessJobListItem) => {
    setPublishJob('logs' in job ? job : null);
    setPublishTitle(job.title);
    setPublishDescription('');
    setPublishDomain(domains[0] ?? 'Women\'s health');
    setPublishAccess('Controlled');
    setPublishVisibility('private');
    setPublishStage('idle');
    setPublishError('');
    setPublishedDatasetId('');
    setPublishedJobId('');
  };

  const submitPublish = async (event: FormEvent) => {
    event.preventDefault();
    if (!publishJob) return;
    setPublishStage('running');
    setPublishError('');
    try {
      const result = await api.publishEtlProcessJob(publishJob.id, {
        title: publishTitle.trim(),
        description: publishDescription.trim(),
        domain: publishDomain,
        access: publishAccess,
        visibility: publishVisibility,
      });
      setPublishedDatasetId(result.dataset.id);
      setPublishedJobId(result.jobId);
      setPublishStage('success');
      await refresh();
      if (tab === 'history') void loadHistory();
      notify('success', 'Processed dataset uploaded to My Repository for review.');
    } catch (error) {
      setPublishError(error instanceof Error ? error.message : 'Could not upload to the repository.');
      setPublishStage('error');
    }
  };

  const renderJobActions = (job: EtlProcessJob | EtlProcessJobListItem, compact = false) => {
    if (job.status !== 'Completed') return null;
    return (
      <div className="inline-actions">
        <Button variant="secondary" size="sm" onClick={() => void openPreview(job.id)}>
          Preview
        </Button>
        <Button variant="secondary" size="sm" onClick={() => void downloadProcessed(job)} disabled={busy === `download-${job.id}`}>
          <Download size={14} /> {busy === `download-${job.id}` ? 'Downloading…' : 'Download CSV'}
        </Button>
        <Button variant="secondary" size="sm" onClick={() => void openReport(job.id)}>
          ETL Report
        </Button>
        {!job.repositoryDatasetId && !compact ? (
          <Button size="sm" onClick={() => openPublish(job)}>
            <UploadCloud size={14} /> Upload to Repository
          </Button>
        ) : null}
      </div>
    );
  };

  const renderCompletionDetails = (job: EtlProcessJob) => (
    <div className="stack" data-testid="etl-process-completion">
      <div className="stats-grid">
        <StatCard label="Rows in" value={formatNumber(job.rowsIn)} hint="Source rows" icon={<FileSpreadsheet size={18} />} />
        <StatCard label="Rows out" value={formatNumber(job.rowsOut)} hint="Verified processed rows" icon={<CheckCircle2 size={18} />} tone="success" />
        <StatCard label="Columns" value={`${formatNumber(job.columnsIn)} → ${formatNumber(job.columnsOut)}`} hint="Preserved by default" icon={<ShieldCheck size={18} />} tone="info" />
        <StatCard label="Status" value={job.status} hint={job.finishedAt ? formatDateTime(job.finishedAt) : '—'} icon={<CheckCircle2 size={18} />} tone="success" />
      </div>
      <div className="review-grid">
        <InfoRow label="Job ID"><code className="code small">{job.id}</code></InfoRow>
        <InfoRow label="Source file">{job.originalFilename}</InfoRow>
        <InfoRow label="Format">{job.fileFormat} · {formatBytes(new Blob([job.checksumSha256]).size)} checksum recorded</InfoRow>
        <InfoRow label="Source checksum"><code className="code small">{job.checksumSha256.slice(0, 16)}…</code></InfoRow>
        <InfoRow label="Processed checksum"><code className="code small">{job.processedChecksumSha256 ? `${job.processedChecksumSha256.slice(0, 16)}…` : '—'}</code></InfoRow>
        <InfoRow label="Available formats">{job.availableFormats.join(', ') || '—'}</InfoRow>
      </div>
      <div className="pipeline">
        {job.stages.map((stage) => (
          <div key={stage.key} className={stage.state === 'Completed' ? 'stage-completed' : 'stage-queued'}>
            <div className="stage-heading">{stageIcon(stage.state)} <strong>{stage.label || stage.key}</strong></div>
            <p>{stage.detail}</p>
          </div>
        ))}
      </div>
      <div className="inline-actions">{renderJobActions(job)}</div>
    </div>
  );

  const modalJob = activeJob;
  const progressDetails: Partial<EtlProgressDetails> | null = modalJob?.progressDetails ?? null;
  const activityState = connectionLost ? 'temporarily disconnected' : modalJob?.activityState || 'active';
  const activityMessage = connectionLost
    ? (modalJob
        ? 'Connection to the server was lost while checking status. Retrying automatically; no new upload was started.'
        : 'Connection to the server was lost during upload. Check the backend and retry the upload if it did not complete.')
    : modalJob?.activityMessage || ACTIVITY_MESSAGES[activityState] || '';
  const etlStageLabel = progressDetails?.stageLabel || modalJob?.progressStageLabel || 'Running ETL Process';
  const etlEtaLabel = modalJob?.status === 'Processing' && progressDetails?.etaSeconds != null
    ? formatEta(progressDetails.etaSeconds, progressDetails.etaState ?? 'reliable')
    : '';
  const serverElapsed =
    progressDetails?.elapsedSeconds ??
    (modalJob?.startedAt && modalJob?.progressLastUpdatedAt
      ? Math.max(
          0,
          (Date.parse(modalJob.progressLastUpdatedAt) - Date.parse(modalJob.startedAt)) / 1000,
        )
      : 0);
  const etlElapsed = formatElapsed(serverElapsed);
  const etlSpeed = [
    formatRowsPerSecond(progressDetails?.rowsPerSecond),
    formatThroughput(progressDetails?.bytesPerSecond ?? null),
  ]
    .filter(Boolean)
    .join(' · ');
  const etlStageList = progressDetails?.stages ?? [];
  const processVariant = processError
    ? 'error'
    : modalJob && modalJob.status === 'Completed'
      ? 'success'
      : 'running';
  const transferDetail =
    uploading && transferStats && transferStats.totalBytes > 0
      ? `${formatBytes(transferStats.loadedBytes)} / ${formatBytes(transferStats.totalBytes)}`
      : '';
  const transferSpeed = uploading ? formatThroughput(transferStats?.bytesPerSecond ?? null) : '';
  const uploadEtaLabel = transferStats?.etaSeconds != null ? formatEta(transferStats.etaSeconds) : '';
  const stageLabel = uploading
    ? [
        `Uploading source file (${Math.round(uploadPercent)}%)`,
        transferDetail,
        transferSpeed,
        uploadEtaLabel,
      ]
        .filter(Boolean)
        .join(' · ')
    : [etlStageLabel, etlEtaLabel].filter(Boolean).join(' · ');
  const runningDetail = uploading ? (
    <div className="stack-sm" data-testid="etl-process-upload-progress">
      <div className="review-grid">
        <InfoRow label="Uploaded">{transferDetail || `${formatBytes(transferStats?.loadedBytes ?? 0)} / ${formatBytes(file?.size ?? 0)}`}</InfoRow>
        <InfoRow label="Upload speed">{transferSpeed || 'Measuring…'}</InfoRow>
        {uploadEtaLabel ? <InfoRow label="Estimated time">{uploadEtaLabel}</InfoRow> : null}
      </div>
      <p className="muted small">Upload progress is separate from ETL processing; processing begins once the file reaches the server.</p>
    </div>
  ) : modalJob?.status === 'Processing' ? (
    <div className="stack-sm" data-testid="etl-process-running-progress">
      {activityMessage ? (
        <Alert
          tone={activityState === 'stalled' || activityState === 'temporarily disconnected' ? 'warning' : 'info'}
          title="Processing status"
        >
          {activityMessage}
        </Alert>
      ) : null}
      <div className="review-grid">
        <InfoRow label="Current step">{etlStageLabel}</InfoRow>
        {etlEtaLabel ? <InfoRow label="Estimated time">{etlEtaLabel}</InfoRow> : null}
        <InfoRow label="Elapsed">{etlElapsed}</InfoRow>
        <InfoRow label="Speed">{etlSpeed || 'Measuring…'}</InfoRow>
      </div>
      {etlStageList.length ? (
        <div>
          <SectionTitle>Processing stages ({etlStageList.filter((stage) => stage.status === 'Completed').length} of {etlStageList.length})</SectionTitle>
          <div className="stack-sm">
            {etlStageList.map((stage) => (
              <div key={stage.key} className="stage-progress-row">
                <span className="stage-progress-icon">{stageIcon(stage.status as EtlProcessStage['state'])}</span>
                <div className="stage-progress-body">
                  <div className="stage-head">
                    <strong>{stage.operation || stage.label}</strong>
                    <span className="muted small">{stage.durationSeconds != null ? formatElapsed(stage.durationSeconds) : stage.status}</span>
                  </div>
                  {stage.message ? <div className="muted small">{stage.message}</div> : null}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  ) : undefined;

  return (
    <div className="stack" data-testid="etl-process-page">
      <PageHeader
        eyebrow="DATA PROCESSING"
        title="ETL Process"
        description="Clean, validate and process your dataset with our ETL pipeline. The original file is never modified; processed artifacts are persisted per job."
        actions={
          <Button variant="secondary" onClick={() => setTab(tab === 'history' ? 'new' : 'history')}>
            {tab === 'history' ? <PlusCircle size={15} /> : <History size={15} />}
            {tab === 'history' ? 'New ETL Process' : 'ETL History'}
          </Button>
        }
      />

      <Tabs
        tabs={[
          { id: 'new', label: 'New ETL Process' },
          { id: 'history', label: 'ETL History', count: history.total || undefined },
        ]}
        active={tab}
        onChange={setTab}
      />
      <StepNav
        steps={[
          { id: 'new', label: 'New ETL Process' },
          { id: 'history', label: 'ETL History' },
        ]}
        active={tab}
        onChange={setTab}
        ariaLabel="ETL Process step navigation"
        backTestId="etl-process-step-back"
      />

      {tab === 'new' ? (
        <div className="stack">
          <Card>
            <CardHeader
              title="Select source dataset"
              subtitle="CSV, XLSX or JSON up to 25 MB. Rows, columns, order and valid values are preserved by default."
            />
            {fileError ? <Alert tone="danger" title="File validation failed">{fileError}</Alert> : null}
            <div
              className={dragOver ? 'dropzone dropzone-active' : 'dropzone'}
              onDragOver={(event) => { event.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}
              onClick={() => inputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') inputRef.current?.click(); }}
              data-testid="etl-process-dropzone"
            >
              <input ref={inputRef} type="file" accept=".csv,.xlsx,.xls,.json" hidden onChange={onFileInput} />
              <div className="dropzone-icon">{formatIcon(format)}</div>
              <div className="dropzone-title">{file ? file.name : 'Drop a dataset here or click to browse'}</div>
              <div className="dropzone-subtitle">
                {file
                  ? `${format} · ${formatBytes(file.size)} · ${extractPreview ? `${formatNumber(extractPreview.rowCount)} rows × ${formatNumber(extractPreview.columnCount)} columns` : 'Checking…'}`
                  : 'Supported: CSV, XLSX, JSON · Original file stays unchanged'}
              </div>
              {checksum ? <div className="field-hint">SHA-256: <code className="code small">{checksum.slice(0, 20)}…</code></div> : null}
            </div>

            <form onSubmit={(event) => void startProcess(event)} className="stack-sm" style={{ marginTop: 18 }}>
              <Field label="Process name" hint="Optional label shown in ETL History.">
                <input
                  className="input"
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="e.g. Clinical cohort cleanup"
                  maxLength={180}
                  data-testid="etl-process-title"
                />
              </Field>
              <Alert tone="info" title="Automatic ETL (same as upload)">
                ETL runs automatically with the default governed pipeline: extract, transform, load, and verify. Original
                values are preserved; no optional destructive rules are applied.
              </Alert>
              <div className="inline-actions">
                <Button type="submit" disabled={!file || uploading} data-testid="etl-process-start">
                  {uploading ? <Loader2 size={15} className="spin" /> : <ShieldCheck size={15} />}
                  {uploading ? 'Starting…' : 'Start ETL Process'}
                </Button>
                {file ? <Button variant="ghost" type="button" onClick={() => { setFile(null); setFormat(null); setExtractPreview(null); setChecksum(''); setTitle(''); }}>Clear</Button> : null}
              </div>
            </form>
          </Card>

          {activeJob && activeJob.status === 'Completed' && !processModalOpen ? (
            <Card>
              <CardHeader title="Latest completed ETL Process" subtitle="Persisted job summary and processed artifact" />
              {renderCompletionDetails(activeJob)}
            </Card>
          ) : null}
        </div>
      ) : (
        <div className="stack">
          <Card>
            <CardHeader title="ETL Process history" subtitle="Your persisted ETL Process jobs, scoped to your account." />
            <div className="filter-grid">
              <div className="search-input">
                <Search size={15} />
                <input
                  className="input"
                  value={search}
                  onChange={(event) => { setSearch(event.target.value); setPage(1); }}
                  placeholder="Search by name or file"
                  data-testid="etl-process-history-search"
                />
              </div>
              <select
                className="input"
                value={statusFilter}
                onChange={(event) => { setStatusFilter(event.target.value as EtlProcessStatus | ''); setPage(1); }}
                aria-label="Filter by status"
              >
                <option value="">All statuses</option>
                <option value="Processing">Processing</option>
                <option value="Completed">Completed</option>
                <option value="Failed">Failed</option>
              </select>
              <select
                className="input"
                value={sort}
                onChange={(event) => { setSort(event.target.value as typeof sort); setPage(1); }}
                aria-label="Sort history"
              >
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="title">Title A–Z</option>
                <option value="rows">Rows processed</option>
              </select>
              <Button variant="secondary" onClick={() => void loadHistory()} disabled={historyLoading}>
                <RefreshCw size={14} className={historyLoading ? 'spin' : ''} /> Refresh
              </Button>
            </div>
            {historyError ? <Alert tone="danger" title="Could not load history">{historyError}</Alert> : null}
            {historyLoading && !history.items.length ? <div className="muted">Loading ETL Process history…</div> : null}
            {!historyLoading && !history.items.length ? (
              <EmptyState
                title="No ETL Process jobs yet"
                description="Start an ETL Process to clean and validate a dataset. Completed jobs appear here."
                action={<Button onClick={() => setTab('new')}>New ETL Process</Button>}
              />
            ) : null}
            {history.items.length ? (
              <>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Process / File</th>
                        <th>Status</th>
                        <th>Rows</th>
                        <th>Columns</th>
                        <th>Created</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {history.items.map((job) => (
                        <tr key={job.id} data-testid="etl-process-history-row">
                          <td>
                            <strong>{job.title}</strong>
                            <div className="muted small">{job.originalFilename} · {job.fileFormat}</div>
                            {job.status === 'Failed' && job.errorMessage ? (
                              <div className="danger small">{job.errorMessage}</div>
                            ) : null}
                          </td>
                          <td>
                            <Badge tone={statusTone(job.status)}>{job.status}</Badge>
                            {job.status === 'Processing' ? (
                              <div className="muted small">{job.progressStageLabel || job.currentStage} · {Math.round(job.progressDetails?.overallProgress ?? job.progress)}%</div>
                            ) : null}
                          </td>
                          <td>{job.status === 'Completed' ? `${formatNumber(job.rowsIn)} → ${formatNumber(job.rowsOut)}` : '—'}</td>
                          <td>{job.status === 'Completed' ? `${formatNumber(job.columnsIn)} → ${formatNumber(job.columnsOut)}` : '—'}</td>
                          <td>{formatDateTime(job.createdAt)}</td>
                          <td>
                            <div className="inline-actions">
                              <Button variant="ghost" size="sm" onClick={() => void api.getEtlProcessJob(job.id).then(setSelectedHistoryJob).catch((error) => notify('error', error instanceof Error ? error.message : 'Could not load job.'))}>
                                Details
                              </Button>
                              {renderJobActions(job, true)}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  page={history.page}
                  pageCount={Math.max(1, Math.ceil(history.total / history.pageSize))}
                  onPageChange={setPage}
                  totalLabel={`${formatNumber(history.total)} ETL Process job${history.total === 1 ? '' : 's'}`}
                />
              </>
            ) : null}
          </Card>

          {selectedHistoryJob ? (
            <Card>
              <CardHeader
                title={selectedHistoryJob.title}
                subtitle={`${selectedHistoryJob.originalFilename} · ${formatDateTime(selectedHistoryJob.createdAt)}`}
                action={<Button variant="ghost" size="sm" onClick={() => setSelectedHistoryJob(null)}>Close</Button>}
              />
              {selectedHistoryJob.status === 'Completed' ? renderCompletionDetails(selectedHistoryJob) : (
                <div className="review-grid">
                  <InfoRow label="Status"><Badge tone={statusTone(selectedHistoryJob.status)}>{selectedHistoryJob.status}</Badge></InfoRow>
                  <InfoRow label="Stage">{selectedHistoryJob.progressStageLabel || selectedHistoryJob.currentStage}</InfoRow>
                  <InfoRow label="Progress"><ProgressBar value={selectedHistoryJob.progressDetails?.overallProgress ?? selectedHistoryJob.progress} tone={selectedHistoryJob.status === 'Failed' ? 'danger' : 'info'} /></InfoRow>
                  <InfoRow label="Status detail">{selectedHistoryJob.activityMessage || selectedHistoryJob.errorMessage || '—'}</InfoRow>
                </div>
              )}
            </Card>
          ) : null}
        </div>
      )}

      <OperationProgressModal
        open={processModalOpen}
        testId="etl-process-progress-modal"
        variant={processVariant}
        title="ETL Process"
        subtitle={modalJob?.title || title || 'Processing dataset'}
        percent={uploading ? uploadPercent : (progressDetails?.overallProgress ?? modalJob?.progress ?? 0)}
        indeterminate={!uploading && modalJob?.status === 'Processing' && Boolean(progressDetails?.stageIndeterminate)}
        stage={stageLabel}
        error={processError}
        dismissible={!uploading && modalJob?.status !== 'Processing'}
        onClose={() => setProcessModalOpen(false)}
        detail={
          processVariant === 'error'
            ? `The original file was not modified. Review the message above, then retry safely.`
            : processVariant === 'running'
              ? runningDetail
              : modalJob?.status === 'Completed' ? (
                <div className="stack-sm">
                  <div className="review-grid">
                    <InfoRow label="Rows">{formatNumber(modalJob.rowsIn)} → {formatNumber(modalJob.rowsOut)}</InfoRow>
                    <InfoRow label="Columns">{formatNumber(modalJob.columnsIn)} → {formatNumber(modalJob.columnsOut)}</InfoRow>
                    <InfoRow label="Format">{modalJob.availableFormats.join(', ') || 'CSV'}</InfoRow>
                    <InfoRow label="Elapsed">{etlElapsed}</InfoRow>
                  </div>
                  <MajorityCleanupSummary
                    report={
                      (modalJob.etlQualityReport?.majorityCleanup as MajorityCleanupReport | undefined)
                      ?? (modalJob.summary?.majority_cleanup as MajorityCleanupReport | undefined)
                    }
                    compact
                  />
                </div>
              ) : undefined
        }
        footer={
          modalJob?.status === 'Completed' ? (
            <>
              <Button onClick={() => { setProcessModalOpen(false); void openPreview(modalJob.id); }}>Preview processed data</Button>
              <Button variant="secondary" onClick={() => void downloadProcessed(modalJob)}>Download CSV</Button>
              <Button variant="secondary" onClick={() => { setProcessModalOpen(false); void openReport(modalJob.id); }}>View ETL Report</Button>
              {!modalJob.repositoryDatasetId ? <Button onClick={() => { setProcessModalOpen(false); openPublish(modalJob); }}>Upload to Repository</Button> : null}
              <Button variant="ghost" onClick={() => setProcessModalOpen(false)}>Done</Button>
            </>
          ) : processVariant === 'error' ? (
            <>
              <Button onClick={() => { setProcessModalOpen(false); setActiveJob(null); setProcessError(''); }}>Start again</Button>
              <Button variant="ghost" onClick={() => setProcessModalOpen(false)}>Close</Button>
            </>
          ) : undefined
        }
      />

      <Modal
        open={Boolean(previewJobId)}
        title="Processed data preview"
        subtitle="First 10 rows of the persisted processed artifact."
        onClose={() => setPreviewJobId(null)}
        wide
        testId="etl-process-preview-modal"
      >
        {previewError ? <Alert tone="danger" title="Preview unavailable">{previewError}</Alert> : null}
        {!preview && !previewError ? <div className="muted">Loading preview…</div> : null}
        {preview ? (
          <>
            <div className="muted small" style={{ marginBottom: 12 }}>
              {formatNumber(preview.rowCount)} rows · {formatNumber(preview.columnCount)} columns{preview.truncated ? ' · showing first 10 rows' : ''}
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead><tr>{preview.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
                <tbody>
                  {preview.rows.map((row, index) => (
                    <tr key={index}>{preview.columns.map((column) => <td key={column}>{row[column] ?? ''}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : null}
      </Modal>

      <Modal
        open={Boolean(reportJobId)}
        title="ETL Report"
        subtitle="Persisted quality, preservation and verification details."
        onClose={() => setReportJobId(null)}
        wide
        testId="etl-process-report-modal"
        footer={
          reportJobId ? (
            <>
              <Button variant="secondary" onClick={() => void api.downloadEtlProcessJobReport(reportJobId).catch((error) => notify('error', error instanceof Error ? error.message : 'Could not download ETL report.'))}>Download ETL Report</Button>
              <Button onClick={() => setReportJobId(null)}>Close</Button>
            </>
          ) : undefined
        }
      >
        {reportError ? <Alert tone="danger" title="Report unavailable">{reportError}</Alert> : null}
        {!report && !reportError ? <div className="muted">Loading ETL report…</div> : null}
        {report ? (
          <div className="stack-sm">
            <div className="review-grid">
              <InfoRow label="Job ID"><code className="code small">{report.jobId}</code></InfoRow>
              <InfoRow label="Status"><Badge tone={statusTone(report.status)}>{report.status}</Badge></InfoRow>
              <InfoRow label="Rows in → out">{`${formatNumber(Number(report.summary.rows_in ?? 0))} → ${formatNumber(Number(report.summary.rows_out ?? 0))}`}</InfoRow>
              <InfoRow label="Columns in → out">{`${formatNumber(Number(report.summary.columns_in ?? 0))} → ${formatNumber(Number(report.summary.columns_out ?? 0))}`}</InfoRow>
              <InfoRow label="Verification passed">{displayValue(report.etlQualityReport.verificationPassed)}</InfoRow>
              <InfoRow label="Checksum"><code className="code small">{report.processedChecksumSha256?.slice(0, 20) || report.checksumSha256.slice(0, 20)}…</code></InfoRow>
            </div>
            <MajorityCleanupSummary
              report={(report.etlQualityReport.majorityCleanup as MajorityCleanupReport | undefined)
                ?? (report.summary.majority_cleanup as MajorityCleanupReport | undefined)}
            />
            {Object.entries(report.etlQualityReport).length ? (
              <div>
                <SectionTitle>Quality report</SectionTitle>
                <div className="review-grid">
                  {Object.entries(report.etlQualityReport).map(([key, value]) => (
                    <InfoRow key={key} label={key}>{displayValue(value)}</InfoRow>
                  ))}
                </div>
              </div>
            ) : null}
            {detailRows(report.summary).length ? (
              <div>
                <SectionTitle>Summary</SectionTitle>
                <div className="review-grid">
                  {detailRows(report.summary).map(([key, value]) => (
                    <InfoRow key={key} label={key}>{value}</InfoRow>
                  ))}
                </div>
              </div>
            ) : null}
            <div>
              <SectionTitle>Stage log ({report.logs.length})</SectionTitle>
              <div className="log-view">
                {report.logs.map((entry, index) => (
                  <div key={index} className="log-row">
                    <div className="stage-head">
                      <Badge tone={entry.level === 'ERROR' ? 'danger' : 'neutral'}>{entry.stage}</Badge>
                      <span className="muted small">{formatDateTime(entry.time)}</span>
                    </div>
                    <div>{entry.message}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : null}
      </Modal>

      <OperationProgressModal
        open={publishStage !== 'idle'}
        testId="etl-process-publish-modal"
        variant={publishStage === 'running' ? 'running' : publishStage === 'error' ? 'error' : 'success'}
        title="Upload processed dataset to My Repository"
        subtitle={publishJob?.title || 'Processed dataset'}
        percent={publishStage === 'success' ? 100 : 0}
        stage="Registering processed artifact (no ETL rerun)"
        error={publishError}
        dismissible={publishStage !== 'running'}
        onClose={() => setPublishStage('idle')}
        detail={
          publishStage === 'success'
            ? 'The processed artifact was registered as a Pending review dataset using the existing repository workflow.'
            : undefined
        }
        footer={
          publishStage === 'success'
            ? (
              <>
                <Button onClick={() => { setPublishStage('idle'); navigate(`/datasets/${encodeURIComponent(publishedDatasetId)}`); }}>
                  View dataset
                </Button>
                <Button variant="secondary" onClick={() => { setPublishStage('idle'); navigate(`/?uploaded=1&datasetId=${encodeURIComponent(publishedDatasetId)}&jobId=${encodeURIComponent(publishedJobId)}`); }}>
                  Done
                </Button>
              </>
            )
            : publishStage === 'error'
              ? <Button onClick={() => setPublishStage('idle')}>Close</Button>
              : undefined
        }
      />

      <Modal
        open={Boolean(publishJob) && publishStage === 'idle'}
        title="Upload processed dataset to My Repository"
        subtitle="Reuses the existing repository workflow and confirmation. Description is optional; the ETL pipeline is not rerun."
        onClose={() => setPublishJob(null)}
        testId="etl-process-publish-form"
      >
        <form className="stack-sm" onSubmit={(event) => void submitPublish(event)}>
          <Field label="Dataset title" required>
            <input className="input" value={publishTitle} onChange={(event) => setPublishTitle(event.target.value)} required maxLength={180} />
          </Field>
          <Field label="Description" hint="Optional — leave blank if not needed.">
            <textarea className="input" rows={3} value={publishDescription} onChange={(event) => setPublishDescription(event.target.value)} maxLength={2000} />
          </Field>
          <Field label="Domain" required>
            <select className="input" value={publishDomain} onChange={(event) => setPublishDomain(event.target.value)}>
              {domains.map((domain) => <option key={domain} value={domain}>{domain}</option>)}
            </select>
          </Field>
          <Field label="Access classification" required>
            <select className="input" value={publishAccess} onChange={(event) => setPublishAccess(event.target.value as AccessLevel)}>
              <option value="Open">Open</option>
              <option value="Controlled">Controlled</option>
              <option value="Restricted">Restricted</option>
            </select>
          </Field>
          <Field label="Dataset Visibility" required hint="Private by default. Only the owner can change it later.">
            <div className="visibility-options" role="radiogroup" aria-label="Dataset visibility">
              <label className={`visibility-option${publishVisibility === 'private' ? ' selected' : ''}`}>
                <input type="radio" name="etl-publish-visibility" value="private" checked={publishVisibility === 'private'} onChange={() => setPublishVisibility('private')} />
                <span className="visibility-option-icon" aria-hidden="true"><Lock size={16} /></span>
                <span className="visibility-option-copy"><strong>Private</strong><span>Only you can view and download this dataset.</span></span>
              </label>
              <label className={`visibility-option${publishVisibility === 'public' ? ' selected' : ''}`}>
                <input type="radio" name="etl-publish-visibility" value="public" checked={publishVisibility === 'public'} onChange={() => setPublishVisibility('public')} />
                <span className="visibility-option-icon" aria-hidden="true"><Globe size={16} /></span>
                <span className="visibility-option-copy"><strong>Public</strong><span>Anyone can view and download this dataset.</span></span>
              </label>
            </div>
          </Field>
          {publishError ? <Alert tone="danger" title="Upload failed">{publishError}</Alert> : null}
          <div className="inline-actions">
            <Button type="submit"><UploadCloud size={15} /> Upload to Repository</Button>
            <Button type="button" variant="ghost" onClick={() => setPublishJob(null)}>Cancel</Button>
          </div>
        </form>
      </Modal>
    </div>
  );
};

