import { Download, FileText, ShieldCheck } from 'lucide-react';
import { Badge, Button, Card, CardHeader, type Tone } from './ui';
import { formatDateTime, formatNumber } from '../lib/format';
import type {
  DataQualityIssue,
  EtlComparisonDimension,
  EtlComparisonFormat,
  EtlQualityReport,
  EtlRepeatedIdentifiers,
  EtlSchemaChange,
  MissingValueByColumn,
} from '../types';

interface EtlComparisonProps {
  report?: EtlQualityReport;
  busy: string | null;
  onDownloadProcessed: () => void;
  onDownloadComparison: (format: EtlComparisonFormat) => void;
}

const DIMENSIONS = ['completeness', 'uniqueness', 'validity', 'consistency'] as const;

const text = (value: unknown): string =>
  value == null || value === '' ? '—' : String(value);

const numeric = (value: unknown): string =>
  typeof value === 'number' ? formatNumber(value) : '—';

const percentage = (value: number | null | undefined): string =>
  value == null ? 'Not evaluated' : `${value}%`;

const statusTone = (status: string | undefined): Tone => {
  if (status === 'Passed' || status === 'Evaluated') return 'success';
  if (status === 'Failed') return 'danger';
  return 'neutral';
};

const missingTone = (status: string): Tone => {
  if (status === 'resolved') return 'success';
  if (status === 'introduced') return 'danger';
  return 'neutral';
};

const checksumPreview = (value: unknown) => {
  const digest = typeof value === 'string' ? value : '';
  if (!digest) return 'Not recorded in this report';
  return <code className="code etl-compare-checksum" title={digest}>{`${digest.slice(0, 18)}…${digest.slice(-8)}`}</code>;
};

