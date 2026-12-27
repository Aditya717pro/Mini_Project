import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  ArrowRight,
  Download,
  GitCompare,
  Layers,
  Play,
  RefreshCw,
  ShieldCheck,
  Stethoscope,
} from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  InfoRow,
  LoadingState,
  PageHeader,
  StatCard,
  type Tone,
} from '../components/ui';
import { useDemo } from '../store/DemoStore';
import {
  asConditionSatisfaction,
  conditionLabel,
  formatDateTime,
  formatNumber,
  formatPercentagePoints,
  formatSimilarityPercent,
} from '../lib/format';
import type { SynthMedComparisonDetail } from '../types';

const tooltipStyle = {
  borderRadius: 10,
  border: '1px solid var(--border)',
  fontSize: 12,
  boxShadow: 'var(--shadow)',
};

const percent = formatSimilarityPercent;

const similarityTone = (value: number | null | undefined): Tone => {
  if (value == null) return 'neutral';
  if (value >= 0.85) return 'success';
  if (value >= 0.7) return 'warning';
  return 'danger';
};

/** Stored interval reports predating the missingValues field: mapped + unmapped + missing = total rows. */
const intervalMissingValues = (rule: Record<string, unknown>, syntheticRows: number): number | null => {
  const explicit = rule.missingValues;
  if (typeof explicit === 'number' && Number.isFinite(explicit)) return explicit;
  if (rule.type !== 'numeric_to_source_interval') return null;
  const mapped = rule.mappedValues;
  const unmapped = rule.unmappedValues;
  if (typeof mapped !== 'number' || typeof unmapped !== 'number') return null;
  return Math.max(0, syntheticRows - mapped - unmapped);
};

