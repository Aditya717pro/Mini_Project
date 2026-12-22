/**
 * Pure helpers for separating a committed upload from its follow-up status fetch.
 * No React, browser globals or API configuration are used here so these rules
 * can be unit-tested directly.
 */

export interface IdentifiedRecord {
  id: string;
}

export interface EtlJobStatusSnapshot {
  id: string;
  status?: string;
  currentStage?: string;
  rowsIn?: number;
  rowsOut?: number;
}

export interface UploadIdentifiers {
  datasetId: string;
  jobId: string;
}

export interface UploadCompletion<TJob extends EtlJobStatusSnapshot = EtlJobStatusSnapshot>
  extends UploadIdentifiers {
  job: TJob | null;
  statusFetchError: string | null;
  statusFetchStatus: number | null;
}

export type UploadModalStage = 'running' | 'success' | 'failed';

export interface UploadModalCopy {
  title: string;
  subtitle: string;
  stageLabel: string;
  detail: string;
  error: string;
}

export interface SubmissionGuard {
  tryStart(): boolean;
  release(): void;
  isActive(): boolean;
}

/** Synchronous single-flight guard; no await occurs between check and claim. */
export const createSubmissionGuard = (): SubmissionGuard => {
  let active = false;
  return {
    tryStart: () => {
      if (active) return false;
      active = true;
      return true;
    },
    release: () => {
      active = false;
    },
    isActive: () => active,
  };
};

export interface GuardedSubmissionResult<T> {
  started: boolean;
  result?: T;
}

export const runGuardedSubmission = async <T>(
  guard: SubmissionGuard,
  operation: () => Promise<T>,
): Promise<GuardedSubmissionResult<T>> => {
  if (!guard.tryStart()) return { started: false };
  try {
    return { started: true, result: await operation() };
  } finally {
    guard.release();
  }
};

const errorText = (error: unknown): string =>
  error instanceof Error && error.message ? error.message : String(error) || 'Unknown error';

const appendSentence = (text: string, sentence: string): string =>
  `${text.replace(/[.!?]+$/, '')}. ${sentence}`;

const errorDetailOf = (error: unknown): string => {
  if (typeof error === 'object' && error !== null) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) return detail.trim();
  }
  return errorText(error);
};

export const describeNetworkFailure = (error: unknown, endpoint?: string): string => {
  const location = endpoint ? ` ${endpoint}` : '';
  return `Cannot reach the MedDataHub backend${location}: ${errorText(error)}. ` +
    'Check that the API server is running, then retry the operation.';
};

/** Returns a real HTTP status only; transport failures (status 0) return null. */
export const statusFetchHttpStatus = (error: unknown): number | null => {
  if (typeof error !== 'object' || error === null) return null;
  const status = (error as { status?: unknown }).status;
  return typeof status === 'number' && Number.isFinite(status) && status > 0 ? status : null;
};

export type StatusFetchFailureKind = 'network' | 'http' | 'permission' | 'not-found';

export const statusFetchFailureKind = (status: number | null): StatusFetchFailureKind => {
  if (status === 403) return 'permission';
  if (status === 404) return 'not-found';
  return status === null ? 'network' : 'http';
};

const statusFromErrorText = (message: string | null): number | null => {
  if (!message) return null;
  const match = message.match(/HTTP (\d{3})/);
  return match ? Number(match[1]) : null;
};

const describeHttpStatusFailure = (jobId: string, status: number, detail: string): string => {
  const suffix = detail ? ` Backend detail: ${detail}` : '';
  if (status === 403) {
    return `ETL status for job ${jobId} could not be retrieved: permission denied (HTTP 403).${suffix}`;
  }
  if (status === 404) {
    return `ETL status for job ${jobId} could not be retrieved: ETL job not found (HTTP 404).${suffix}`;
  }
  return `ETL status for job ${jobId} could not be retrieved (HTTP ${status}).${suffix}`;
};

export const describeStatusFetchFailure = (jobId: string, error: unknown): string => {
  const status = statusFetchHttpStatus(error);
  if (status !== null) {
    return describeHttpStatusFailure(jobId, status, errorDetailOf(error));
  }
  return `ETL status for job ${jobId} is temporarily unavailable: ${errorText(error)}`;
};

export const upsertById = <T extends IdentifiedRecord>(items: T[], item: T): T[] => [
  item,
  ...items.filter((existing) => existing.id !== item.id),
];

interface CompleteUploadArgs<TRecord extends IdentifiedRecord, TJob extends EtlJobStatusSnapshot> {
  upload: () => Promise<{ record: TRecord; jobId: string }>;
  fetchJob: (jobId: string) => Promise<TJob>;
}

/**
 * Calls the upload exactly once. A failed initial status fetch is returned as
 * recoverable state; it never turns a committed upload into a failed upload.
 */
export const completeUpload = async <
  TRecord extends IdentifiedRecord,
  TJob extends EtlJobStatusSnapshot,
