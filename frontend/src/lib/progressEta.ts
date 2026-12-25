export interface StageEtaSample {
  progress: number;
  atMs: number;
}

export type ProgressEtaState = 'calculating' | 'estimating' | 'reliable' | 'almost_complete';

export const formatEta = (seconds: number | null, state?: ProgressEtaState | string | null): string => {
  if (state === 'estimating') return 'Estimating remaining time...';
  if (state === 'almost_complete') return 'Almost complete';
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0 || state === 'calculating') {
    return 'Calculating estimated time...';
  }
  const rounded = Math.ceil(seconds);
  if (rounded < 60) return 'Less than a minute remaining';
  if (rounded <= 120) return 'About 2 minutes remaining';
  const minutes = Math.max(2, Math.round(rounded / 60));
  return `About ${minutes} minutes remaining`;
};

export const formatElapsed = (seconds: number | null | undefined): string => {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return '0s';
  const rounded = Math.floor(seconds);
  if (rounded < 60) return `${rounded}s`;
  const minutes = Math.floor(rounded / 60);
  const rest = rounded % 60;
  return `${minutes}m ${String(rest).padStart(2, '0')}s`;
};

export const formatRowsPerSecond = (rowsPerSecond: number | null | undefined): string => {
  if (rowsPerSecond === null || rowsPerSecond === undefined || !Number.isFinite(rowsPerSecond) || rowsPerSecond <= 0) {
    return '';
  }
  return `${Math.round(rowsPerSecond).toLocaleString()} rows/s`;
};

export const formatThroughput = (bytesPerSecond: number | null): string => {
  if (bytesPerSecond === null || !Number.isFinite(bytesPerSecond) || bytesPerSecond <= 0) return '';
  if (bytesPerSecond >= 1024 * 1024) return `${(bytesPerSecond / (1024 * 1024)).toFixed(1)} MB/s`;
  return `${Math.round(bytesPerSecond / 1024)} KB/s`;
};

/**
 * Estimates remaining time from measured ETL progress samples. Returns null until
 * enough measurable progress has been observed; never invents a fixed duration.
 */
export const estimateStageEta = (
  samples: StageEtaSample[],
  currentProgress: number,
): number | null => {
  if (samples.length < 2 || currentProgress <= 0 || currentProgress >= 100) return null;
  const first = samples[0];
  const last = samples[samples.length - 1];
  const deltaProgress = last.progress - first.progress;
  const elapsedSeconds = (last.atMs - first.atMs) / 1000;
  if (deltaProgress < 2 || elapsedSeconds < 1) return null;
  const rate = deltaProgress / elapsedSeconds;
  if (rate <= 0) return null;
  return (100 - currentProgress) / rate;
};
