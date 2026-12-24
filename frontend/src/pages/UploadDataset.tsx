import { useCallback, useEffect, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  FileCheck2,
  FileJson,
  FileSpreadsheet,
  FileText,
  Info,
  Loader2,
  Lock,
  LogOut,
  ShieldCheck,
  UploadCloud,
  X,
} from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  Field,
  InfoRow,
  OperationProgressModal,
  PageHeader,
  SectionTitle,
} from '../components/ui';
import { api, type UploadTransferStats } from '../lib/api';
import { combinedUploadPercent } from '../lib/uploadProgress';
import {
  createSubmissionGuard,
  describeStatusFetchFailure,
  runGuardedSubmission,
  statusFetchHttpStatus,
  uploadModalCopy,
} from '../lib/uploadReliability';
import { useDemo, type UploadInput } from '../store/DemoStore';
import { domains } from '../data/mockData';
import { extractFile, MAX_FILE_BYTES, UploadValidationError } from '../lib/extract';
import { formatBytes, formatNumber } from '../lib/format';
import { estimateStageEta, formatEta, formatThroughput, type StageEtaSample } from '../lib/progressEta';
import type {
  AccessLevel,
  EtlJob,
  ExtractPreview,
  FileFormat,
  SynthMedGeneratedDatasetDetail,
} from '../types';

const ACCESS_OPTIONS: { value: AccessLevel; title: string; description: string }[] = [
  {
    value: 'Open',
    title: 'Open',
    description: 'Metadata and file available to all authenticated researchers after governance approval.',
  },
  {
    value: 'Controlled',
    title: 'Controlled',
    description: 'Metadata is public; record-level access requires an approved data-use request.',
  },
  {
    value: 'Restricted',
    title: 'Restricted',
    description: 'Metadata summary only. Access requires sponsor and ethics approval.',
  },
];

type AutoEtlStage = 'idle' | 'running' | 'success' | 'failed';

const ETL_JOB_STORAGE_KEY = 'meddatahub.etl.activeJob';
const REQUIRED_FIELD_ORDER = ['file', 'title', 'domain', 'ageRange'] as const;
type RequiredField = (typeof REQUIRED_FIELD_ORDER)[number];

interface FormState {
  title: string;
  description: string;
  domain: string;
  access: AccessLevel;
  tags: string;
  ageRange: string;
  studyDesign: string;
  license: string;
  labelColumn: string;
  medicalOnly: boolean;
  removeDuplicates: boolean;
}

const emptyForm: FormState = {
  title: '',
  description: '',
  domain: '',
  access: 'Controlled',
  tags: '',
  ageRange: '',
  studyDesign: '',
  license: 'CC BY-NC 4.0',
  labelColumn: '',
  medicalOnly: false,
  removeDuplicates: false,
};

const formatIcon = (format: FileFormat) => {
  if (format === 'CSV') return <FileText size={22} />;
  if (format === 'JSON') return <FileJson size={22} />;
  return <FileSpreadsheet size={22} />;
};