>({
  upload,
  fetchJob,
}: CompleteUploadArgs<TRecord, TJob>): Promise<{
  record: TRecord;
  completion: UploadCompletion<TJob>;
}> => {
  const { record, jobId } = await upload();
  const identifiers: UploadIdentifiers = { datasetId: record.id, jobId };

  try {
    const job = await fetchJob(jobId);
    return {
      record,
      completion: { ...identifiers, job, statusFetchError: null, statusFetchStatus: null },
    };
  } catch (error) {
    return {
      record,
      completion: {
        ...identifiers,
        job: null,
        statusFetchError: describeStatusFetchFailure(jobId, error),
        statusFetchStatus: statusFetchHttpStatus(error),
      },
    };
  }
};

export const applyRecoveredJobStatus = <TJob extends EtlJobStatusSnapshot>(
  completion: UploadCompletion<TJob>,
  job: TJob,
): UploadCompletion<TJob> => ({
  ...completion,
  job,
  statusFetchError: null,
  statusFetchStatus: null,
});

export const stageLabelForJob = (job: EtlJobStatusSnapshot | null): string => {
  if (!job) return 'Creating ETL job';
  if (job.status === 'Queued') return 'Extracting source file';
  if (job.status === 'Profiling') return 'Profiling medical columns';
  if (job.status === 'Approved') return 'Applying medical-only mappings';
  if (job.status === 'Processing' || job.status === 'Running') {
    if (job.currentStage === 'verify') return 'Verifying processed output';
    if (job.currentStage === 'load') return 'Loading processed dataset';
    if (job.currentStage === 'transform') return 'Transforming medical columns';
    return 'Extracting source file';
  }
  return 'Finalising repository record';
};

export interface UploadModalState {
  stage: UploadModalStage;
  job: EtlJobStatusSnapshot | null;
  statusFetchError: string | null;
  statusFetchStatus?: number | null;
  uploadError: string;
  formatCount?: (value: number) => string;
  transferPercent?: number | null;
}

export const uploadModalCopy = ({
  stage,
  job,
  statusFetchError,
  statusFetchStatus = null,
  uploadError,
  formatCount = (value) => String(value),
  transferPercent = null,
}: UploadModalState): UploadModalCopy => {
  if (stage === 'success') {
    return {
      title: 'Uploaded successfully!',
      subtitle: 'Your dataset has been uploaded successfully.',
      stageLabel: 'Completed',
      detail: job
        ? `Backend status ${job.status} · ${formatCount(job.rowsIn ?? 0)} rows in · ` +
          `${formatCount(job.rowsOut ?? 0)} rows out`
        : 'The repository record and governed ETL job are being created.',
      error: '',
    };
  }

  if (stage === 'failed') {
    const detail = uploadError || 'The upload could not be completed.';
    return {
      title: 'Upload could not be completed',
      subtitle: 'The upload request did not complete. Check the repository before trying again; this flow will not create a duplicate automatically.',
      stageLabel: 'Upload stopped',
      detail,
      error: detail,
    };
  }

  if (statusFetchError) {
    const kind = statusFetchFailureKind(statusFetchStatus ?? statusFromErrorText(statusFetchError));
    if (kind === 'permission') {
      return {
        title: 'Upload saved — ETL status permission denied',
        subtitle: 'Your dataset and governed ETL job were created. Check your access before retrying status.',
        stageLabel: 'Status access denied',
        detail: appendSentence(statusFetchError, 'No duplicate upload was made.'),
        error: '',
      };
    }
    if (kind === 'not-found') {
      return {
        title: 'Upload saved — ETL job not found',
        subtitle: 'Your dataset was created. The ETL status record could not be located; no duplicate upload was made.',
        stageLabel: 'Status record not found',
        detail: appendSentence(statusFetchError, 'You can retry status or open ETL processing.'),
        error: '',
      };
    }
    if (kind === 'http') {
      return {
        title: 'Upload saved — ETL status request failed',
        subtitle: 'Your dataset and governed ETL job were created. No duplicate upload was made.',
        stageLabel: 'Status request failed',
        detail: appendSentence(statusFetchError, 'You can retry status or open ETL processing.'),
        error: '',
      };
    }
    return {
      title: 'Upload saved — ETL status temporarily unavailable',
      subtitle: 'Your dataset and governed ETL job were created. No duplicate upload was made.',
      stageLabel: 'Reconnecting to ETL status',
      detail: appendSentence(statusFetchError, 'Retrying automatically; you can also retry now.'),
      error: '',
    };
  }

  return {
    title: 'Uploading your dataset',
    subtitle: 'Please wait while we process your data...',
    stageLabel:
      transferPercent !== null && transferPercent < 100
        ? 'Uploading file'
        : job
          ? stageLabelForJob(job)
          : 'Registering dataset',
    detail: job
      ? `Backend status ${job.status} · ${formatCount(job.rowsIn ?? 0)} rows in · ` +
        `${formatCount(job.rowsOut ?? 0)} rows out`
      : 'The repository record and governed ETL job are being created.',
    error: '',
  };
};
