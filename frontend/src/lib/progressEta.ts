export interface StageEtaSample {
  progress: number;
  atMs: number;
}

export const formatEta = (seconds: number | null): string => {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return 'Calculating estimated time...';
  const rounded = Math.ceil(seconds);
  if (rounded < 60) return `~${rounded}s remaining`;
  const minutes = Math.floor(rounded / 60);
  const rest = rounded % 60;
  return `~${minutes}m ${rest}s remaining`;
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
