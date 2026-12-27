import type { SynthMedConditionSatisfaction } from '../types';

export const formatNumber = (value: number) => new Intl.NumberFormat('en-GB').format(value);

/** Values already expressed in percentage points (0–100), such as satisfactionPercentage. */
export const formatPercentagePoints = (value: number | null | undefined, digits = 1) =>
  value == null || !Number.isFinite(value) ? '—' : `${value.toFixed(digits)}%`;

/** Proportion values (0–1), such as distribution similarity or total variation distance. */
export const formatSimilarityPercent = (value: number | null | undefined, digits = 1) =>
  value == null || !Number.isFinite(value) ? '—' : `${(value * 100).toFixed(digits)}%`;

export const formatDate = (iso: string) =>
  new Date(iso).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });

export const formatDateTime = (iso: string) =>
  new Date(iso).toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

export const formatBytes = (bytes: number) => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
};

export const relativeTime = (iso: string) => {
  const diff = Date.now() - new Date(iso).getTime();
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hr ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} day${days === 1 ? '' : 's'} ago`;
  return formatDate(iso);
};

export const scoreTone = (score: number | null) => {
  if (score == null) return 'neutral';
  if (score >= 85) return 'success';
  if (score >= 70) return 'warning';
  return 'danger';
};

export const initials = (name: string) =>
  (name || '')
    .replace(/^(Dr\.|Prof\.|Ms\.|Mr\.)\s+/i, '')
    .split(' ')
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('');

export const conditionValueText = (value: unknown): string => {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

export const conditionLabel = (condition: {
  column?: string;
  operator?: string;
  value?: unknown;
  numRows?: number;
}): string => {
  const column = condition.column ?? '—';
  const value = conditionValueText(condition.value);
  const rows = condition.numRows == null ? '' : ` · ${formatNumber(condition.numRows)} rows`;
  return `${column} ${condition.operator ?? 'eq'} ${value}${rows}`;
};

export const modelSelectionLabel = (selection?: Record<string, unknown>): string | null => {
  if (!selection) return null;
  const selected = typeof selection.selectedModel === 'string' ? selection.selectedModel : null;
  const requested = typeof selection.requestedModel === 'string' ? selection.requestedModel : null;
  const reason = typeof selection.reason === 'string' ? selection.reason : null;
  const attempts = Array.isArray(selection.attempts) ? selection.attempts.length : 0;
  if (!selected && !requested && !reason) return null;
  const perturbationEngines = ['MedicalNumericalPerturbation', 'RowAlignedPerturbation'];
  const parts = [
    selected && perturbationEngines.includes(selected)
      ? 'Medical Numerical Perturbation'
      : selected ?? 'Automatic',
  ];
  if (requested && requested !== selected) parts.push(`requested ${requested}`);
  if (reason) parts.push(reason);
  if (attempts > 1) parts.push(`${attempts} attempts`);
  return parts.join(' · ');
};

export const asConditionSatisfaction = (value: unknown): SynthMedConditionSatisfaction | null => {
  if (!value || typeof value !== 'object') return null;
  const candidate = value as Record<string, unknown>;
  if (!('combined' in candidate) && !('allConditionsSatisfied' in candidate) && !('conditions' in candidate)) {
    return null;
  }
  return candidate as unknown as SynthMedConditionSatisfaction;
};
