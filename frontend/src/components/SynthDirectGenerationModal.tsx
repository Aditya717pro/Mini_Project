import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, OperationProgressModal } from './ui';
import { api } from '../lib/api';
import { useDemo } from '../store/DemoStore';
import { formatNumber } from '../lib/format';
import { buildDirectGenerationPayload, useGenerationProgressEta } from '../lib/generationProgress';
import type { SynthMedGenerationJob, SynthMedGenerationStatus } from '../types';

const TERMINAL_STATUSES: SynthMedGenerationStatus[] = ['Completed', 'Failed', 'Cancelled'];
const DIRECT_JOB_STORAGE_KEY = 'meddatahub.synthmed.directJob';

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : 'Unexpected API error');

interface StoredDirectJob {
  jobId: string;
  datasetId: string;
  versionId: string | null;
}

export interface SynthDirectGenerationModalProps {
  datasetId: string;
  versionId?: string;
  datasetLabel: string;
  onClose: () => void;
}

export const SynthDirectGenerationModal = ({
  datasetId,
  versionId,
  datasetLabel,
  onClose,
}: SynthDirectGenerationModalProps) => {
  const navigate = useNavigate();
  const {
    createSynthMedSourceFromRepository,
    analyseSynthMedGeneration,
    startSynthMedGeneration,
    getSynthMedGenerationJob,
    refreshSynthMed,
  } = useDemo();
  const [job, setJob] = useState<SynthMedGenerationJob | null>(null);
  const [starting, setStarting] = useState(true);
  const [error, setError] = useState('');
  const [modalDismissed, setModalDismissed] = useState(false);
  const [cancelPending, setCancelPending] = useState(false);
  const [cancelError, setCancelError] = useState('');
  const [peakProgress, setPeakProgress] = useState(0);
  const peakProgressRef = useRef(0);
  const startedKeyRef = useRef('');
  const finishedRef = useRef(false);
  const etaLabel = useGenerationProgressEta(job);

  const clearStoredJob = useCallback(() => {
    sessionStorage.removeItem(DIRECT_JOB_STORAGE_KEY);
  }, []);

  const recordProgress = useCallback((value: number) => {
    const progress = Math.max(peakProgressRef.current, value || 0);
    if (progress !== peakProgressRef.current) {
      peakProgressRef.current = progress;
      setPeakProgress(progress);
    }
  }, []);

  const openGeneratedPreview = useCallback(
    async (generatedId: string) => {
      if (finishedRef.current) return;
      finishedRef.current = true;
      clearStoredJob();
      await refreshSynthMed().catch(() => undefined);
      navigate(`/synthmed/generated/${encodeURIComponent(generatedId)}`, { replace: true });
    },
    [clearStoredJob, refreshSynthMed, navigate],
  );

  const startGeneration = useCallback(async () => {
    const key = `${datasetId}:${versionId ?? ''}`;
    if (startedKeyRef.current === key) return;
    startedKeyRef.current = key;
    setStarting(true);
    setError('');
    setModalDismissed(false);
    peakProgressRef.current = 0;
    setPeakProgress(0);
    try {
      const source = await createSynthMedSourceFromRepository(datasetId, versionId || undefined);
      const analysis = await analyseSynthMedGeneration(source.id);
      const created = await startSynthMedGeneration(
        buildDirectGenerationPayload(analysis, datasetLabel),
      );
      const stored: StoredDirectJob = {
        jobId: created.id,
        datasetId,
        versionId: versionId || null,
      };
      sessionStorage.setItem(DIRECT_JOB_STORAGE_KEY, JSON.stringify(stored));
      setJob(created);
      if (created.status === 'Completed' && created.generatedDatasetId) {
        void openGeneratedPreview(created.generatedDatasetId);
      } else if (TERMINAL_STATUSES.includes(created.status)) {
        startedKeyRef.current = '';
      }
    } catch (reason) {
      startedKeyRef.current = '';
      setError(errorMessage(reason));
    } finally {
      setStarting(false);
    }
  }, [
    datasetId,
    versionId,
    datasetLabel,
    createSynthMedSourceFromRepository,
    analyseSynthMedGeneration,
    startSynthMedGeneration,
    openGeneratedPreview,
  ]);

  useEffect(() => {
    let active = true;
    const key = `${datasetId}:${versionId ?? ''}`;
    const raw = sessionStorage.getItem(DIRECT_JOB_STORAGE_KEY);
    let stored: StoredDirectJob | null = null;
    if (raw) {
      try {
        stored = JSON.parse(raw) as StoredDirectJob;
      } catch {
        stored = null;
      }
    }
    if (
      stored &&
      stored.jobId &&
      stored.datasetId === datasetId &&
      (stored.versionId || null) === (versionId || null)
    ) {
      void getSynthMedGenerationJob(stored.jobId)
        .then((recovered) => {
          if (!active) return;
          recordProgress(recovered.progressPercent);
          setStarting(false);
          if (recovered.status === 'Completed' && recovered.generatedDatasetId) {
            void openGeneratedPreview(recovered.generatedDatasetId);
            return;
          }
          startedKeyRef.current = TERMINAL_STATUSES.includes(recovered.status) ? '' : key;
          setJob(recovered);
        })
        .catch(() => {
          if (!active) return;
          clearStoredJob();
          void startGeneration();
        });
      return () => {
        active = false;
      };
    }
    void startGeneration();
    return () => {
      active = false;
    };
  }, [
    datasetId,
    versionId,
    getSynthMedGenerationJob,
    recordProgress,
    openGeneratedPreview,
    clearStoredJob,
    startGeneration,
  ]);

  useEffect(() => {
    if (!job || TERMINAL_STATUSES.includes(job.status)) return;
    let active = true;
    const timer = window.setInterval(() => {
      void getSynthMedGenerationJob(job.id)
        .then((updated) => {
          if (!active) return;
          recordProgress(updated.progressPercent);
          setJob(updated);
          if (updated.status === 'Completed' && updated.generatedDatasetId) {
            void openGeneratedPreview(updated.generatedDatasetId);
          }
        })
        .catch(() => undefined);
    }, 2000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [job?.id, job?.status, getSynthMedGenerationJob, recordProgress, openGeneratedPreview]);

  const cancelGeneration = async () => {
    if (!job || TERMINAL_STATUSES.includes(job.status) || cancelPending) return;
    setCancelPending(true);
    setCancelError('');
    try {
      const updated = await api.cancelSynthMedGenerationJob(job.id);
      recordProgress(updated.progressPercent);
      setJob(updated);
    } catch (reason) {
      setCancelError(errorMessage(reason));
    } finally {
      setCancelPending(false);
    }
  };

  const retryGeneration = () => {
    clearStoredJob();
    setJob(null);
    setError('');
    setCancelError('');
    startedKeyRef.current = '';
    void startGeneration();
  };

  const dismiss = () => {
    if (job && !TERMINAL_STATUSES.includes(job.status)) {
      setModalDismissed(true);
      return;
    }
    clearStoredJob();
    onClose();
  };

  const startError = !job && Boolean(error);
  const variant = startError || job?.status === 'Failed' || job?.status === 'Cancelled'
    ? 'error'
    : job?.status === 'Completed'
      ? 'success'
      : 'running';
  const detail = job
    ? `${job.modelName} · ${formatNumber(job.generatedRecordCount || job.requestedRecordCount)} records${etaLabel ? ` · ${etaLabel}` : ''} · job ${job.id}`
    : errorMessage(error) || 'The generation job is being created.';

  return (
    <OperationProgressModal
      open={!modalDismissed}
      testId="synthmed-progress-modal"
      variant={variant}
      title={
        startError
          ? 'Generation could not be started'
          : job?.status === 'Completed'
            ? 'Synthetic data generated successfully!'
            : job?.status === 'Failed'
              ? 'Generation could not be completed'
              : job?.status === 'Cancelled'
                ? 'Generation cancelled'
                : 'Generating synthetic data'
      }
      subtitle={
        startError
          ? 'The repository dataset was left unchanged.'
          : job?.status === 'Completed'
            ? 'Your synthetic dataset is ready.'
            : job?.status === 'Failed'
              ? 'The source dataset and previous outputs were retained.'
              : job?.status === 'Cancelled'
                ? 'The generation job was stopped. The source dataset and existing outputs were retained.'
                : 'Please wait while we generate your synthetic dataset...'
      }
      percent={
        job?.status === 'Completed'
          ? 100
          : Math.max(peakProgress, job?.progressPercent ?? 0)
      }
      stage={job?.progressOperation || job?.status || (starting ? 'Preparing source dataset' : 'Starting generation')}
      detail={detail}
      error={
        startError
          ? error
          : job?.status === 'Failed'
            ? job.error || 'The generation job failed.'
            : job?.status === 'Cancelled'
              ? job.error || 'The generation job was cancelled.'
              : undefined
      }
      onClose={dismiss}
      dismissible={!starting && (!job || TERMINAL_STATUSES.includes(job.status))}
      footer={
        startError ? (
          <>
            <Button onClick={retryGeneration}>Retry generation</Button>
            <Button variant="ghost" onClick={dismiss}>Close</Button>
          </>
        ) : job?.status === 'Completed' ? (
          <>
            <Button onClick={() => void openGeneratedPreview(job.generatedDatasetId)}>
              View generated dataset
            </Button>
            <Button variant="ghost" onClick={dismiss}>Close</Button>
          </>
        ) : job?.status === 'Failed' ? (
          <>
            <Button onClick={retryGeneration}>Retry generation</Button>
            <Button variant="ghost" onClick={dismiss}>Close</Button>
          </>
        ) : job?.status === 'Cancelled' ? (
          <>
            <Button onClick={retryGeneration}>Start a new generation</Button>
            <Button variant="ghost" onClick={dismiss}>Close</Button>
          </>
        ) : (
          <>
            {cancelError ? <span className="danger small">{cancelError}</span> : null}
            <Button
              variant="danger"
              disabled={cancelPending}
              onClick={() => void cancelGeneration()}
            >
              {cancelPending ? 'Cancelling...' : 'Cancel generation'}
            </Button>
            <span className="muted small">Keep this window open until validation finishes.</span>
          </>
        )
      }
    />
  );
};