export const UploadDataset = () => {
  const { uploadDataset, getSynthMedGeneratedDetail, notify, logout, user, refresh } = useDemo();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const generatedDatasetId = searchParams.get('generatedId') || '';
  const inputRef = useRef<HTMLInputElement>(null);
  const fileFieldRef = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLInputElement>(null);
  const domainRef = useRef<HTMLInputElement>(null);
  const ageRangeRef = useRef<HTMLInputElement>(null);
  const [generatedDetail, setGeneratedDetail] = useState<SynthMedGeneratedDatasetDetail | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<FileFormat | null>(null);
  const [checksum, setChecksum] = useState('');
  const [preview, setPreview] = useState<ExtractPreview | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [extractError, setExtractError] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [generatedError, setGeneratedError] = useState('');
  const [autoEtlStage, setAutoEtlStage] = useState<AutoEtlStage>('idle');
  const [autoEtlJob, setAutoEtlJob] = useState<EtlJob | null>(null);
  const [autoEtlError, setAutoEtlError] = useState('');
  const [autoEtlStatusError, setAutoEtlStatusError] = useState('');
  const [autoEtlStatusErrorCode, setAutoEtlStatusErrorCode] = useState<number | null>(null);
  const [etlPeakProgress, setEtlPeakProgress] = useState(0);
  const [uploadTransferPercent, setUploadTransferPercent] = useState<number | null>(null);
  const [transferStats, setTransferStats] = useState<UploadTransferStats | null>(null);
  const [etlEtaSeconds, setEtlEtaSeconds] = useState<number | null>(null);
  const submitGuardRef = useRef(createSubmissionGuard());
  const etlPollTimerRef = useRef<number | null>(null);
  const etlJobIdRef = useRef('');
  const etlTaskRef = useRef('General clinical research');
  const etlPeakProgressRef = useRef(0);
  const etaSamplesRef = useRef<StageEtaSample[]>([]);
  const etlTerminalHandledRef = useRef(false);
  const etlRecoveredRef = useRef(false);

  useEffect(() => {
    if (!generatedDatasetId) return;
    let active = true;
    setGeneratedError('');
    void getSynthMedGeneratedDetail(generatedDatasetId)
      .then((detail) => {
        if (!active) return;
        setGeneratedDetail(detail);
        setForm((prev) => ({
          ...prev,
          title: prev.title || detail.datasetName || 'Synthetic dataset',
          description:
            prev.description ||
            `Synthetic cohort generated from ${detail.sourceDatasetName} using ${detail.selectedModel || detail.modelName || 'SynthMed'}.`,
          access: 'Controlled',
        }));
      })
      .catch((error: unknown) => {
        if (active) setGeneratedError(error instanceof Error ? error.message : 'Generated dataset could not be loaded.');
      });
    return () => {
      active = false;
    };
  }, [generatedDatasetId, getSynthMedGeneratedDetail]);

  const handleFile = useCallback(
    async (candidate: File) => {
      setExtractError('');
      setPreview(null);
    setChecksum('');
    setFile(candidate);
    setErrors((prev) => {
      const next = { ...prev };
      delete next.file;
      return next;
    });
    setExtracting(true);
      try {
        const result = await extractFile(candidate);
        setPreview(result.preview);
        setChecksum(result.checksum);
        setFormat(result.format);
        const baseName = candidate.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
        setForm((prev) => ({
          ...prev,
          title: prev.title || baseName.slice(0, 120),
          labelColumn:
            prev.labelColumn ||
            result.preview.columns.find((column) =>
              /(outcome|label|target|diagnosis|flag|status|score)/i.test(column.name),
            )?.name ||
            '',
        }));
        notify('success', 'File validated locally', `${candidate.name} · ${formatNumber(result.preview.rowCount)} rows profiled in the browser.`);
      } catch (error) {
        const message =
          error instanceof UploadValidationError
            ? error.message
            : 'The file could not be parsed. Check that it is not corrupt or password protected.';
        setExtractError(message);
        setFormat(null);
        notify('error', 'File validation failed', message);
      } finally {
        setExtracting(false);
      }
    },
    [notify],
  );

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    const dropped = event.dataTransfer.files?.[0];
    if (dropped) void handleFile(dropped);
  };

  const onInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = event.target.files?.[0];
    if (selected) void handleFile(selected);
    event.target.value = '';
  };

  const clearFile = () => {
    setFile(null);
    setPreview(null);
    setFormat(null);
    setChecksum('');
    setExtractError('');
  };

  const setField = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => {
      const next = { ...prev };
      delete next[key as string];
      return next;
    });
  };

  const validateForm = () => {
    const next: Record<string, string> = {};
    if (!generatedDatasetId && (!file || !preview || !format)) next.file = 'Select and validate a dataset file first.';
    if (form.title.trim().length < 4) next.title = 'Provide a dataset title of at least 4 characters.';
    if (!form.domain.trim()) next.domain = 'Choose a medical domain.';
    if (!form.ageRange.trim()) next.ageRange = 'State the age range covered by the dataset.';
    const firstInvalid = REQUIRED_FIELD_ORDER.find((field) => Boolean(next[field])) ?? null;
    setErrors(next);
    return { valid: firstInvalid === null, firstInvalid };
  };

  const focusInvalidField = (field: RequiredField | null) => {
    if (!field) return;
    const target: HTMLElement | null =
      field === 'file'
        ? fileFieldRef.current
        : field === 'title'
          ? titleRef.current
          : field === 'domain'
            ? domainRef.current
            : ageRangeRef.current;
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.focus({ preventScroll: true });
  };


  const stopEtlPolling = useCallback(() => {
    if (etlPollTimerRef.current !== null) {
      window.clearInterval(etlPollTimerRef.current);
      etlPollTimerRef.current = null;
    }
  }, []);

  const recordStatusFetchFailure = useCallback((jobId: string, error: unknown) => {
    setAutoEtlStatusError(describeStatusFetchFailure(jobId, error));
    setAutoEtlStatusErrorCode(statusFetchHttpStatus(error));
  }, []);

  const handleEtlJobUpdate = useCallback(
    (job: EtlJob) => {
      setAutoEtlStatusError('');
      setAutoEtlStatusErrorCode(null);
      setAutoEtlJob((previous) =>
        previous && previous.progress > job.progress ? { ...job, progress: previous.progress } : job,
      );
      const progress = Math.max(etlPeakProgressRef.current, job.progress);
      if (progress !== etlPeakProgressRef.current) {
        etlPeakProgressRef.current = progress;
        setEtlPeakProgress(progress);
        const samples = etaSamplesRef.current;
        if (!samples.length || progress > samples[samples.length - 1].progress) {
          samples.push({ progress, atMs: Date.now() });
          if (samples.length > 12) samples.shift();
          setEtlEtaSeconds(estimateStageEta(samples, progress));
        }
      }
      if (job.status === 'Completed') {
        stopEtlPolling();
        sessionStorage.removeItem(ETL_JOB_STORAGE_KEY);
        if (!etlTerminalHandledRef.current) {
          etlTerminalHandledRef.current = true;
          setAutoEtlStage('success');
          void refresh().catch(() => undefined);
        }
        return;
      }
      if (['Failed', 'Cancelled', 'Rejected'].includes(job.status)) {
        stopEtlPolling();
        sessionStorage.removeItem(ETL_JOB_STORAGE_KEY);
        if (!etlTerminalHandledRef.current) {
          etlTerminalHandledRef.current = true;
          setAutoEtlStage('failed');
          setAutoEtlError(job.errorMessage || job.rejectionReason || `ETL job ended as ${job.status}.`);
        }
      }
    },
    [refresh, stopEtlPolling],
  );

  const pollEtlJob = useCallback(
    async (jobId: string) => {
      try {
        handleEtlJobUpdate(await api.getJob(jobId));
      } catch (error) {
        recordStatusFetchFailure(jobId, error);
        // Keep polling: backend may be busy processing a large file or temporarily unreachable.
      }
    },
    [handleEtlJobUpdate, recordStatusFetchFailure],
  );

  const startEtlPolling = useCallback(
    (jobId: string) => {
      stopEtlPolling();
      etlJobIdRef.current = jobId;
      etlTerminalHandledRef.current = false;
      sessionStorage.setItem(ETL_JOB_STORAGE_KEY, jobId);
      setAutoEtlStage('running');
      void pollEtlJob(jobId);
      etlPollTimerRef.current = window.setInterval(() => void pollEtlJob(jobId), 1500);
    },
    [pollEtlJob, stopEtlPolling],
  );

  useEffect(() => {
    if (etlRecoveredRef.current) return;
    etlRecoveredRef.current = true;
    const storedJobId = sessionStorage.getItem(ETL_JOB_STORAGE_KEY);
    if (storedJobId) startEtlPolling(storedJobId);
  }, [startEtlPolling]);

  useEffect(() => () => stopEtlPolling(), [stopEtlPolling]);

  const clearEtlSession = useCallback(() => {
    stopEtlPolling();
    sessionStorage.removeItem(ETL_JOB_STORAGE_KEY);
    setAutoEtlStatusError('');
    setAutoEtlStatusErrorCode(null);
  }, [stopEtlPolling]);

  const closeEtlModal = useCallback(() => {
    clearEtlSession();
    setAutoEtlStage('idle');
    setAutoEtlJob(null);
    setAutoEtlError('');
    setAutoEtlStatusError('');
    setAutoEtlStatusErrorCode(null);
    etlPeakProgressRef.current = 0;
    setEtlPeakProgress(0);
    setUploadTransferPercent(null);
    setTransferStats(null);
    setEtlEtaSeconds(null);
    etaSamplesRef.current = [];
    setSubmitting(false);
  }, [clearEtlSession]);

  const runAutoEtl = async (
    jobId: string,
    researchTask: string,
    initialStatusError: string | null = null,
    initialStatusErrorCode: number | null = null,
  ) => {
    etlTaskRef.current = researchTask;
    if (initialStatusError) {
      setAutoEtlStatusError(initialStatusError);
      setAutoEtlStatusErrorCode(initialStatusErrorCode);
    }
    startEtlPolling(jobId);
    try {
      await api.profileJob(jobId);
      await api.runJob(jobId, researchTask);
    } catch (error) {
      let statusError: unknown = error;
      const job = await api.getJob(jobId).catch((fetchError: unknown) => {
        statusError = fetchError;
        return null;
      });
      if (job) {
        handleEtlJobUpdate(job);
      } else {
        recordStatusFetchFailure(jobId, statusError);
      }
    }
  };

  const retryEtl = async () => {
    const jobId = etlJobIdRef.current || autoEtlJob?.id;
    if (!jobId) return;
    setAutoEtlError('');
    setAutoEtlStatusError('');
    setAutoEtlStatusErrorCode(null);
    setAutoEtlStage('running');
    try {
      await api.retryEtlJob(jobId);
      startEtlPolling(jobId);
      await api.runJob(jobId, etlTaskRef.current);
    } catch (error) {
      let statusError: unknown = error;
      const job = await api.getJob(jobId).catch((fetchError: unknown) => {
        statusError = fetchError;
        return null;
      });
      if (job) {
        handleEtlJobUpdate(job);
      } else {
        recordStatusFetchFailure(jobId, statusError);
      }
    }
  };

  const retryStatusFetch = useCallback(async () => {
    const jobId = etlJobIdRef.current || autoEtlJob?.id;
    if (!jobId) return;
    try {
      handleEtlJobUpdate(await api.getJob(jobId));
    } catch (error) {
      recordStatusFetchFailure(jobId, error);
    }
  }, [autoEtlJob?.id, handleEtlJobUpdate, recordStatusFetchFailure]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (submitGuardRef.current.isActive()) return;
    const validation = validateForm();
    if (!validation.valid || (!generatedDatasetId && (!file || !preview || !format))) {
      focusInvalidField(validation.firstInvalid);
      notify('error', 'Upload not started', 'Fix the highlighted fields and try again.');
      return;
    }

    await runGuardedSubmission(submitGuardRef.current, async () => {
      const input: UploadInput = {
        file: generatedDatasetId ? undefined : file ?? undefined,
        checksum: generatedDatasetId ? undefined : checksum,
        preview: generatedDatasetId ? undefined : preview ?? undefined,
        format: generatedDatasetId ? undefined : format ?? undefined,
        generatedDatasetId: generatedDatasetId || undefined,
        title: form.title,
        description: form.description,
        domain: form.domain.trim(),
        access: form.access,
        tags: form.tags
          .split(',')
          .map((tag) => tag.trim().toLowerCase())
          .filter(Boolean),
        ageRange: form.ageRange,
        studyDesign: form.studyDesign,
        license: form.license,
        labelColumn: form.labelColumn,
        medicalOnly: form.medicalOnly,
        removeDuplicates: form.removeDuplicates,
      };

      setSubmitting(true);
      setAutoEtlError('');
      setAutoEtlStatusError('');
      setAutoEtlStatusErrorCode(null);
      etlPeakProgressRef.current = 0;
      setEtlPeakProgress(0);
      etaSamplesRef.current = [];
      setEtlEtaSeconds(null);
      setAutoEtlStage('running');
      setUploadTransferPercent(generatedDatasetId ? 100 : 0);
      setTransferStats(null);
      try {
        const result = await uploadDataset(
          input,
          setUploadTransferPercent,
          generatedDatasetId ? undefined : setTransferStats,
        );
        setUploadTransferPercent(100);
        setFile(null);
        setPreview(null);
        setFormat(null);
        setChecksum('');
        setErrors({});
        await runAutoEtl(
          result.jobId,
          'General clinical research',
          result.statusFetchError,
          result.statusFetchStatus,
        );
      } catch (error) {
        stopEtlPolling();
        setAutoEtlStage('failed');
        setAutoEtlError(error instanceof Error ? error.message : 'The upload pipeline could not be completed.');
      } finally {
        setSubmitting(false);
      }
    });
  };

  const modalCopy = uploadModalCopy({
    stage: autoEtlStage === 'idle' ? 'running' : autoEtlStage,
    job: autoEtlJob,
    statusFetchError: autoEtlStatusError,
    statusFetchStatus: autoEtlStatusErrorCode,
    uploadError: autoEtlError,
    formatCount: formatNumber,
    transferPercent: uploadTransferPercent,
    transferStats,
    etlEtaLabel: formatEta(etlEtaSeconds),
    formatBytes,
    formatSpeed: formatThroughput,
    formatEta,
  });

  return (
    <>
      <PageHeader
        eyebrow="Contribute data"
        title="Upload to Repository"
        description="Register a local file or a generated synthetic dataset, then extract, transform, validate and load it through the governed ETL pipeline."
        actions={
          <Link to="/repository">
            <Button variant="secondary">My Repository</Button>
          </Link>
        }
      />


      {generatedDatasetId ? (
        <Card data-testid="upload-generated-banner">
          <CardHeader title="Generated dataset selected" subtitle="The stored synthetic file will be resolved by ID on the server" />
          {generatedError ? <Alert tone="danger" title="Generated dataset unavailable">{generatedError}</Alert> : null}
          <div className="review-grid">
            <InfoRow label="Generated dataset ID"><code className="code small">{generatedDatasetId}</code></InfoRow>
            <InfoRow label="Name">{generatedDetail?.datasetName || 'Loading…'}</InfoRow>
            <InfoRow label="Source">{generatedDetail?.sourceDatasetName || '—'}</InfoRow>
            <InfoRow label="Model">{generatedDetail?.selectedModel || generatedDetail?.modelName || '—'}</InfoRow>
            <InfoRow label="Records">{generatedDetail ? formatNumber(generatedDetail.recordCount) : '—'}</InfoRow>
            <InfoRow label="Storage">Server-side generated file</InfoRow>
          </div>
        </Card>
      ) : null}

      <OperationProgressModal
        open={autoEtlStage !== 'idle'}
        testId="auto-etl-panel"
        variant={autoEtlStage === 'success' ? 'success' : autoEtlStage === 'failed' ? 'error' : 'running'}
        title={modalCopy.title}
        subtitle={modalCopy.subtitle}
        percent={
          autoEtlStage === 'success'
            ? 100
            : combinedUploadPercent(
                uploadTransferPercent,
                Math.max(etlPeakProgress, autoEtlJob?.progress ?? 0),
              )
        }
        indeterminate={
          autoEtlStage === 'running' &&
          uploadTransferPercent === 100 &&
          Math.max(etlPeakProgress, autoEtlJob?.progress ?? 0) <= (autoEtlJob?.progress ?? 0) &&
          ['Processing', 'Running', 'Profiling', 'Approved', 'Queued'].includes(autoEtlJob?.status ?? '')
        }
        stage={modalCopy.stageLabel}
        detail={modalCopy.detail}
        error={modalCopy.error}
        onClose={closeEtlModal}
        dismissible={autoEtlStage !== 'running'}
        footer={
          autoEtlStage === 'success' ? (
            <>
              <Button onClick={() => {
                clearEtlSession();
                navigate(`/datasets/${encodeURIComponent(autoEtlJob?.datasetId || '')}`);
              }}>
                View dataset
              </Button>
              <Button variant="secondary" onClick={() => {
                clearEtlSession();
                navigate(`/etl?job=${encodeURIComponent(autoEtlJob?.id || '')}`);
              }}>
                View ETL report
              </Button>
              <Button variant="ghost" onClick={() => {
                clearEtlSession();
                setAutoEtlStage('idle');
                navigate(
                  `/?uploaded=1&datasetId=${encodeURIComponent(autoEtlJob?.datasetId || '')}&jobId=${encodeURIComponent(autoEtlJob?.id || '')}`,
                );
              }}>
                Done
              </Button>
            </>
          ) : autoEtlStage === 'failed' ? (
            <>
              <Button onClick={() => void retryEtl()}>Retry</Button>
              <Button variant="secondary" onClick={() => {
                clearEtlSession();
                navigate('/etl');
              }}>
                Open ETL processing
              </Button>
              <Button variant="ghost" onClick={closeEtlModal}>Try another upload</Button>
            </>
          ) : autoEtlStatusError ? (
            <>
              <Button onClick={() => void retryStatusFetch()}>Retry status</Button>
              <Button variant="secondary" onClick={() => {
                clearEtlSession();
                navigate('/etl');
              }}>
                Open ETL processing
              </Button>
            </>
          ) : (
            <span className="muted small">Keep this window open until processing finishes.</span>
          )
        }
      />

      {autoEtlStage === 'idle' ? (
      <form onSubmit={submit} className="upload-layout">
        <div className="upload-main">
          {!generatedDatasetId ? (
          <Card>
            <CardHeader title="1 · Select a file" subtitle="CSV, XLSX or JSON · maximum 25 MB" />
            <div
              ref={fileFieldRef}
              tabIndex={-1}
              data-testid="upload-file-field"
              className={errors.file ? 'upload-file-field field-invalid' : 'upload-file-field'}
              aria-invalid={Boolean(errors.file)}
              aria-describedby={errors.file ? 'file-error' : undefined}
            >
            {!file ? (
              <div
                className={`dropzone ${dragOver ? 'dropzone-active' : ''} ${errors.file ? 'dropzone-invalid' : ''}`}
                onDragOver={(event) => {
                  event.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={onDrop}
                onClick={() => inputRef.current?.click()}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') inputRef.current?.click();
                }}
                role="button"
                tabIndex={0}
                aria-label="Choose a dataset file"
                aria-invalid={Boolean(errors.file)}
              >
                <div className="dropzone-icon"><UploadCloud size={26} /></div>
                <strong>Drop your dataset here, or browse files</strong>
                <span>CSV · XLSX · JSON — up to {formatBytes(MAX_FILE_BYTES)}</span>
                <span className="dropzone-note">Files are validated for extension, content signature, size and parseability.</span>
              </div>
            ) : (
              <div className="file-card">
                <div className="file-icon">{format ? formatIcon(format) : <FileText size={22} />}</div>
                <div className="file-meta">
                  <strong>{file.name}</strong>
                  <span>
                    {formatBytes(file.size)} · {format ?? 'Detecting format'}
                    {extracting ? ' · Parsing…' : preview ? ` · ${formatNumber(preview.rowCount)} rows · ${preview.columnCount} columns` : ''}
                  </span>
                  {checksum ? <code className="checksum">SHA-256 {checksum}</code> : null}
                </div>
                {extracting ? <Loader2 className="spin" size={18} /> : (
                  <button type="button" className="icon-btn" onClick={clearFile} aria-label="Remove file">
                    <X size={16} />
                  </button>
                )}
              </div>
            )}
            <input
              ref={inputRef}
              type="file"
              accept=".csv,.xlsx,.json"
              onChange={onInputChange}
              hidden
              data-testid="upload-file-input"
            />
            {errors.file ? <div id="file-error" className="field-error" role="alert">{errors.file}</div> : null}
            </div>
            {extractError ? (
              <Alert tone="danger" title="File rejected">
                {extractError}
              </Alert>
            ) : null}

            {preview ? (
              <>
                <div className="profile-summary">
                  <div><span>Rows</span><strong>{formatNumber(preview.rowCount)}</strong></div>
                  <div><span>Columns</span><strong>{preview.columnCount}</strong></div>
                  <div><span>Missing cells</span><strong>{preview.missingPct}%</strong></div>
                  <div><span>Duplicate rows</span><strong>{formatNumber(preview.duplicateRows)}</strong></div>
                  <div><span>Sheet</span><strong>{preview.sheetName}</strong></div>
                </div>
                <SectionTitle>Detected columns</SectionTitle>
                <div className="table-wrap table-scroll">
                  <table className="table table-compact">
                    <thead>
                      <tr>
                        <th>Column</th>
                        <th>Inferred type</th>
                        <th className="num">Missing</th>
                        <th className="num">Unique</th>
                        <th>Sample values</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.columns.map((column) => (
                        <tr key={column.name}>
                          <td><code className="code">{column.name}</code></td>
                          <td><Badge tone={column.inferredType === 'Mixed' ? 'warning' : 'neutral'}>{column.inferredType}</Badge></td>
                          <td className="num">{column.missingPct}%</td>
                          <td className="num">{formatNumber(column.uniqueSample)}</td>
                          <td className="muted small">{column.sampleValues.join(' · ') || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="field-hint">
                  Types are inferred from the first parsed rows and may not reflect clinical definitions. All columns and
                  rows are preserved by default; filtering and duplicate removal can be enabled below.
                </p>
              </>
            ) : null}
          </Card>
          ) : null}

          <Card>
            <CardHeader title="2 · Describe the dataset" subtitle="Metadata is required for discovery and governance" />
            <div className="form-grid">
              <Field label="Dataset title" required error={errors.title} htmlFor="title">
                <input
                  ref={titleRef}
                  id="title"
                  className={errors.title ? 'input input-invalid' : 'input'}
                  value={form.title}
                  onChange={(event) => setField('title', event.target.value)}
                  placeholder="e.g. Adolescent Asthma Follow-up Cohort"
                  aria-invalid={Boolean(errors.title)}
                  aria-describedby={errors.title ? 'title-error' : undefined}
                />
              </Field>
              <Field label="Medical domain" required error={errors.domain} htmlFor="domain">
                <input
                  ref={domainRef}
                  id="domain"
                  list="domain-options"
                  className={errors.domain ? 'input input-invalid' : 'input'}
                  value={form.domain}
                  onChange={(event) => setField('domain', event.target.value)}
                  placeholder="Select or type a medical domain"
                  aria-invalid={Boolean(errors.domain)}
                  aria-describedby={errors.domain ? 'domain-error' : undefined}
                />
                <datalist id="domain-options">
                  {domains.map((domain) => (
                    <option key={domain} value={domain} />
                  ))}
                </datalist>
              </Field>
              <div className="field span-2">
                <Field label="Description" hint="Optional" htmlFor="description">
                  <textarea
                    id="description"
                    className="input textarea"
                    rows={4}
                    value={form.description}
                    onChange={(event) => setField('description', event.target.value)}
                    placeholder="Describe the population, collection method, variables and any known limitations."
                  />
                </Field>
              </div>
              <Field label="Age range" required error={errors.ageRange} htmlFor="ageRange">
                <input
                  ref={ageRangeRef}
                  id="ageRange"
                  className={errors.ageRange ? 'input input-invalid' : 'input'}
                  value={form.ageRange}
                  onChange={(event) => setField('ageRange', event.target.value)}
                  placeholder="e.g. 0–17 years"
                  aria-invalid={Boolean(errors.ageRange)}
                  aria-describedby={errors.ageRange ? 'ageRange-error' : undefined}
                />
              </Field>

              <Field label="Study design" htmlFor="studyDesign">
                <input
                  id="studyDesign"
                  className="input"
                  value={form.studyDesign}
                  onChange={(event) => setField('studyDesign', event.target.value)}
                  placeholder="e.g. Retrospective cohort"
                />
              </Field>
              <Field label="Licence" htmlFor="license">
                <input
                  id="license"
                  className="input"
                  value={form.license}
                  onChange={(event) => setField('license', event.target.value)}
                />
              </Field>
              <Field label="Tags" hint="Comma-separated, used for repository search." htmlFor="tags">
                <input
                  id="tags"
                  className="input"
                  value={form.tags}
                  onChange={(event) => setField('tags', event.target.value)}
                  placeholder="asthma, paediatrics, admissions"
                />
              </Field>
            </div>

            <SectionTitle>Access classification</SectionTitle>
            <div className="access-options">
              {ACCESS_OPTIONS.map((option) => (
                <label key={option.value} className={`access-option ${form.access === option.value ? 'selected' : ''}`}>
                  <input
                    type="radio"
                    name="access"
                    value={option.value}
                    checked={form.access === option.value}
                    onChange={() => setField('access', option.value)}
                  />
                  <div>
                    <strong>{option.title === 'Open' ? <>{option.title} <Info size={13} /></> : option.title}</strong>
                    <span>{option.description}</span>
                  </div>
                </label>
              ))}
            </div>
            <SectionTitle>ETL preservation (optional)</SectionTitle>
            <p className="field-hint">
              All source columns and rows are preserved by default. Enable these only when the output should be filtered
              or deduplicated.
            </p>
            <label className="toggle-row">
              <div>
                <strong>Medical-only column selection</strong>
                <span>Exclude non-medical, identifier, and free-text columns from the processed output.</span>
              </div>
              <input
                type="checkbox"
                className="toggle-input"
                checked={form.medicalOnly}
                onChange={(event) => setField('medicalOnly', event.target.checked)}
              />
            </label>
            <label className="toggle-row">
              <div>
                <strong>Remove exact duplicate rows</strong>
                <span>Drop exact duplicates across retained columns. Duplicates are reported but kept when disabled.</span>
              </div>
              <input
                type="checkbox"
                className="toggle-input"
                checked={form.removeDuplicates}
                onChange={(event) => setField('removeDuplicates', event.target.checked)}
              />
            </label>

            <Alert tone="warning">
              Uploading does not publish a dataset. Every dataset enters governance review, and file downloads remain
              disabled for pending or rejected datasets.
            </Alert>

          </Card>

          <Card>
            <CardHeader title="3 · Review and submit" subtitle="A dataset ID, checksum and ETL job are created on submit" />
            <div className="review-grid">
              <InfoRow label="Source">{generatedDatasetId ? `Generated dataset ${generatedDatasetId}` : file ? file.name : 'No file selected'}</InfoRow>
              <InfoRow label="Format">{generatedDetail?.fileFormat ?? format ?? '—'}</InfoRow>
              <InfoRow label="Rows / columns">{generatedDetail ? `${formatNumber(generatedDetail.recordCount)} / ${generatedDetail.columnCount}` : preview ? `${formatNumber(preview.rowCount)} / ${preview.columnCount}` : '—'}</InfoRow>
              <InfoRow label="Missing cells">{preview ? `${preview.missingPct}%` : 'Server profile on submit'}</InfoRow>
              <InfoRow label="Checksum">{checksum ? <code className="code small">{checksum.slice(0, 24)}…</code> : generatedDetail ? <code className="code small">server-verified</code> : '—'}</InfoRow>
              <InfoRow label="Access">{form.access}</InfoRow>
              <InfoRow label="Domain">{form.domain}</InfoRow>
              <InfoRow label="Label column">{form.labelColumn || 'None'}</InfoRow>
              <InfoRow label="Columns / rows">
                {form.medicalOnly ? 'Medical-only selection' : 'Preserve all columns'} ·{' '}
                {form.removeDuplicates ? 'Remove exact duplicates' : 'Keep duplicate rows'}
              </InfoRow>
            </div>

            <div className="form-actions">
              <Button type="submit" disabled={extracting || submitting} icon={<UploadCloud size={16} />}>
                {submitting ? 'Submitting…' : 'Upload to Repository'}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setForm(emptyForm);
                  clearFile();
                  setErrors({});
                }}
              >
                Reset form
              </Button>
            </div>
          </Card>
        </div>

        <aside className="upload-side">
          <Card>
            <CardHeader title="Before you upload" subtitle="Data contribution checklist" />
            <ul className="checklist">
              <li><ShieldCheck size={16} /><span>Use synthetic data only. Never upload identifiable patient records.</span></li>
              <li><FileCheck2 size={16} /><span>First worksheet is used for XLSX; include a clear header row.</span></li>
              <li><Lock size={16} /><span>Choose an access class. Uploading never makes a file public automatically.</span></li>
              <li><Info size={16} /><span>Original files are preserved. Transformations are documented, not silent.</span></li>
            </ul>
          </Card>

          <Card>
            <CardHeader title="Pipeline preview" subtitle="What happens after submission" />
            <ol className="pipeline-steps">
              <li><span>1</span><div><strong>Extract</strong><p>Parse file, infer types, compute row/column and missing-value profiles.</p></div></li>
              <li><span>2</span><div><strong>Transform</strong><p>Retain medical columns and apply mappings automatically.</p></div></li>
              <li><span>3</span><div><strong>Load</strong><p>Store a new version, write logs and verify the processed output.</p></div></li>
              <li><span>4</span><div><strong>Governance review</strong><p>An authorised reviewer approves access classification before publication.</p></div></li>
            </ol>
          </Card>
        </aside>
      </form>
      ) : null}
      {user ? (
        <Button
          type="button"
          variant="ghost"
          icon={<LogOut size={16} />}
          onClick={() => logout()}
          style={{ marginTop: 16 }}
        >
          Sign out
        </Button>
      ) : null}
    </>
  );
};