/** A single, light-themed before-and-after view built from persisted ETL results. */
export const EtlComparison = ({
  report,
  busy,
  onDownloadProcessed,
  onDownloadComparison,
}: EtlComparisonProps) => {
  const structure = report?.schemaComparison;
  const quality = (report?.dataQuality ?? {}) as unknown as Record<
    string,
    EtlComparisonDimension | boolean | undefined
  >;
  const beforeMissing = report?.missingBeforeByColumn ?? {};
  const afterMissing = report?.missingAfterByColumn ?? {};
  const missingColumns = Array.from(new Set([...Object.keys(beforeMissing), ...Object.keys(afterMissing)]));
  const markers =
    report?.missingMarkersStandardised ??
    Object.values(report?.missingMarkerRepresentations ?? {}).reduce((total, count) => total + count, 0);
  const repeated: EtlRepeatedIdentifiers = report?.repeatedIdentifiers ?? {};
  const schemaChanges: EtlSchemaChange[] = structure?.dataTypeChanges ?? [];
  const conversions = report?.normalizations ?? [];
  const validity = quality.validity as EtlComparisonDimension | undefined;
  const uniqueness = quality.uniqueness as EtlComparisonDimension | undefined;
  const history = report?.transformationHistory ?? [];
  const verification = (report?.loadVerification ?? {}) as Record<string, unknown>;
  const rowsBefore = report?.rowsBefore ?? report?.originalRowCount;
  const rowsAfter = report?.rowsAfter ?? report?.processedRowCount;

  const totalBefore = Object.values(beforeMissing).reduce((total, item) => total + (item.missing ?? 0), 0);
  const totalAfter = Object.values(afterMissing).reduce((total, item) => total + (item.missing ?? 0), 0);
  const missingDetail = report?.missingValues;
  const missingDetailByColumn = new Map<string, MissingValueByColumn>(
    (missingDetail?.byColumn ?? []).map((item) => [String(item.column), item]),
  );

  return (
    <Card className="etl-compare">
      <CardHeader
        title="Before-and-after comparison"
        subtitle="Every figure below is calculated from the completed ETL job's persisted results. Original uploads are never changed."
        action={<Badge tone="info">Original → Processed</Badge>}
      />

      <div className="etl-compare-grid">
        <Card className="etl-compare-stat">
          <span>Rows</span>
          <strong>{numeric(rowsBefore)} <span className="etl-compare-arrow">→</span> {numeric(rowsAfter)}</strong>
          <small>{rowsBefore === rowsAfter ? 'Row count preserved' : 'Row count changed'}</small>
        </Card>
        <Card className="etl-compare-stat">
          <span>Columns</span>
          <strong>
            {numeric(report?.columnsBefore ?? report?.originalColumnCount)} <span className="etl-compare-arrow">→</span>{' '}
            {numeric(report?.columnsAfter ?? report?.processedColumnCount)}
          </strong>
          <small>{report?.columnsPreserved ? 'Column count preserved' : 'Column count changed'}</small>
        </Card>
        <Card className="etl-compare-stat">
          <span>Missing cells</span>
          <strong>{numeric(totalBefore)} <span className="etl-compare-arrow">→</span> {numeric(totalAfter)}</strong>
          <small>{numeric(markers)} markers normalised</small>
        </Card>
        <Card className="etl-compare-stat">
          <span>Exact duplicate rows</span>
          <strong>
            {numeric(report?.originalExactDuplicateRows ?? (uniqueness as unknown as Record<string, number>)?.originalExactDuplicateRows)}{' '}
            <span className="etl-compare-arrow">→</span> {numeric(report?.duplicateCount ?? report?.duplicatesDetected)}
          </strong>
          <small>{numeric(report?.duplicatesRemoved)} removed (opt-in only)</small>
        </Card>
      </div>

      <section className="etl-compare-section">
        <h3>A. Dataset structure</h3>
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Measure</th><th className="num">Original</th><th className="num">Processed</th><th>Explanation</th></tr></thead>
            <tbody>
              <tr><td>Rows</td><td className="num">{numeric(rowsBefore)}</td><td className="num">{numeric(rowsAfter)}</td><td>No rows are removed automatically.</td></tr>
              <tr><td>Columns</td><td className="num">{numeric(report?.columnsBefore)}</td><td className="num">{numeric(report?.columnsAfter)}</td><td>No columns are removed automatically.</td></tr>
            </tbody>
          </table>
        </div>
        <div className="etl-compare-grid etl-compare-grid-tight">
          <div><strong>Added columns</strong><p>{structure?.addedColumns?.length ? structure.addedColumns.join(', ') : 'None'}</p></div>
          <div><strong>Removed columns</strong><p>{structure?.removedColumns?.length ? structure.removedColumns.join(', ') : 'None'}</p></div>
          <div><strong>Column-name changes</strong><p>{structure?.renamedColumns?.length ? structure.renamedColumns.join(', ') : 'None'}</p></div>
        </div>
        <p className="field-hint">{structure?.renamedColumnsNote ?? 'The ETL engine does not rename columns.'}</p>
        {schemaChanges.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Column</th><th>Original type</th><th>Processed type</th><th>Changed</th></tr></thead>
              <tbody>
                {schemaChanges.map((item) => (
                  <tr key={item.column ?? 'column'}>
                    <td><code className="code">{text(item.column)}</code></td>
                    <td>{text(item.before)}</td>
                    <td>{text(item.after)}</td>
                    <td><Badge tone={item.changed ? 'info' : 'neutral'}>{item.changed ? 'Changed' : 'Unchanged'}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="field-hint">No data-type information was recorded for this job.</p>
        )}
      </section>

      <section className="etl-compare-section">
        <h3>B. Missing-value analysis</h3>
        <p className="field-hint">
          Recognised markers: {(report?.missingTokens ?? missingDetail?.recognizedTokens ?? []).join(', ') || 'none recorded'}. Markers are normalised in the
          processed copy only; missing clinical values are never set to zero or imputed.
        </p>
        {report?.missingMarkerRepresentations && Object.keys(report.missingMarkerRepresentations).length ? (
          <p className="field-hint">
            Normalised representations:{' '}
            {Object.entries(report.missingMarkerRepresentations)
              .map(([token, count]) => `${token || 'empty'} (${formatNumber(count)})`)
              .join(', ')}
          </p>
        ) : null}
        {missingDetail ? (
          <>
            <div className="etl-compare-grid etl-compare-grid-tight">
              <div className="etl-compare-detail"><span>Original missing</span><strong>{numeric(missingDetail.originalTotal)} ({percentage(missingDetail.originalMissingPct)})</strong></div>
              <div className="etl-compare-detail"><span>After normalisation</span><strong>{numeric(missingDetail.afterNormalisationTotal)} ({percentage(missingDetail.afterNormalisationMissingPct)})</strong></div>
              <div className="etl-compare-detail"><span>Imputed with approval</span><strong>{numeric(missingDetail.imputedTotal)}</strong></div>
              <div className="etl-compare-detail"><span>Explicitly deleted missing</span><strong>{numeric(missingDetail.deletedMissingTotal)}</strong></div>
              <div className="etl-compare-detail"><span>Remaining missing</span><strong>{numeric(missingDetail.remainingMissing)} ({percentage(missingDetail.processedMissingPct)})</strong></div>
              <div className="etl-compare-detail"><span>Strategy</span><strong>{text(missingDetail.strategyLabel ?? missingDetail.strategy)}</strong></div>
            </div>
            <p className="field-hint">
              {numeric(missingDetail.markersStandardised)} recognised markers standardised
              {numeric(missingDetail.originalEmptyCells)} original empty cells counted separately.{' '}
              {missingDetail.approval?.obtained
                ? `Handling explicitly approved by ${text(missingDetail.approval.approvedBy)}.`
                : 'No imputation or deletion was applied.'}
            </p>
          </>
        ) : null}
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Column</th>
                <th className="num">Original missing</th>
                {missingDetail ? <th className="num">After normalisation</th> : null}
                {missingDetail ? <th className="num">Imputed</th> : null}
                {missingDetail ? <th className="num">Deleted</th> : null}
                <th className="num">Processed missing</th>
                <th className="num">Original %</th>
                <th className="num">Processed %</th>
                {missingDetail ? <th>Selected strategy</th> : null}
                <th>Change</th>
              </tr>
            </thead>
            <tbody>
              {missingColumns.map((column) => {
                const before = beforeMissing[column] ?? {};
                const after = afterMissing[column] ?? {};
                const detail = missingDetailByColumn.get(column);
                const originalMissing = detail?.originalMissing ?? before.missing ?? 0;
                const processedMissing = detail?.processedMissing ?? after.missing ?? 0;
                const delta = processedMissing - originalMissing;
                const status = delta > 0 ? 'introduced' : delta < 0 ? 'resolved' : 'unchanged';
                return (
                  <tr key={column}>
                    <td><code className="code">{column}</code></td>
                    <td className="num">{numeric(originalMissing)}</td>
                    {missingDetail ? <td className="num">{numeric(detail?.afterNormalisationMissing)}</td> : null}
                    {missingDetail ? <td className="num">{numeric(detail?.imputedCount)}</td> : null}
                    {missingDetail ? <td className="num">{numeric(detail?.deletedMissing)}</td> : null}
                    <td className="num">{numeric(processedMissing)}</td>
                    <td className="num">{percentage(detail?.originalMissingPct ?? before.missingPct)}</td>
                    <td className="num">{percentage(detail?.processedMissingPct ?? after.missingPct)}</td>
                    {missingDetail ? <td>{text(detail?.selectedStrategy ?? 'Keep Missing Values')}</td> : null}
                    <td>
                      <Badge tone={missingTone(status)}>
                        {detail?.statusLabel ?? (status === 'introduced' ? `+${delta} new` : status === 'resolved' ? `${delta} resolved` : 'Unchanged')}
                      </Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {missingDetail?.imputationLog?.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Column</th><th>Imputation</th><th>Value / basis</th>
                  <th className="num">Imputed</th><th>Approval</th><th>Execution</th>
                </tr>
              </thead>
              <tbody>
                {missingDetail.imputationLog.map((entry, index) => (
                  <tr key={`missing-log-${entry.column}-${index}`}>
                    <td><code className="code">{text(entry.column)}</code></td>
                    <td>{text(entry.method ?? entry.strategy)}</td>
                    <td>{text(entry.value)}{entry.statisticalSummary?.note ? ` — ${text(entry.statisticalSummary.note)}` : ''}</td>
                    <td className="num">{numeric(entry.imputedCount)}</td>
                    <td>{entry.approvalObtained ? 'Obtained' : 'Not required / not obtained'}</td>
                    <td>{text(entry.executionStatus)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        {missingDetail?.policy ? <p className="field-hint">{missingDetail.policy}</p> : null}
      </section>

      <section className="etl-compare-section">
        <h3>C. Duplicate analysis</h3>
        <div className="etl-compare-grid">
          <div className="etl-compare-detail"><span>Original exact duplicate rows</span><strong>{numeric(report?.originalExactDuplicateRows ?? 0)}</strong></div>
          <div className="etl-compare-detail"><span>Processed exact duplicate rows</span><strong>{numeric(report?.duplicateCount ?? report?.duplicatesDetected)}</strong></div>
          <div className="etl-compare-detail"><span>Duplicate rows removed</span><strong>{numeric(report?.duplicatesRemoved)}</strong></div>
          <div className="etl-compare-detail"><span>Removal explicitly approved</span><strong>{report?.deduplicationEnabled ? 'Yes' : 'No'}</strong></div>
        </div>
        <p className="field-hint">
          Repeated patient identifiers are counted separately and are not treated as exact duplicate records.
          {' '}{repeated.identifierColumns?.length
            ? `Identifier columns observed: ${repeated.identifierColumns.join(', ')}. Repeated identifier rows: ${numeric(repeated.totalRepeatedRows)}.`
            : 'No identifier column was detected for this job.'}
        </p>
      </section>

      <section className="etl-compare-section">
        <h3>D. Data-type and validity analysis</h3>
        <div className="etl-compare-grid">
          <div className="etl-compare-detail"><span>Rules passed</span><strong>{numeric(validity?.statusCounts?.passed)}</strong></div>
          <div className="etl-compare-detail"><span>Rules failed</span><strong>{numeric(validity?.statusCounts?.failed)}</strong></div>
          <div className="etl-compare-detail"><span>Not evaluated</span><strong>{numeric(validity?.statusCounts?.not_evaluated)}</strong></div>
        </div>
        {conversions.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Column</th><th>Validation role</th><th>Values changed</th><th>Normalisations</th></tr></thead>
              <tbody>
                {conversions.map((item, index) => (
                  <tr key={`conversion-${index}`}>
                    <td><code className="code">{text(item.sourceColumn)}</code></td>
                    <td>{text(item.targetColumn)}</td>
                    <td className="num">{numeric(item.valuesChanged)}</td>
                    <td>{Array.isArray(item.notes) ? item.notes.map((note) => text((note as Record<string, unknown>).action)).join(', ') : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="field-hint">No value normalisation was recorded for this job.</p>
        )}
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Column</th><th>Rule</th><th>Status</th></tr></thead>
            <tbody>
              {Object.entries((validity?.byColumn ?? {}) as Record<string, Record<string, unknown>>).map(([column, rule]) => (
                <tr key={`rule-${column}`}>
                  <td><code className="code">{column}</code></td>
                  <td>{text(rule.rule ?? rule.note)}</td>
                  <td><Badge tone={rule.status === 'failed' ? 'danger' : rule.status === 'passed' ? 'success' : 'neutral'}>
                    {rule.status === 'not_evaluated' ? 'Not Evaluated' : text(rule.status)}
                  </Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="field-hint">
          Validity rules come only from approved common-schema mappings. No medical range or unit is guessed;
          columns without a defensible rule are reported as Not Evaluated.
        </p>
      </section>

      <section className="etl-compare-section">
        <h3>E. Four-dimensional data quality</h3>
        <p className="field-hint">Dimensions are independent. There is no overall quality score.</p>
        <div className="etl-compare-grid">
          {DIMENSIONS.map((key) => {
            const dimension = quality[key] as EtlComparisonDimension | undefined;
            if (!dimension) return null;
            const status = dimension.status ?? (dimension.notEvaluated ? 'Not Evaluated' : undefined);
            const issues = dimension.issues ?? [];
            return (
              <Card className="etl-compare-dimension" key={key}>
                <div className="etl-compare-dimension-head">
                  <strong>{dimension.label ?? key}</strong>
                  <Badge tone={statusTone(status)}>{status ?? 'Evaluated'}</Badge>
                </div>
                <div className="etl-compare-metric">{percentage(dimension.percentage)}</div>
                <div className="etl-compare-fraction">
                  {numeric(dimension.numerator)} / {numeric(dimension.denominator)}
                </div>
                <p className="field-hint">{dimension.rule}</p>
                <p className="field-hint">Rules evaluated: {dimension.rulesEvaluated?.length ? dimension.rulesEvaluated.join(', ') : 'None recorded'}</p>
                <p className="field-hint">
                  {issues.length
                    ? `${issues.length} issue(s): ${issues.map((issue: DataQualityIssue) => text(issue.code)).join(', ')}`
                    : 'No issues identified.'}
                </p>
              </Card>
            );
          })}
        </div>
      </section>

      <section className="etl-compare-section">
        <h3>Transformation audit trail</h3>
        {history.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Timestamp</th><th>Column</th><th>Transformation</th><th>Before</th><th>After</th>
                  <th className="num">Records</th><th>Status</th><th>Approval</th>
                </tr>
              </thead>
              <tbody>
                {history.map((entry, index) => (
                  <tr key={`history-${index}`}>
                    <td>{entry.timestamp ? formatDateTime(entry.timestamp) : '—'}</td>
                    <td><code className="code">{text(entry.column)}</code></td>
                    <td>{text(entry.transformation)}</td>
                    <td>{text(entry.originalValue)}</td>
                    <td>{text(entry.processedValue)}</td>
                    <td className="num">{numeric(entry.affectedRecords)}</td>
                    <td>{text(entry.executionStatus ?? 'completed')}</td>
                    <td>
                      {entry.approvalRequired
                        ? <Badge tone={entry.approvalObtained ? 'success' : 'warning'}>Required · {entry.approvalObtained ? 'obtained' : 'not recorded'}</Badge>
                        : <Badge tone="neutral">Not required</Badge>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="field-hint">No transformations were recorded for this job.</p>
        )}
      </section>

      <section className="etl-compare-section">
        <h3>Data preservation verification</h3>
        <div className="etl-compare-grid">
          <div className="etl-compare-detail">
            <span>Original SHA-256</span>
            {checksumPreview(report?.originalChecksumSha256)}
          </div>
          <div className="etl-compare-detail">
            <span>Processed SHA-256</span>
            {checksumPreview(report?.processedChecksumSha256 ?? verification.processedChecksumSha256)}
          </div>
        </div>
        <p className="field-hint">
          The processed checksum is expected to differ: the processed file is a new governed artifact. It is recorded
          for integrity, not equality with the original.
        </p>
        <div className="etl-compare-grid etl-compare-grid-tight">
          <div><strong>Rows</strong><p>{numeric(rowsBefore)} → {numeric(rowsAfter)}</p></div>
          <div><strong>Columns</strong><p>{numeric(report?.columnsBefore)} → {numeric(report?.columnsAfter)}</p></div>
          <div><strong>Unexpected row changes</strong><p>{report?.unexpectedDropDetected ? 'Yes — review required' : 'None detected'}</p></div>
          <div><strong>Verification result</strong><p>{text(verification.passed === true ? 'Passed' : verification.passed === false ? 'Failed' : 'Not verified')}</p></div>
        </div>
        {report?.unexpectedDropDetected ? (
          <p className="etl-compare-warning">
            Unexpected row or column changes were detected even though no filtering, deletion or duplicate removal was enabled.
          </p>
        ) : null}
      </section>

      <div className="form-actions etl-compare-downloads">
        <Button variant="secondary" icon={<Download size={16} />} onClick={onDownloadProcessed} disabled={busy === 'csv'}>
          Download processed CSV
        </Button>
        <Button variant="secondary" icon={<FileText size={16} />} onClick={() => onDownloadComparison('json')} disabled={busy === 'compare-json'}>
          Download comparison JSON
        </Button>
        <Button variant="ghost" icon={<FileText size={16} />} onClick={() => onDownloadComparison('csv')} disabled={busy === 'compare-csv'}>
          Download comparison CSV
        </Button>
        <Button variant="ghost" icon={<ShieldCheck size={16} />} onClick={() => onDownloadComparison('pdf')} disabled={busy === 'compare-pdf'}>
          Download comparison PDF
        </Button>
      </div>
    </Card>
  );
};
