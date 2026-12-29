import { useEffect, useRef, useState } from 'react';
import { estimateStageEta, formatEta, type StageEtaSample } from './progressEta';
import type {
  SynthMedGenerationAnalysis,
  SynthMedGenerationJob,
  SynthMedGenerationStartPayload,
  SynthMedGenerationStatus,
} from '../types';

const TERMINAL_STATUSES: SynthMedGenerationStatus[] = ['Completed', 'Failed', 'Cancelled'];

export const buildDirectGenerationPayload = (
  analysis: SynthMedGenerationAnalysis,
  datasetLabel: string,
): SynthMedGenerationStartPayload => {
  const identifierColumns = Array.from(
    new Set([...analysis.potentialIdentifierColumns, ...analysis.excludedColumnNames]),
  );
  const selectedColumns = analysis.approvedOutputColumns.filter(
    (column) => !identifierColumns.includes(column),
  );
  const numericRangeColumns = analysis.numericRangeColumns ?? [];
  const categorical = new Set([
    ...analysis.categoricalColumns,
    ...analysis.booleanColumns,
    ...analysis.columns
      .filter((column) => column.kind === 'categorical' || column.kind === 'boolean')
      .map((column) => column.name),
  ]);
  const numerical = new Set([
    ...analysis.numericalColumns,
    ...analysis.columns.filter((column) => column.kind === 'numerical').map((column) => column.name),
    ...numericRangeColumns,
  ]);
  for (const column of numericRangeColumns) categorical.delete(column);
  return {
    sourceDatasetId: analysis.sourceDatasetId,
    datasetName: `${datasetLabel || analysis.datasetName} synthetic cohort`,
    model: 'AUTO',
    generationStrategy: 'StrictSourceAligned',
    generationMode: 'Unconditional',
    conditions: [],
    selectedColumns,
    categoricalColumns: selectedColumns.filter((column) => categorical.has(column)),
    numericalColumns: selectedColumns.filter((column) => numerical.has(column)),
    identifierColumns,
    primaryKey: null,
    seed: null,
    epochs: 20,
    batchSize: 100,
    recordCount: analysis.totalRecords,
    preserveMissingness: true,
    convertNumericRanges: true,
    approvedOutputColumns: selectedColumns,
    enforceStrictSchema: true,
    sourcePreservingMode: true,
    ageToleranceYears: 0,
  };
};

export const useGenerationProgressEta = (job: SynthMedGenerationJob | null): string | null => {
  const jobIdRef = useRef('');
  const samplesRef = useRef<StageEtaSample[]>([]);
  const [etaLabel, setEtaLabel] = useState<string | null>(null);

  useEffect(() => {
    if (!job || TERMINAL_STATUSES.includes(job.status)) {
      jobIdRef.current = '';
      samplesRef.current = [];
      setEtaLabel(null);
      return;
    }
    if (jobIdRef.current !== job.id) {
      jobIdRef.current = job.id;
      samplesRef.current = [];
      setEtaLabel(null);
    }
    const progress = Math.max(0, Math.min(100, job.progressPercent || 0));
    const samples = samplesRef.current;
    const last = samples[samples.length - 1];
    if (!last || progress > last.progress) {
      samples.push({ progress, atMs: Date.now() });
      if (samples.length > 12) samples.shift();
    }
    const seconds = estimateStageEta(samples, progress);
    if (seconds === null) {
      setEtaLabel(samples.length >= 2 && progress > 0 ? formatEta(null, 'estimating') : null);
      return;
    }
    setEtaLabel(formatEta(seconds, progress >= 95 ? 'almost_complete' : 'reliable'));
  }, [job?.id, job?.status, job?.progressPercent]);

  return etaLabel;
};
