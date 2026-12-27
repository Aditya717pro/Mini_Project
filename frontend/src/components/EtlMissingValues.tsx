import { useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  AlertCircle,
  BarChart3,
  CheckCircle2,
  ClipboardCheck,
  Eye,
  PlayCircle,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react';
import { Alert, Badge, Button, Card, CardHeader, StepNav, type Tone } from './ui';
import { formatDateTime, formatNumber } from '../lib/format';
import { useDemo } from '../store/DemoStore';
import type {
  EtlQualityReport,
  JobStatus,
  MissingValueAnalysis,
  MissingValueColumnAnalysis,
  MissingValueConfig,
  MissingValuePreview,
  MissingValueReport,
  MissingValueWorkflow,
} from '../types';

interface EtlMissingValuesProps {
  jobId: string;
  jobStatus: JobStatus;
  report?: EtlQualityReport;
  busy: string | null;
  onRun: () => Promise<void> | void;
}

type Step = 'normalize' | 'analyse' | 'handle';

const STEPS: Array<{ id: Step; label: string; icon: typeof BarChart3 }> = [
  { id: 'normalize', label: '1. Normalize missing markers', icon: ShieldCheck },
  { id: 'analyse', label: '2. Analyse missing values', icon: BarChart3 },
  { id: 'handle', label: '3. Handle missing values', icon: SlidersHorizontal },
];

const METHOD_OPTIONS: Record<string, Array<{ value: string; label: string }>> = {
  Numeric: [
    { value: 'mean', label: 'Mean (observed numeric values)' },
    { value: 'median', label: 'Median (observed numeric values)' },
    { value: 'mode', label: 'Mode (explicit selection only)' },
    { value: 'constant', label: 'Researcher constant' },
  ],
  Text: [
    { value: 'mode', label: 'Mode (observed category)' },
    { value: 'constant', label: 'Researcher constant' },
  ],
  Categorical: [
    { value: 'mode', label: 'Mode (observed category)' },
    { value: 'constant', label: 'Researcher constant' },
  ],
  Boolean: [
    { value: 'mode', label: 'Mode (observed category)' },
    { value: 'constant', label: 'Researcher constant' },
  ],
  Date: [{ value: 'constant', label: 'Researcher constant date (explicit only)' }],
  Empty: [],
};

const DEFAULT_CONFIG: MissingValueConfig = {
  strategy: 'preserve',
  treatEmptyAsMissing: true,
  treatWhitespaceAsMissing: true,
  extraTokens: [],
  removeColumns: [],
  columnImputations: {},
  approvalNote: '',
  indicatorColumns: false,
  approved: false,
};

const numeric = (value: unknown): string =>
  typeof value === 'number' ? formatNumber(value) : value == null || value === '' ? '—' : String(value);

const pct = (value: unknown): string =>
  typeof value === 'number' ? `${value}%` : 'Not evaluated';

const text = (value: unknown): string =>
  value == null || value === '' ? '—' : String(value);

const toneForCategory = (category: string | undefined): Tone => {
  if (category === 'imputed') return 'success';
  if (category === 'deleted') return 'warning';
  if (category === 'retained') return 'neutral';
  return 'info';
};

const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : String(error);

/** Researcher-controlled missing-value workflow: normalise, analyse, then handle with approval. */
export const EtlMissingValues = ({
  jobId,
  jobStatus,
  report,
  busy,
  onRun,
}: EtlMissingValuesProps) => {
  const {
    getMissingValueWorkflow,
    analyseMissingValues,
    previewMissingValues,
    approveMissingValues,
  } = useDemo();

  const [step, setStep] = useState<Step>('analyse');
  const [workflow, setWorkflow] = useState<MissingValueWorkflow | null>(null);
  const [config, setConfig] = useState<MissingValueConfig>(DEFAULT_CONFIG);
  const [analysis, setAnalysis] = useState<MissingValueAnalysis | null>(null);
  const [preview, setPreview] = useState<MissingValuePreview | null>(null);
  const [extraTokensInput, setExtraTokensInput] = useState('');
  const [confirmApproval, setConfirmApproval] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const stepNavItems = STEPS.map(({ id, label }) => ({ id, label: label.replace(/^\d+\.\s*/, '') }));

  const canConfigure = workflow?.canConfigure ?? false;
  const strategyOptions = workflow?.strategyOptions ?? [];
  const defaultTokens = workflow?.defaultTokens ?? [];
  const columns = useMemo<MissingValueColumnAnalysis[]>(
    () => analysis?.columns ?? report?.missingValueAnalysis?.columns ?? [],
    [analysis, report],
  );
  const completedReport: MissingValueReport | null =
    report?.missingValues ?? workflow?.lastRun ?? null;

  useEffect(() => {
    let active = true;
    setError(null);
    setNotice(null);
    setPreview(null);
    setConfirmApproval(false);
    void getMissingValueWorkflow(jobId)
      .then((response) => {
        if (!active) return;
        setWorkflow(response);
        setConfig(response.config ?? DEFAULT_CONFIG);
        setExtraTokensInput((response.config?.extraTokens ?? []).join(', '));
        setAnalysis(response.analysis ?? report?.missingValueAnalysis ?? null);
      })
      .catch((loadError: unknown) => {
        if (active) setError(errorMessage(loadError));
      });
    return () => {
      active = false;
    };
  }, [jobId, getMissingValueWorkflow, report?.missingValueAnalysis]);

  const updateConfig = (changes: Partial<MissingValueConfig>) => {
    setConfig((previous) => ({
      ...previous,
      ...changes,
      approved: false,
      approvedBy: null,
      approvedAt: null,
      approvalObtained: false,
    }));
    setConfirmApproval(false);
    setPreview(null);
    setNotice(null);
  };

  const runAction = async (key: string, action: () => Promise<void> | void) => {
    setActionBusy(key);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (actionError: unknown) {
      setError(errorMessage(actionError));
    } finally {
      setActionBusy(null);
    }
  };

  const parsedExtraTokens = extraTokensInput
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);

  const markerConfig: MissingValueConfig = {
    ...config,
    extraTokens: parsedExtraTokens,
  };

  const doAnalyse = (target: Step) =>
    void runAction('analyse', async () => {
      const response = await analyseMissingValues(jobId, markerConfig);
      setWorkflow(response);
      setConfig(markerConfig);
      setAnalysis(response.analysis ?? null);
      setStep(target);
      setNotice(
        target === 'normalize'
          ? 'Recognised markers counted on the processed copy only. The original upload is unchanged and no value was imputed.'
          : 'Column-wise analysis recalculated from the original dataset. Percentages use observed records.',
      );
    });

  const doPreview = () =>
    void runAction('preview', async () => {
      const response = await previewMissingValues(jobId, markerConfig);
      setPreview(response);
      setNotice(null);
    });

  const doApprove = () =>
    void runAction('approve', async () => {
      const response = await approveMissingValues(jobId, {
        ...markerConfig,
        approved: true,
      });
      setPreview(response);
      const approvedConfig = response.config ?? { ...markerConfig, approved: true };
      setConfig(approvedConfig);
      setConfirmApproval(false);
      setNotice(
        `Researcher approval recorded${approvedConfig.approvedBy ? ` for ${approvedConfig.approvedBy}` : ''}. ` +
          'The approval identity is stamped by the server from the signed-in account.',
      );
    });

  const setPerColumnMethod = (column: string, method: string) => {
    const next = { ...(config.columnImputations ?? {}) };
    if (!method) {
      delete next[column];
    } else {
      next[column] = { ...(next[column] ?? {}), method };
    }
    updateConfig({ columnImputations: next });
  };

  const setPerColumnConstant = (column: string, value: string) => {
    const next = { ...(config.columnImputations ?? {}) };
    next[column] = { ...(next[column] ?? {}), method: 'constant', value };
    updateConfig({ columnImputations: next });
  };

  const setDefaultConstant = (kind: 'numeric' | 'categorical', method: string, value: string) => {
    const key = kind === 'numeric' ? 'numericImputation' : 'categoricalImputation';
    if (method !== 'constant') {
      updateConfig({ [key]: method });
      return;
    }
    updateConfig({ [key]: 'constant', [`${kind}Constant`]: value });
  };

  const selectedStrategy = config.strategy ?? 'preserve';
  const approvalRequired = Boolean(
    config.approvalRequired ||
      selectedStrategy !== 'preserve' ||
      config.indicatorColumns ||
      Object.keys(config.columnImputations ?? {}).length,
  );
  const approvalObtained = Boolean(config.approved && config.approvedBy);
  const busyKey = actionBusy ?? busy;

  const previewSummary = preview?.summary;
  const combinedPreviewColumns = useMemo(() => {
    if (!preview) return [];
    const byName = (items: MissingValueColumnAnalysis[] | undefined) =>
      new Map((items ?? []).map((item) => [item.column, item]));
    const before = byName((preview.before as MissingValueAnalysis | undefined)?.columns);
    const afterNorm = byName((preview.afterNormalisation as MissingValueAnalysis | undefined)?.columns);
    const after = byName((preview.after as MissingValueAnalysis | undefined)?.columns);
    const imputed = new Map<string, number>();
    for (const item of (preview.imputations ?? preview.operations ?? [])) {
      const column = String(item.column ?? '');
      imputed.set(column, (imputed.get(column) ?? 0) + Number(item.imputedCount ?? item.filled ?? 0));
    }
    const deleted = (preview.deletedMissingByColumn ?? {}) as Record<string, unknown>;
    const names = new Set<string>([
      ...before.keys(),
      ...afterNorm.keys(),
      ...after.keys(),
      ...imputed.keys(),
      ...Object.keys(deleted),
    ]);
    return Array.from(names).map((column) => {
      const originalMissing = Number(before.get(column)?.missing ?? 0);
      const normalisedMissing = Number(afterNorm.get(column)?.missing ?? originalMissing);
      const imputedCount = imputed.get(column) ?? 0;
      const deletedMissing = Number(deleted[column] ?? 0);
      const processedMissing = Number(after.get(column)?.missing ?? normalisedMissing);
      const expectedAfterHandling = normalisedMissing - imputedCount - deletedMissing;
      const newlyIntroduced = Math.max(0, processedMissing - expectedAfterHandling);
      const resolved = imputedCount + deletedMissing;
      return {
        column,
        originalMissing,
        afterNormalisationMissing: normalisedMissing,
        newlyIntroduced,
        resolved,
        imputedCount,
        deletedMissing,
        remainingMissing: processedMissing,
      };
    });
  }, [preview]);

  const imputationLog = completedReport?.imputationLog ?? [];
  const missingHistory = (report?.transformationHistory ?? []).filter((item) =>
    String(item.transformation ?? '').startsWith('missing_'),
  );

  return (
    <Card className="etl-compare mv-card">
      <CardHeader
        title="Missing-value governance"
        subtitle="Normalise recognised markers, analyse missingness dynamically, and apply handling only with explicit researcher approval."
        action={
          <Badge tone={canConfigure ? 'info' : 'neutral'}>
            {canConfigure ? `Configurable · ${jobStatus}` : `Read-only · ${jobStatus}`}
          </Badge>
        }
      />

      <div className="mv-steps" role="tablist" aria-label="Missing-value workflow steps">
        {STEPS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={step === id}
            className={`mv-step ${step === id ? 'mv-step-active' : ''}`}
            onClick={() => setStep(id)}
          >
            <Icon size={15} />
            {label}
          </button>
        ))}
      </div>

      <StepNav
        steps={stepNavItems}
        active={step}
        onChange={(id) => setStep(id as Step)}
        ariaLabel="Missing-value step navigation"
        backTestId="mv-step-back"
        nextTestId="mv-step-next"
      />

      <Alert tone="info" title="Medical safety and preservation">
        Recognised markers are standardised in the processed copy only; this is not imputation and the
        original uploaded file remains byte-for-byte unchanged. Missing clinical values are never set to
        zero, imputed automatically, or removed silently. Identifier columns cannot be imputed or deleted.
      </Alert>

      {error ? (
        <div className="mv-issues" role="alert">
          <AlertCircle size={15} />
          <span>{error}</span>
        </div>
      ) : null}
      {notice ? (
        <div className="mv-notice" role="status">
          <CheckCircle2 size={15} />
          <span>{notice}</span>
        </div>
      ) : null}

      {step === 'normalize' ? (
        <section className="etl-compare-section" aria-label="Normalize missing markers">
          <h3>Normalize missing markers</h3>
          <p className="field-hint">
            Default recognised tokens:{' '}
            {defaultTokens.length
              ? defaultTokens.map((token) => (token ? <code className="code" key={token}>{token}</code> : <code className="code" key="empty">(empty)</code>)).reduce<ReactNode[]>((items, item, index) => (index ? [...items, ', ', item] : [item]), [])
              : 'Loading…'}
            . Recognition is case-insensitive and whitespace-trimmed. Empty cells and recognised marker
            strings are counted separately.
          </p>

          <div className="mv-controls">
            <label className="mv-field">
              <span>Additional markers (comma separated)</span>
              <input
                className="input"
                value={extraTokensInput}
                disabled={!canConfigure || busyKey === 'analyse'}
                placeholder="e.g. unknown, missing"
                onChange={(event) => setExtraTokensInput(event.target.value)}
              />
            </label>
            <label className="mv-check">
              <input
                type="checkbox"
                checked={config.treatEmptyAsMissing !== false}
                disabled={!canConfigure}
                onChange={(event) => updateConfig({ treatEmptyAsMissing: event.target.checked })}
              />
              Treat empty cells as missing
            </label>
            <label className="mv-check">
              <input
                type="checkbox"
                checked={config.treatWhitespaceAsMissing !== false}
                disabled={!canConfigure}
                onChange={(event) => updateConfig({ treatWhitespaceAsMissing: event.target.checked })}
              />
              Treat whitespace-only cells as missing
            </label>
          </div>
          <div className="form-actions">
            <Button
              icon={<ShieldCheck size={16} />}
              onClick={() => doAnalyse('normalize')}
              disabled={busyKey === 'analyse'}
            >
              Normalize missing markers
            </Button>
          </div>

          {(analysis ?? completedReport) ? (
            <>
              <div className="etl-compare-grid etl-compare-grid-tight">
                <div className="etl-compare-detail"><span>Total records</span><strong>{numeric(analysis?.totalRecords ?? completedReport?.originalTotal)}</strong></div>
                <div className="etl-compare-detail"><span>Total columns</span><strong>{numeric(analysis?.totalColumns)}</strong></div>
                <div className="etl-compare-detail"><span>Normalised markers</span><strong>{numeric(analysis?.normalisedMarkers ?? completedReport?.markersStandardised)}</strong></div>
                <div className="etl-compare-detail"><span>Original empty cells</span><strong>{numeric(analysis?.originalEmptyCells ?? completedReport?.originalEmptyCells)}</strong></div>
                <div className="etl-compare-detail"><span>Whitespace cells</span><strong>{numeric(analysis?.originalWhitespaceCells ?? completedReport?.originalWhitespaceCells)}</strong></div>
                <div className="etl-compare-detail"><span>Native missing values</span><strong>{numeric(analysis?.nativeMissingValues ?? completedReport?.nativeMissingValues)}</strong></div>
              </div>
              <p className="field-hint">
                Normalisation changes no stored file. Markers only become proper missing values on the
                processed copy during the governed ETL run. No value is imputed or deleted in this step.
              </p>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Column</th>
                      <th>Recognised markers</th>
                      <th className="num">Normalised markers</th>
                      <th className="num">Original empty cells</th>
                      <th className="num">Whitespace cells</th>
                      <th className="num">Native missing</th>
                      <th className="num">Total missing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {columns.map((item) => (
                      <tr key={item.column}>
                        <td><code className="code">{item.column}</code></td>
                        <td>{item.recognizedMarkers?.length ? item.recognizedMarkers.join(', ') : '—'}</td>
                        <td className="num">{numeric(item.normalisedMarkers)}</td>
                        <td className="num">{numeric(item.originalEmptyCells)}</td>
                        <td className="num">{numeric(item.originalWhitespaceCells)}</td>
                        <td className="num">{numeric(item.nativeMissingValues)}</td>
                        <td className="num">{numeric(item.missing)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <p className="field-hint">Run marker normalisation to compute per-column counts.</p>
          )}
        </section>
      ) : null}

      {step === 'analyse' ? (
        <section className="etl-compare-section" aria-label="Analyse missing values">
          <h3>Analyse missing values</h3>
          <p className="field-hint">
            Counts and percentages are recalculated from the original dataset. Missing percentage =
            (missing cells / total records) × 100 for each column.
          </p>
          <div className="form-actions">
            <Button
              icon={<BarChart3 size={16} />}
              onClick={() => doAnalyse('analyse')}
              disabled={busyKey === 'analyse'}
            >
              Analyse missing values
            </Button>
          </div>
          {(analysis ?? report?.missingValueAnalysis) ? (
            <>
              <div className="etl-compare-grid etl-compare-grid-tight">
                <div className="etl-compare-detail"><span>Total records</span><strong>{numeric(analysis?.totalRecords)}</strong></div>
                <div className="etl-compare-detail"><span>Total columns</span><strong>{numeric(analysis?.totalColumns)}</strong></div>
                <div className="etl-compare-detail"><span>Total missing values</span><strong>{numeric(analysis?.totalMissingValues)}</strong></div>
                <div className="etl-compare-detail"><span>Overall missing %</span><strong>{pct(analysis?.overallMissingPercentage ?? analysis?.missingPercentage)}</strong></div>
                <div className="etl-compare-detail"><span>Rows with missing</span><strong>{numeric(analysis?.rowsWithMissing)}</strong></div>
                <div className="etl-compare-detail"><span>Columns with missing</span><strong>{numeric(analysis?.columnsWithMissing)}</strong></div>
              </div>
              {analysis?.emptyDataset ? (
                <p className="field-hint">Empty dataset: percentages are reported as 0% with a zero denominator guard.</p>
              ) : null}
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Column</th>
                      <th>Type</th>
                      <th className="num">Records</th>
                      <th className="num">Missing</th>
                      <th className="num">Missing %</th>
                      <th className="num">Normalised markers</th>
                      <th className="num">Original empty</th>
                      <th>Recognised markers</th>
                    </tr>
                  </thead>
                  <tbody>
                    {columns.map((item) => (
                      <tr key={item.column}>
                        <td><code className="code">{item.column}</code></td>
                        <td>{text(item.dataType)}</td>
                        <td className="num">{numeric(item.totalRecords)}</td>
                        <td className="num">{numeric(item.missing)}</td>
                        <td className="num">{pct(item.missingPercentage)}</td>
                        <td className="num">{numeric(item.normalisedMarkers)}</td>
                        <td className="num">{numeric(item.originalEmptyCells)}</td>
                        <td>{item.recognizedMarkers?.length ? item.recognizedMarkers.join(', ') : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <p className="field-hint">Run analysis to see overall and column-wise missing values.</p>
          )}
        </section>
      ) : null}

      {step === 'handle' ? (
        <>
          <section className="etl-compare-section" aria-label="Handling configuration">
            <h3>Handle missing values</h3>
            <p className="field-hint">
              The default strategy keeps every missing value. Imputation, deletion and indicator columns
              require an explicit, authenticated researcher approval before they can be applied.
            </p>

            <div className="mv-controls">
              <label className="mv-field">
                <span>Strategy</span>
                <select
                  className="input"
                  value={selectedStrategy}
                  disabled={!canConfigure || busyKey === 'approve'}
                  onChange={(event) => updateConfig({ strategy: event.target.value })}
                >
                  {(strategyOptions.length
                    ? strategyOptions
                    : [{ value: 'preserve', label: 'Keep Missing Values', approvalRequired: false, description: '' }]
                  ).map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </select>
              </label>
              <label className="mv-check">
                <input
                  type="checkbox"
                  checked={Boolean(config.indicatorColumns)}
                  disabled={!canConfigure}
                  onChange={(event) => updateConfig({ indicatorColumns: event.target.checked })}
                />
                Add approved missingness indicator columns (originally_missing / present)
              </label>
            </div>
            <p className="field-hint">
              {strategyOptions.find((option) => option.value === selectedStrategy)?.description ??
                'Normalise recognised markers only; keep every missing value, row and column.'}
            </p>

            {selectedStrategy === 'impute' ? (
              <div className="mv-settings">
                <h4>Type-validated imputation settings</h4>
                <div className="mv-controls">
                  <label className="mv-field">
                    <span>Numeric columns</span>
                    <select
                      className="input"
                      value={config.numericImputation ?? ''}
                      disabled={!canConfigure}
                      onChange={(event) => setDefaultConstant('numeric', event.target.value, String(config.numericConstant ?? ''))}
                    >
                      <option value="">No automatic numeric imputation</option>
                      <option value="mean">Mean of observed numeric values</option>
                      <option value="median">Median of observed numeric values</option>
                      <option value="constant">Researcher constant (validated numeric)</option>
                    </select>
                  </label>
                  {config.numericImputation === 'constant' ? (
                    <label className="mv-field">
                      <span>Numeric constant</span>
                      <input
                        className="input"
                        value={String(config.numericConstant ?? '')}
                        disabled={!canConfigure}
                        placeholder="Enter a numeric value"
                        onChange={(event) => updateConfig({ numericConstant: event.target.value })}
                      />
                    </label>
                  ) : null}
                  <label className="mv-field">
                    <span>Categorical / text columns</span>
                    <select
                      className="input"
                      value={config.categoricalImputation ?? ''}
                      disabled={!canConfigure}
                      onChange={(event) => setDefaultConstant('categorical', event.target.value, String(config.categoricalConstant ?? ''))}
                    >
                      <option value="">No automatic categorical imputation</option>
                      <option value="mode">Mode of observed categories</option>
                      <option value="constant">Researcher constant</option>
                    </select>
                  </label>
                  {config.categoricalImputation === 'constant' ? (
                    <label className="mv-field">
                      <span>Categorical constant</span>
                      <input
                        className="input"
                        value={String(config.categoricalConstant ?? '')}
                        disabled={!canConfigure}
                        placeholder="Enter a category"
                        onChange={(event) => updateConfig({ categoricalConstant: event.target.value })}
                      />
                    </label>
                  ) : null}
                </div>
                <p className="field-hint">
                  No mean on categorical columns, no mode on numeric columns unless explicitly selected below,
                  and no date is inferred. Mean/median use only observed non-missing numeric values; no clinical
                  range is assumed.
                </p>

                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Column</th>
                        <th>Type</th>
                        <th className="num">Missing</th>
                        <th>Explicit column rule</th>
                        <th>Constant value</th>
                      </tr>
                    </thead>
                    <tbody>
                      {columns.map((item) => {
                        const rule = config.columnImputations?.[item.column];
                        const methods = METHOD_OPTIONS[item.dataType ?? ''] ?? METHOD_OPTIONS.Text;
                        const protectedId = /^(id|ids|row_id|rowid|recordid|patientid|subjectid)$|[\s_-]id$/i.test(item.column);
                        return (
                          <tr key={`rule-${item.column}`}>
                            <td><code className="code">{item.column}</code></td>
                            <td>{text(item.dataType)}</td>
                            <td className="num">{numeric(item.missing)}</td>
                            <td>
                              <select
                                className="input input-sm"
                                value={rule?.method ?? ''}
                                disabled={!canConfigure || protectedId || !methods.length}
                                onChange={(event) => setPerColumnMethod(item.column, event.target.value)}
                              >
                                <option value="">Use type rule / none</option>
                                {methods.map((method) => (
                                  <option key={method.value} value={method.value}>{method.label}</option>
                                ))}
                              </select>
                              {protectedId ? <small className="field-hint">Protected identifier</small> : null}
                            </td>
                            <td>
                              <input
                                className="input input-sm"
                                value={rule?.method === 'constant' ? String(rule.value ?? '') : ''}
                                disabled={!canConfigure || protectedId || rule?.method !== 'constant'}
                                placeholder={item.dataType === 'Date' ? 'YYYY-MM-DD' : 'Type-validated value'}
                                onChange={(event) => setPerColumnConstant(item.column, event.target.value)}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            {selectedStrategy === 'remove_rows' ? (
              <div className="mv-settings">
                <h4>Explicit row deletion</h4>
                <p className="field-hint">
                  Disabled by default. Preview the exact number of affected rows and missing cells before
                  granting approval. No identifier or column is silently removed.
                </p>
              </div>
            ) : null}

            {selectedStrategy === 'remove_columns' ? (
              <div className="mv-settings">
                <h4>Explicit column deletion</h4>
                <p className="field-hint">
                  Disabled by default. Select only non-identifier columns and review affected missing counts
                  before approval.
                </p>
                <div className="mv-column-picker">
                  {columns.map((item) => {
                    const protectedId = /^(id|ids|row_id|rowid|recordid|patientid|subjectid)$|[\s_-]id$/i.test(item.column);
                    const selected = (config.removeColumns ?? []).includes(item.column);
                    return (
                      <label className="mv-check" key={`remove-${item.column}`}>
                        <input
                          type="checkbox"
                          checked={selected}
                          disabled={!canConfigure || protectedId}
                          onChange={(event) => {
                            const next = new Set(config.removeColumns ?? []);
                            if (event.target.checked) next.add(item.column);
                            else next.delete(item.column);
                            updateConfig({ removeColumns: Array.from(next) });
                          }}
                        />
                        <code className="code">{item.column}</code>
                        <span className="field-hint">({numeric(item.missing)} missing{protectedId ? ' · protected identifier' : ''})</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            ) : null}

            <div className="form-actions">
              <Button
                variant="secondary"
                icon={<Eye size={16} />}
                onClick={doPreview}
                disabled={busyKey === 'preview'}
              >
                Preview impact
              </Button>
            </div>
          </section>

          {preview ? (
            <section className="etl-compare-section" aria-label="Handling preview">
              <h3>Preview before applying</h3>
              <div className="etl-compare-grid etl-compare-grid-tight">
                <div className="etl-compare-detail"><span>Original missing</span><strong>{numeric(previewSummary?.originalMissing)}</strong></div>
                <div className="etl-compare-detail"><span>After normalisation</span><strong>{numeric(previewSummary?.afterNormalisationMissing)}</strong></div>
                <div className="etl-compare-detail"><span>Imputed cells</span><strong>{numeric(previewSummary?.imputedCells)}</strong></div>
                <div className="etl-compare-detail"><span>Deleted missing cells</span><strong>{numeric(previewSummary?.deletedMissing)}</strong></div>
                <div className="etl-compare-detail"><span>Rows deleted</span><strong>{numeric(previewSummary?.deletedRows)}</strong></div>
                <div className="etl-compare-detail"><span>Remaining missing</span><strong>{numeric(previewSummary?.remainingMissing)}</strong></div>
              </div>
              <p className="field-hint">
                Normalisation of {numeric(previewSummary?.normalisedMarkers)} recognised markers is not
                imputation. A missing-value reduction is reported only when approved imputation or deletion
                actually handles those cells.
              </p>
              {preview.blockingIssues?.length ? (
                <div className="mv-issues" role="alert">
                  <AlertCircle size={15} />
                  <div>
                    <strong>Blocking issues</strong>
                    <ul>{preview.blockingIssues.map((issue, index) => <li key={`block-${index}`}>{issue}</li>)}</ul>
                  </div>
                </div>
              ) : null}
              {preview.warnings?.length ? (
                <div className="mv-notice">
                  <ClipboardCheck size={15} />
                  <div>
                    <strong>Planned column actions</strong>
                    <ul>{preview.warnings.map((warning, index) => <li key={`warn-${index}`}>{warning}</li>)}</ul>
                  </div>
                </div>
              ) : null}
              {combinedPreviewColumns.length ? (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Column</th>
                        <th className="num">Original missing</th>
                        <th className="num">After normalisation</th>
                        <th className="num">Newly introduced</th>
                        <th className="num">Resolved</th>
                        <th className="num">Imputed</th>
                        <th className="num">Deleted</th>
                        <th className="num">Remaining</th>
                      </tr>
                    </thead>
                    <tbody>
                      {combinedPreviewColumns.map((item) => (
                        <tr key={`preview-${item.column}`}>
                          <td><code className="code">{item.column}</code></td>
                          <td className="num">{numeric(item.originalMissing)}</td>
                          <td className="num">{numeric(item.afterNormalisationMissing)}</td>
                          <td className="num">{numeric(item.newlyIntroduced)}</td>
                          <td className="num">{numeric(item.resolved)}</td>
                          <td className="num">{numeric(item.imputedCount)}</td>
                          <td className="num">{numeric(item.deletedMissing)}</td>
                          <td className="num">{numeric(item.remainingMissing)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </section>
          ) : null}

          {canConfigure && approvalRequired ? (
            <section className="etl-compare-section" aria-label="Researcher approval">
              <h3>Explicit researcher approval</h3>
              <p className="field-hint">
                Approval is recorded against your authenticated account and written to the audit trail with
                strategy, columns, timestamp and note. No handling runs before this confirmation.
              </p>
              <div className="mv-controls">
                <label className="mv-field mv-field-grow">
                  <span>Approval note (optional)</span>
                  <input
                    className="input"
                    value={config.approvalNote ?? ''}
                    disabled={busyKey === 'approve'}
                    placeholder="e.g. Biostatistics review of synthetic dataset"
                    onChange={(event) => updateConfig({ approvalNote: event.target.value })}
                  />
                </label>
              </div>
              <label className="mv-check">
                <input
                  type="checkbox"
                  checked={confirmApproval}
                  disabled={busyKey === 'approve'}
                  onChange={(event) => setConfirmApproval(event.target.checked)}
                />
                I explicitly approve this missing-value handling plan and understand its effect on the processed copy.
              </label>
              <div className="form-actions">
                <Button
                  variant="secondary"
                  icon={<ShieldCheck size={16} />}
                  onClick={doApprove}
                  disabled={!confirmApproval || busyKey === 'approve' || Boolean(preview?.blockingIssues?.length)}
                >
                  Record researcher approval
                </Button>
                <Button
                  icon={<PlayCircle size={16} />}
                  onClick={() => void runAction('run', onRun)}
                  disabled={!approvalObtained || busyKey === 'run' || preview?.canApply === false}
                >
                  Run approved ETL
                </Button>
              </div>
            </section>
          ) : null}

          {canConfigure && !approvalRequired ? (
            <div className="form-actions">
              <Button
                icon={<PlayCircle size={16} />}
                onClick={() => void runAction('run', onRun)}
                disabled={busyKey === 'run'}
              >
                Run ETL with default preservation
              </Button>
            </div>
          ) : null}

          {approvalObtained ? (
            <div className="mv-notice" role="status">
              <ShieldCheck size={15} />
              <span>
                Approved by <strong>{config.approvedBy}</strong>
                {config.approvedAt ? ` at ${formatDateTime(config.approvedAt)}` : ''}.{' '}
                {text(config.approvalBasis ?? config.approvalNote)}
              </span>
            </div>
          ) : null}
        </>
      ) : null}

      {completedReport || preview ? (
        <section className="etl-compare-section" aria-label="Missing-value results and history">
          <h3>Before-and-after results and audit history</h3>
          {completedReport ? (
            <>
              <div className="etl-compare-grid etl-compare-grid-tight">
                <div className="etl-compare-detail"><span>Strategy</span><strong>{text(completedReport.strategyLabel ?? completedReport.strategy)}</strong></div>
                <div className="etl-compare-detail"><span>Original missing</span><strong>{numeric(completedReport.originalTotal)} <span className="etl-compare-arrow">→</span> {numeric(completedReport.processedTotal)}</strong></div>
                <div className="etl-compare-detail"><span>After normalisation</span><strong>{numeric(completedReport.afterNormalisationTotal)}</strong></div>
                <div className="etl-compare-detail"><span>Normalised markers</span><strong>{numeric(completedReport.markersStandardised)}</strong></div>
                <div className="etl-compare-detail"><span>Imputed missing</span><strong>{numeric(completedReport.imputedTotal)}</strong></div>
                <div className="etl-compare-detail"><span>Explicitly deleted missing</span><strong>{numeric(completedReport.deletedMissingTotal)}</strong></div>
                <div className="etl-compare-detail"><span>Remaining missing</span><strong>{numeric(completedReport.remainingMissing)} ({pct(completedReport.processedMissingPct)})</strong></div>
                <div className="etl-compare-detail"><span>Approval</span><strong>{completedReport.approval?.obtained ? `Obtained · ${text(completedReport.approval.approvedBy)}` : 'Not required / not obtained'}</strong></div>
              </div>
              <p className="field-hint">{text(completedReport.policy)}</p>
              {completedReport.byColumn?.length ? (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Column</th>
                        <th className="num">Original missing</th>
                        <th className="num">After normalisation</th>
                        <th className="num">Imputed</th>
                        <th className="num">Deleted</th>
                        <th className="num">Remaining</th>
                        <th>Selected strategy</th>
                        <th>Handling</th>
                        <th>Indicator</th>
                      </tr>
                    </thead>
                    <tbody>
                      {completedReport.byColumn.map((item) => (
                        <tr key={`result-${item.column}`}>
                          <td><code className="code">{text(item.column)}</code></td>
                          <td className="num">{numeric(item.originalMissing)} ({pct(item.originalMissingPct)})</td>
                          <td className="num">{numeric(item.afterNormalisationMissing)}</td>
                          <td className="num">{numeric(item.imputedCount)}</td>
                          <td className="num">{numeric(item.deletedMissing)}</td>
                          <td className="num">{numeric(item.remainingMissing ?? item.processedMissing)} ({pct(item.processedMissingPct)})</td>
                          <td>{text(item.selectedStrategy)}</td>
                          <td><Badge tone={toneForCategory(item.handlingCategory)}>{text(item.statusLabel ?? item.handlingCategory)}</Badge></td>
                          <td>{text(item.indicatorColumn)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              {imputationLog.length ? (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Column</th>
                        <th>Strategy / method</th>
                        <th>Imputation value &amp; statistical basis</th>
                        <th className="num">Original missing</th>
                        <th className="num">Imputed</th>
                        <th className="num">Remaining</th>
                        <th>Approval</th>
                        <th>Execution</th>
                        <th>Timestamp</th>
                      </tr>
                    </thead>
                    <tbody>
                      {imputationLog.map((entry, index) => (
                        <tr key={`log-${entry.column}-${index}`}>
                          <td><code className="code">{text(entry.column)}</code></td>
                          <td>{text(entry.strategy)} / {text(entry.method)}</td>
                          <td>
                            <strong>{text(entry.value)}</strong>
                            {entry.statisticalSummary?.note ? (
                              <><br /><small className="field-hint">{text(entry.statisticalSummary.note)}</small></>
                            ) : null}
                            {entry.statisticalSummary?.sourceValues != null ? (
                              <><br /><small className="field-hint">Source values: {numeric(entry.statisticalSummary.sourceValues)}</small></>
                            ) : null}
                          </td>
                          <td className="num">{numeric(entry.originalMissingCount)}</td>
                          <td className="num">{numeric(entry.imputedCount)}</td>
                          <td className="num">{numeric(entry.remainingMissing)}</td>
                          <td>
                            <Badge tone={entry.approvalObtained ? 'success' : 'neutral'}>
                              {entry.approvalRequired ? (entry.approvalObtained ? 'Obtained' : 'Not obtained') : 'Not required'}
                            </Badge>
                          </td>
                          <td>{text(entry.executionStatus)}</td>
                          <td>{entry.timestamp ? formatDateTime(entry.timestamp) : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </>
          ) : null}
          {missingHistory.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Timestamp</th><th>Column</th><th>Transformation</th><th className="num">Affected</th><th>Approval</th><th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {missingHistory.map((entry, index) => (
                    <tr key={`mv-history-${index}`}>
                      <td>{entry.timestamp ? formatDateTime(entry.timestamp) : '—'}</td>
                      <td><code className="code">{text(entry.column)}</code></td>
                      <td>{text(entry.transformation)}</td>
                      <td className="num">{numeric(entry.affectedRecords)}</td>
                      <td>
                        {entry.approvalRequired
                          ? <Badge tone={entry.approvalObtained ? 'success' : 'danger'}>{entry.approvalObtained ? 'Obtained' : 'Not obtained'}</Badge>
                          : <Badge tone="neutral">Not required</Badge>}
                      </td>
                      <td>{text(entry.reason)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="field-hint">No missing-value transformations recorded yet.</p>
          )}
        </section>
      ) : null}
    </Card>
  );
};