export const SynthMedComparison = () => {
  const { comparisonId } = useParams();
  const navigate = useNavigate();
  const {
    synthSources,
    synthGenerated,
    synthComparisons,
    listSynthMedComparisons,
    getSynthMedComparison,
    createSynthMedComparison,
    downloadSynthMedComparisonReport,
    notify,
  } = useDemo();

  const [sourceId, setSourceId] = useState('');
  const [generatedId, setGeneratedId] = useState('');
  const [name, setName] = useState('');
  const [detail, setDetail] = useState<SynthMedComparisonDetail | null>(null);
  const [chartColumn, setChartColumn] = useState('');
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyAttempt, setHistoryAttempt] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailAttempt, setDetailAttempt] = useState(0);
  const [running, setRunning] = useState(false);

  const availableGenerated = useMemo(
    () => synthGenerated.filter((item) => synthSources.some((source) => source.id === item.sourceDatasetId)),
    [synthGenerated, synthSources],
  );

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        await listSynthMedComparisons();
        if (!cancelled) setHistoryError(null);
      } catch (error) {
        if (!cancelled) {
          setHistoryError(error instanceof Error ? error.message : 'Could not load comparison history.');
        }
      } finally {
        if (!cancelled) setHistoryLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [listSynthMedComparisons, historyAttempt]);

  useEffect(() => {
    if (!generatedId && availableGenerated.length) {
      setGeneratedId(availableGenerated[0].id);
    }
  }, [availableGenerated, generatedId]);

  useEffect(() => {
    if (!generatedId) return;
    const selected = availableGenerated.find((item) => item.id === generatedId);
    if (selected && selected.sourceDatasetId !== sourceId) {
      setSourceId(selected.sourceDatasetId);
    }
  }, [availableGenerated, generatedId, sourceId]);

  useEffect(() => {
    if (!comparisonId) {
      setDetail(null);
      setDetailError(null);
      setChartColumn('');
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    const load = async () => {
      try {
        const result = await getSynthMedComparison(comparisonId);
        if (!cancelled) {
          setDetail(result);
          setDetailError(null);
          setChartColumn(result.charts[0]?.column ?? '');
        }
      } catch (error) {
        if (!cancelled) {
          setDetail(null);
          setDetailError(error instanceof Error ? error.message : 'Could not load this comparison.');
        }
      } finally {
        if (!cancelled) setDetailLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [comparisonId, getSynthMedComparison, detailAttempt]);

  const activeChart = useMemo(() => {
    if (!detail) return null;
    return detail.charts.find((chart) => chart.column === chartColumn) ?? detail.charts[0] ?? null;
  }, [chartColumn, detail]);

  const generatedMetadata = detail?.generatedMetadata;
  const requestedConditions = generatedMetadata?.requestedConditions ?? [];
  const hasRequestedConditions = requestedConditions.length > 0;
  const comparisonSatisfaction = hasRequestedConditions
    ? asConditionSatisfaction(generatedMetadata?.conditionSatisfaction)
    : null;
  const clinical = detail?.clinical;
  const privacy = detail?.privacy;
  const clinicalValidation = detail?.clinicalValidation;
  const columnClassification = detail?.columnClassification ?? [];
  const classificationByColumn = new Map(columnClassification.map((item) => [item.column, item]));

  const chartData = useMemo(
    () =>
      (activeChart?.points ?? []).map((point) => ({
        label: point.category ?? point.bucket ?? '',
        original: point.original,
        synthetic: point.synthetic,
      })),
    [activeChart],
  );

  const runComparison = useCallback(async () => {
    if (!sourceId || !generatedId) {
      notify('error', 'Select two datasets', 'Choose an original source and its synthetic output.');
      return;
    }
    setRunning(true);
    try {
      const result = await createSynthMedComparison({
        sourceDatasetId: sourceId,
        generatedDatasetId: generatedId,
        name,
      });
      setDetail(result);
      setChartColumn(result.charts[0]?.column ?? '');
      setName('');
      navigate(`/synthmed/comparison/${result.id}`);
    } catch {
      // Store already reports the error.
    } finally {
      setRunning(false);
    }
  }, [createSynthMedComparison, generatedId, name, navigate, notify, sourceId]);

  const refreshHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      await listSynthMedComparisons();
      setHistoryError(null);
    } catch (error) {
      setHistoryError(error instanceof Error ? error.message : 'Could not load comparison history.');
    } finally {
      setHistoryLoading(false);
    }
  }, [listSynthMedComparisons]);

  return (
    <>
      <PageHeader
        eyebrow="SynthMed"
        title="Original vs Synthetic Comparison"
        description="Calculate stored, chart-ready comparisons from an authorised source dataset and its real synthetic output."
        actions={
          <Link to="/synthmed">
            <Button variant="secondary" icon={<ArrowRight size={16} />}>SynthMed overview</Button>
          </Link>
        }
      />

      <Alert tone="warning" title="Interpretation limits">
        These statistics describe observed similarity only. They do not establish clinical validity, anonymity, or fitness
        for a particular research use. Review column coverage and every limitation below before using an output.
      </Alert>

      <Card className="selector-card">
        <CardHeader
          title="New comparison"
          subtitle="Choose a synthetic dataset; its original source is selected automatically from the generation record."
        />
        {availableGenerated.length === 0 ? (
          <EmptyState
            title="No comparable datasets available"
            description="Upload an original dataset and generate a completed synthetic output before running a comparison."
            action={<Link to="/synthmed/generate"><Button icon={<Play size={16} />}>Generate synthetic data</Button></Link>}
          />
        ) : (
          <>
            <div className="selector-row">
              <div>
                <label className="field-label" htmlFor="comparison-source">Original dataset</label>
                <select
                  id="comparison-source"
                  className="input"
                  value={sourceId}
                  onChange={(event) => setSourceId(event.target.value)}
                >
                  {synthSources.map((source) => (
                    <option key={source.id} value={source.id}>{source.datasetName}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label" htmlFor="comparison-generated">Synthetic dataset</label>
                <select
                  id="comparison-generated"
                  className="input"
                  value={generatedId}
                  onChange={(event) => setGeneratedId(event.target.value)}
                >
                  {availableGenerated.map((item) => (
                    <option key={item.id} value={item.id}>{item.datasetName}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label" htmlFor="comparison-name">Comparison name</label>
                <input
                  id="comparison-name"
                  className="input"
                  value={name}
                  placeholder="Optional label"
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <Button icon={<GitCompare size={16} />} onClick={() => void runComparison()} disabled={running}>
                {running ? 'Calculating…' : 'Run comparison'}
              </Button>
            </div>
            <p className="field-hint">
              Calculations run against the stored files on the server. No statistics are generated in the browser.
            </p>
          </>
        )}
      </Card>

      <div className="grid-2">
        <Card>
          <CardHeader
            title="Comparison history"
            subtitle="Calculations saved for this account"
            action={
              <Button variant="ghost" size="sm" icon={<RefreshCw size={14} />} onClick={() => void refreshHistory()}>
                Refresh
              </Button>
            }
          />
          {historyLoading ? (
            <LoadingState label="Loading comparisons…" />
          ) : historyError ? (
            <Alert tone="danger" title="Could not load comparison history">
              {historyError}{' '}
              <Button variant="secondary" size="sm" onClick={() => setHistoryAttempt((n) => n + 1)}>
                Retry
              </Button>
            </Alert>
          ) : synthComparisons.length === 0 ? (
            <EmptyState
              title="No saved comparisons"
              description="Run your first comparison above. Results, charts and report files are stored with the SynthMed module."
            />
          ) : (
            <div className="metric-list">
              {synthComparisons.map((item) => (
                <div key={item.id} className="metric-row">
                  <div>
                    <button
                      type="button"
                      className="inline-link"
                      onClick={() => navigate(`/synthmed/comparison/${item.id}`)}
                    >
                      {item.name}
                    </button>
                    <div className="stat-hint">
                      {item.generatedDatasetName}
                      {item.generatedMetadata?.model || item.generatedMetadata?.generationMode
                        ? ` · ${item.generatedMetadata?.generationMode ?? 'Unconditional'} · ${item.generatedMetadata?.model ?? '—'}`
                        : ''}
                    </div>
                  </div>
                  <div className="selector-meta">
                    <Badge
                      tone={similarityTone(item.summary.overallSimilarity)}
                      title="Normalized distribution similarity after documented representation normalization"
                    >
                      Normalized {percent(item.summary.overallSimilarity)}
                    </Badge>
                    <span className="stat-hint">
                      {item.summary.rawOverallSimilarity != null
                        ? `Raw ${percent(item.summary.rawOverallSimilarity)} · `
                        : ''}
                      {formatDateTime(item.createdAt)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card>
          <CardHeader
            title="Selected comparison"
            subtitle={detail ? detail.method : 'No comparison selected'}
            action={
              detail?.reportAvailable ? (
                <div style={{ display: 'flex', gap: 8 }}>
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<Download size={14} />}
                  onClick={() => void downloadSynthMedComparisonReport(detail.id, 'json')}
                >
                  JSON
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<Download size={14} />}
                  onClick={() => void downloadSynthMedComparisonReport(detail.id, 'pdf')}
                >
                  PDF
                </Button>
                </div>
              ) : null
            }
          />
          {detailLoading ? (
            <LoadingState label="Loading comparison…" />
          ) : detailError ? (
            <Alert tone="danger" title="Could not open this comparison">
              {detailError}{' '}
              <Button variant="secondary" size="sm" onClick={() => setDetailAttempt((n) => n + 1)}>
                Retry
              </Button>
            </Alert>
          ) : !detail ? (
            <EmptyState
              title="Select a saved comparison"
              description="Choose a comparison from history or run a new one to inspect distribution charts and column metrics."
            />
          ) : (
            <>
              <InfoRow label="Original">{detail.sourceDatasetName}</InfoRow>
              <InfoRow label="Synthetic">{detail.generatedDatasetName}</InfoRow>
              <InfoRow label="Generation mode">{generatedMetadata?.generationMode ?? 'Unconditional'}</InfoRow>
              <InfoRow label="Generation profile">
                {clinical?.generationProfile ?? generatedMetadata?.generationProfile ?? 'Standard'}
              </InfoRow>
              <InfoRow label="Generation status">{(generatedMetadata?.status as string) || 'Completed'}</InfoRow>
              <InfoRow label="Selected model">
                {generatedMetadata?.modelName ?? generatedMetadata?.model ?? '—'}
              </InfoRow>
              <InfoRow label="Requested conditions">
                {hasRequestedConditions ? (
                  <ul className="checklist">
                    {requestedConditions.map((condition, index) => (
                      <li key={index}><ShieldCheck size={14} />{conditionLabel(condition)}</li>
                    ))}
                  </ul>
                ) : (
                  'None'
                )}
              </InfoRow>
              <InfoRow label="Condition satisfaction">
                {comparisonSatisfaction ? (
                  <Badge
                    tone={comparisonSatisfaction.passed === false ? 'danger' : 'success'}
                    title={comparisonSatisfaction.method}
                  >
                    {comparisonSatisfaction.passed === false ? 'Failed' : 'Passed'}
                    {comparisonSatisfaction.combined
                      ? ` · ${formatPercentagePoints(comparisonSatisfaction.combined.satisfactionPercentage)}`
                      : ''}
                  </Badge>
                ) : hasRequestedConditions ? (
                  'Not applicable – no satisfaction result recorded'
                ) : (
                  'Not applicable – No conditions requested'
                )}
              </InfoRow>
              <InfoRow label="Created">{formatDateTime(detail.createdAt)} by {detail.createdBy}</InfoRow>
              <InfoRow label="Report">{detail.reportAvailable ? 'JSON report stored' : 'Not available'}</InfoRow>
            </>
          )}
        </Card>
      </div>

      {detail ? (
        <>
          <div className="stats-grid">
            <StatCard
              label="Normalized overall similarity"
              value={percent(detail.summary.overallSimilarity)}
              hint={`Mean of ${formatNumber(detail.summary.evaluatedColumnCount ?? 0)} column-level distribution similarities after documented representation normalization (${formatNumber(detail.summary.comparedColumnCount ?? detail.summary.sharedColumns)} compared columns, each counted once)`}
              icon={<GitCompare size={20} />}
              tone={similarityTone(detail.summary.overallSimilarity)}
            />
            <StatCard
              label="Columns compared"
              value={formatNumber(detail.summary.comparedColumnCount ?? detail.summary.sharedColumns)}
              hint={`${formatNumber(detail.summary.evaluatedColumnCount ?? 0)} evaluated · ${formatNumber(detail.summary.skippedColumns.length)} skipped · ${detail.summary.onlySourceColumns.length} original-only · ${detail.summary.onlySyntheticColumns.length} synthetic-only`}
              icon={<Layers size={20} />}
              tone="info"
            />
            <StatCard
              label="Record count delta"
              value={formatNumber(detail.summary.rowDifference)}
              hint={`${formatNumber(detail.summary.sourceRows)} → ${formatNumber(detail.summary.syntheticRows)} rows`}
              icon={<Play size={20} />}
              tone="purple"
            />
            <StatCard
              label="Missingness delta"
              value={formatPercentagePoints(detail.summary.missingnessDeltaPercentage, 2)}
              hint="Mean absolute percentage-point difference"
              icon={<ShieldCheck size={20} />}
              tone="warning"
            />
          </div>

          <Alert tone="warning" title="Similarity interpretation">
            {percent(detail.summary.overallSimilarity)} is the normalized distribution similarity: observed column
            distributions match after the documented representation normalization. It does not mean record-level
            identity, clinical validity, or privacy safety. Raw unnormalized similarity without representation
            alignment is {percent(detail.summary.rawOverallSimilarity)}; both values are descriptive only.
          </Alert>

          <Card>
            <CardHeader
              title="Clinical validation"
              subtitle="Configured documented rules only. Structural checks are reported separately and do not prove clinical validity."
              action={<Badge tone={clinicalValidation?.clinicalValidityAssessed ? 'info' : 'warning'}>
                {clinicalValidation?.status ?? 'Not assessed'}
              </Badge>}
            />
            {!clinicalValidation?.clinicalValidityAssessed ? (
              <Alert tone="warning" title="Clinical validity not assessed">
                {clinicalValidation?.assessmentNote ?? 'Clinical validity not assessed — no applicable clinical rules were evaluated.'}{' '}
                {clinicalValidation?.structuralValidationDistinction ?? 'Schema and generation-stage preservation are structural checks, not clinical validity evidence.'}
              </Alert>
            ) : null}
            <div className="grid-2 grid-2-wide">
              <div>
                <h4>Original records</h4>
                <div className="info-list">
                  <InfoRow label="Passed checks">{formatNumber(clinicalValidation?.passedChecks ?? clinical?.sourceCheckSummary?.passedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Failed checks">{formatNumber(clinicalValidation?.failedChecks ?? clinical?.sourceCheckSummary?.failedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Warning checks">{formatNumber(clinicalValidation?.warningChecks ?? 0)}</InfoRow>
                  <InfoRow label="Not evaluated">{formatNumber(clinicalValidation?.notEvaluatedChecks ?? clinical?.sourceCheckSummary?.notEvaluatedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Records checked">{formatNumber(clinical?.sourceValidation?.totalRecords ?? 0)}</InfoRow>
                </div>
              </div>
              <div>
                <h4>Synthetic records</h4>
                <div className="info-list">
                  <InfoRow label="Passed checks">{formatNumber(clinicalValidation?.syntheticPassedChecks ?? clinical?.syntheticCheckSummary?.passedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Failed checks">{formatNumber(clinicalValidation?.syntheticFailedChecks ?? clinical?.syntheticCheckSummary?.failedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Warning checks">{formatNumber(clinicalValidation?.syntheticWarningChecks ?? 0)}</InfoRow>
                  <InfoRow label="Not evaluated">{formatNumber(clinicalValidation?.syntheticNotEvaluatedChecks ?? clinical?.syntheticCheckSummary?.notEvaluatedChecks ?? 0)}</InfoRow>
                  <InfoRow label="Records checked">{formatNumber(clinical?.syntheticValidation?.totalRecords ?? 0)}</InfoRow>
                </div>
              </div>
            </div>
            {clinicalValidation?.checkDetails?.length ? (
              <div className="table-wrap">
                <table className="table table-compact">
                  <thead><tr><th>Check</th><th>Status</th><th>Required columns</th><th>Reason / rule</th></tr></thead>
                  <tbody>
                    {clinicalValidation.checkDetails.map((check) => (
                      <tr key={check.name}>
                        <td>{check.name.replace(/_/g, ' ')}</td>
                        <td><Badge tone={check.status === 'Passed' ? 'success' : check.status === 'Failed' ? 'danger' : check.status === 'Warning' ? 'warning' : 'neutral'}>{check.status}</Badge></td>
                        <td>{check.requiredColumns?.length ? check.requiredColumns.join(', ') : '—'}</td>
                        <td>{check.reason || check.rule || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            {clinicalValidation?.warnings?.length ? (
              <ul className="checklist">
                {clinicalValidation.warnings.map((warning, index) => (
                  <li key={`${warning.message}-${index}`}><Stethoscope size={14} />{warning.message}</li>
                ))}
              </ul>
            ) : null}
            <InfoRow label="Structural schema validation">
              <Badge tone={clinical?.schemaValidation?.passed ? 'neutral' : 'danger'}>
                {clinical?.schemaValidation?.passed ? 'Schema passed' : 'Schema failed / not available'}
              </Badge>
              {' — '}{clinicalValidation?.schemaValidationNote ?? 'Structural schema validation only; not clinical validity.'}
            </InfoRow>
            <InfoRow label="Rejection sampling">
              {clinical?.rejectionSampling?.attempts ?? '—'} / {clinical?.rejectionSampling?.maxAttempts ?? '—'} attempts · {formatNumber(clinical?.rejectionSampling?.rejectedRecords ?? 0)} rejected
            </InfoRow>
            {clinical?.limitations?.length ? (
              <ul className="checklist">
                {clinical.limitations.map((limitation) => (
                  <li key={limitation}><Stethoscope size={14} />{limitation}</li>
                ))}
              </ul>
            ) : null}
          </Card>

          <Card>
            <CardHeader
              title="Privacy evaluation"
              subtitle="Heuristic screening only. No differential privacy mechanism is applied."
              action={<Badge tone={privacy?.privacyEvaluationPerformed ? 'warning' : 'danger'}>
                {privacy?.privacyEvaluationPerformed ? 'Evaluated (heuristic)' : 'Not evaluated'}
              </Badge>}
            />
            <Alert tone={privacy?.privacyEvaluationPerformed ? 'warning' : 'danger'} title={privacy?.headline ?? 'Privacy risk not fully evaluated'}>
              {privacy?.sourceAlignedWarning ?? 'Strict source-aligned generation retains substantial source information and is not anonymous; no differential privacy mechanism is applied.'}
            </Alert>
            <div className="grid-2 grid-2-wide">
              <div className="info-list">
                <InfoRow label="Differential privacy">{privacy?.differentialPrivacyStatus ?? 'No differential privacy mechanism is implemented.'}</InfoRow>
                <InfoRow label="Privacy evaluation status">{privacy?.status ?? 'Not evaluated'}</InfoRow>
                <InfoRow label="Membership inference">Not evaluated</InfoRow>
                <InfoRow label="Attribute inference">Not evaluated</InfoRow>
                <InfoRow label="Method">{privacy?.method ?? '—'}</InfoRow>
              </div>
              <div className="info-list">
                <InfoRow label="Exact overlap">{privacy?.exactOverlapRecords == null ? 'Not evaluated' : `${formatNumber(privacy.exactOverlapRecords)} (${formatPercentagePoints(privacy.exactOverlapPercentage, 2)})`}</InfoRow>
                <InfoRow label="Synthetic duplicates">{privacy?.syntheticDuplicateRecords == null ? 'Not evaluated' : formatNumber(privacy.syntheticDuplicateRecords)}</InfoRow>
                <InfoRow label="Source duplicates">{privacy?.realDuplicateRecords == null ? 'Not evaluated' : formatNumber(privacy.realDuplicateRecords)}</InfoRow>
                <InfoRow label="Nearest-neighbour suspicious">{privacy?.nearestNeighbourDistance?.suspiciousRecords == null ? 'Not evaluated' : `${formatNumber(privacy.nearestNeighbourDistance.suspiciousRecords)} (threshold ${formatNumber(privacy.nearestNeighbourDistance.threshold ?? 0.05)})`}</InfoRow>
                <InfoRow label="NewRowSynthesis">
                  {privacy?.newRowSynthesisScore == null
                    ? (privacy?.newRowSynthesisError
                      ? `Not available — NewRowSynthesis could not be computed (${privacy.newRowSynthesisError}).`
                      : 'Not evaluated')
                    : formatNumber(privacy.newRowSynthesisScore)}
                </InfoRow>
              </div>
            </div>
            <InfoRow label="Risky columns">
              Identifiers: {privacy?.riskyColumns?.identifiers?.length ? privacy.riskyColumns.identifiers.join(', ') : 'none'} · Quasi-identifiers: {privacy?.riskyColumns?.quasiIdentifiers?.length ? privacy.riskyColumns.quasiIdentifiers.join(', ') : 'none'}
            </InfoRow>
            {privacy?.warnings?.length ? (
              <ul className="checklist">
                {privacy.warnings.map((warning) => (
                  <li key={warning}><ShieldCheck size={14} />{warning}</li>
                ))}
              </ul>
            ) : null}
            {privacy?.limitations?.length ? (
              <ul className="checklist">
                {privacy.limitations.map((limitation) => (
                  <li key={limitation}><ShieldCheck size={14} />{limitation}</li>
                ))}
              </ul>
            ) : null}
            <p className="muted">{privacy?.note ?? 'No differential privacy, membership-inference or attribute-inference guarantee is provided.'}</p>
          </Card>

          <Card>
            <CardHeader
              title="Distribution comparison"
              subtitle={activeChart ? activeChart.title : 'No chartable shared columns'}
              action={
                detail.charts.length > 1 ? (
                  <select
                    className="input input-sm"
                    value={chartColumn}
                    onChange={(event) => setChartColumn(event.target.value)}
                    aria-label="Choose chart column"
                  >
                    {detail.charts.map((chart) => (
                      <option key={chart.column} value={chart.column}>{chart.column}</option>
                    ))}
                  </select>
                ) : null
              }
            />
            {activeChart && chartData.length ? (
              <div className="chart-box">
                <ResponsiveContainer width="100%" height={340}>
                  <BarChart data={chartData} margin={{ top: 12, right: 16, bottom: 12, left: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: 'var(--text-2)' }} interval={0} angle={-15} />
                    <YAxis tick={{ fontSize: 11, fill: 'var(--text-2)' }} />
                    <Tooltip contentStyle={tooltipStyle} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="original" name="Original" fill="var(--primary)" radius={[3, 3, 0, 0]} />
                    <Bar dataKey="synthetic" name="Synthetic" fill="var(--success)" radius={[3, 3, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <EmptyState
                title="No distribution chart available"
                description="Shared columns had no comparable values, or their recorded kinds differ. Inspect the table below."
              />
            )}
          </Card>

          <Card>
            <CardHeader
              title="Representation normalization"
              subtitle="Explicit alignment rules applied before calculating distribution distances; stored datasets are never modified."
            />
            <p className="muted">
              Normalized overall similarity: {percent(detail.summary.overallSimilarity)} · Raw unnormalized similarity:{' '}
              {percent(detail.summary.rawOverallSimilarity)}.{' '}
              {detail.comparisonNormalization?.overallFormula ?? 'Mean of column-level distribution similarities'}.
            </p>
            {detail.comparisonNormalization?.intervalInclusivity ? (
              <p className="muted">
                Interval boundaries: {detail.comparisonNormalization.intervalInclusivity}; each generated value maps to at most one source interval.
              </p>
            ) : null}
            {detail.comparisonNormalization?.ordinalPolicy ? (
              <p className="muted">{detail.comparisonNormalization.ordinalPolicy}</p>
            ) : null}
            {detail.comparisonNormalization?.columns && Object.keys(detail.comparisonNormalization.columns).length ? (
              <div className="table-wrap">
                <table className="table table-compact">
                  <thead>
                    <tr>
                      <th>Column</th>
                      <th>Normalization</th>
                      <th className="num">Mapped</th>
                      <th className="num">Unmapped</th>
                      <th className="num">Missing</th>
                      <th>Rule &amp; caveat</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(detail.comparisonNormalization.columns).map(([name, rule]) => (
                      <tr key={name}>
                        <td>{name}</td>
                        <td>
                          {rule.type}
                          {rule.applied === false ? ' (not applied; raw retained)' : ''}
                        </td>
                        <td className="num">
                          {rule.mappedValues == null ? '—' : formatNumber(rule.mappedValues)}
                        </td>
                        <td className="num">
                          {rule.unmappedValues == null ? '—' : formatNumber(rule.unmappedValues)}
                        </td>
                        <td className="num">
                          {(() => {
                            const missing = intervalMissingValues(rule, detail.summary.syntheticRows);
                            return missing == null ? '—' : formatNumber(missing);
                          })()}
                        </td>
                        <td>
                          {rule.rule ?? rule.reason}
                          {rule.inclusivity ? ` Bounds: ${rule.inclusivity}.` : ''}
                          {rule.intervalBounds?.length ? (
                            <div className="stat-hint">
                              {rule.intervalBounds
                                .map((bound) => `${bound.label} [${bound.lower}, ${bound.upper}]`)
                                .join(', ')}
                            </div>
                          ) : null}
                          {rule.caveat ? ` ${rule.caveat}` : ''}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="muted">No representation normalization was required; raw stored categories were compared directly.</p>
            )}
            <ul className="checklist">
              {(detail.comparisonNormalization?.rules ?? []).map((rule) => (
                <li key={rule}><ShieldCheck size={14} />{rule}</li>
              ))}
            </ul>
          </Card>

          <Card>
            <CardHeader
              title="Column-level metrics"
              subtitle="Normalized similarity = (1 − distance) × 100; categorical/ordinal columns use total variation distance and continuous numerical columns use Kolmogorov-Smirnov distance. Select a column name to view its chart."
            />
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Column</th>
                    <th>Kind</th>
                    <th>Distance metric</th>
                    <th className="num">Similarity</th>
                    <th className="num">Raw similarity</th>
                    <th className="num">Missing original</th>
                    <th className="num">Missing synthetic</th>
                    <th className="num">Original unique categories</th>
                    <th className="num">Raw synthetic unique values</th>
                    <th className="num">Normalized synthetic unique categories</th>
                    <th>Classification / approval</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.columns.map((column) => (
                    <tr key={column.name}>
                      <td>
                        <button type="button" className="inline-link" onClick={() => setChartColumn(column.name)}>
                          {column.name}
                        </button>
                      </td>
                      <td>{column.sourceKind}{column.sourceKind !== column.syntheticKind ? ` → ${column.syntheticKind}` : ''}</td>
                      <td>
                        {column.metric}
                        {column.metricRationale ? <div className="stat-hint">{column.metricRationale}</div> : null}
                      </td>
                      <td className="num">
                        <Badge tone={similarityTone(column.similarity)}>{percent(column.similarity)}</Badge>
                      </td>
                      <td className="num">{percent(column.rawSimilarity)}</td>
                      <td className="num">{formatPercentagePoints(column.sourceMissingPercentage, 2)}</td>
                      <td className="num">{formatPercentagePoints(column.syntheticMissingPercentage, 2)}</td>
                      <td className="num">{formatNumber(column.sourceUniqueCount)}</td>
                      <td className="num">{formatNumber(column.syntheticUniqueCount)}</td>
                      <td className="num">
                        {formatNumber(column.normalizedSyntheticUniqueCount ?? column.syntheticUniqueCount)}
                        {column.normalization?.applied === false ? (
                          <div className="stat-hint">raw retained</div>
                        ) : null}
                      </td>
                      <td>
                        {(() => {
                          const c = classificationByColumn.get(column.name);
                          if (!c) return <span className="stat-hint">Not available</span>;
                          return (
                            <div>
                              <div>{c.semanticCategory ?? 'Unclassified'} · {c.classificationConfidence ?? 'Not available'}</div>
                              <div className="stat-hint">{c.approvalSource ?? 'Not available'}{c.requiresResearcherReview ? ' · Requires researcher review.' : ''}</div>
                              {c.exclusionReason ? <div className="stat-hint">{c.exclusionReason}</div> : null}
                            </div>
                          );
                        })()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <div className="grid-2">
            <Card>
              <CardHeader title="Schema coverage" subtitle="Columns present in only one dataset and aggregation inputs" />
              <InfoRow label="Only in original">
                {detail.summary.onlySourceColumns.length ? detail.summary.onlySourceColumns.join(', ') : 'None'}
              </InfoRow>
              <InfoRow label="Only in synthetic">
                {detail.summary.onlySyntheticColumns.length ? detail.summary.onlySyntheticColumns.join(', ') : 'None'}
              </InfoRow>
              <InfoRow label="Compared columns">
                {formatNumber(detail.summary.comparedColumnCount ?? detail.summary.comparedColumns.length)}
                {' · '}
                {formatNumber(detail.summary.evaluatedColumnCount ?? 0)} evaluated ·{' '}
                {formatNumber(detail.summary.skippedColumns.length)} skipped
              </InfoRow>
              {detail.summary.skippedColumns.length ? (
                <ul className="checklist">
                  {detail.summary.skippedColumns.map((item) => (
                    <li key={item.column}><Stethoscope size={14} />{item.column}: {item.reason}</li>
                  ))}
                </ul>
              ) : null}
              <InfoRow label="Continuous numeric similarity (KS)">{percent(detail.summary.numericSimilarity)}</InfoRow>
              <InfoRow label="Ordinal + categorical similarity (TV)">{percent(detail.summary.categoricalSimilarity)}</InfoRow>
              <InfoRow label="Raw unnormalized overall similarity">{percent(detail.summary.rawOverallSimilarity)}</InfoRow>
            </Card>
            <Card>
              <CardHeader title="Method & limitations" subtitle="Read before interpreting the scores" />
              <p className="muted">{detail.method}</p>
              <ul className="activity-list">
                {detail.limitations.map((item) => (
                  <li key={item}><span>{item}</span></li>
                ))}
              </ul>
            </Card>
          </div>
        </>
      ) : null}
    </>
  );
};
