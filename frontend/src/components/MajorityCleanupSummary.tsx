import { Badge, InfoRow, SectionTitle } from './ui';
import { formatNumber } from '../lib/format';

export interface MajorityColumnStat {
  column: string;
  dataType: string;
  totalRows: number;
  validCount: number;
  missingCount: number;
  validPercentage: number;
  missingPercentage: number;
  decision: 'retain' | 'remove';
  reason: string;
  rowsRemoved: number;
}

export interface MajorityCleanupReport {
  policy: string;
  originalRows: number;
  originalColumns: number;
  finalRows: number;
  finalColumns: number;
  rowsRemoved: number;
  rowsRemovedByColumn: Record<string, number>;
  columns: MajorityColumnStat[];
  columnsRetained: string[];
  columnsRemoved: Array<{ column: string; reason: string }>;
  finalMissingValueCount: number;
  processingDurationSeconds: number;
  validationStatus: string;
  explanations: string[];
  stages?: Array<{ stage: string; durationSeconds: number }>;
}

export function MajorityCleanupSummary({
  report,
  compact = false,
}: {
  report: MajorityCleanupReport | null | undefined;
  compact?: boolean;
}) {
  if (!report) return null;
  const columns = Array.isArray(report.columns) ? report.columns : [];
  const explanations = Array.isArray(report.explanations) ? report.explanations : [];
  return (
    <div className="stack-sm">
      {!compact ? <SectionTitle>Missing-value cleanup (majority rule)</SectionTitle> : null}
      <div className="review-grid">
        <InfoRow label="Original rows / columns">
          {`${formatNumber(report.originalRows)} / ${formatNumber(report.originalColumns)}`}
        </InfoRow>
        <InfoRow label="Final rows / columns">
          {`${formatNumber(report.finalRows)} / ${formatNumber(report.finalColumns)}`}
        </InfoRow>
        <InfoRow label="Rows removed">{formatNumber(report.rowsRemoved)}</InfoRow>
        <InfoRow label="Columns removed">
          {formatNumber(report.columnsRemoved?.length ?? 0)}
        </InfoRow>
        <InfoRow label="Final missing values">{formatNumber(report.finalMissingValueCount)}</InfoRow>
        <InfoRow label="Cleanup duration">
          {`${Number(report.processingDurationSeconds || 0).toFixed(2)}s`}
        </InfoRow>
        <InfoRow label="Validation status">
          <Badge tone={report.validationStatus === 'passed' ? 'success' : 'danger'}>
            {report.validationStatus}
          </Badge>
        </InfoRow>
      </div>
      {!compact && columns.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Column</th>
                <th>Type</th>
                <th>Valid</th>
                <th>Missing / invalid</th>
                <th>Valid %</th>
                <th>Missing %</th>
                <th>Decision</th>
                <th>Rows removed</th>
              </tr>
            </thead>
            <tbody>
              {columns.map((item) => (
                <tr key={item.column}>
                  <td>{item.column}</td>
                  <td>{item.dataType}</td>
                  <td>{formatNumber(item.validCount)}</td>
                  <td>{formatNumber(item.missingCount)}</td>
                  <td>{Number(item.validPercentage).toFixed(2)}%</td>
                  <td>{Number(item.missingPercentage).toFixed(2)}%</td>
                  <td>
                    <Badge tone={item.decision === 'retain' ? 'success' : 'neutral'}>
                      {item.decision}
                    </Badge>
                  </td>
                  <td>{formatNumber(item.rowsRemoved)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {!compact && explanations.length ? (
        <div>
          <SectionTitle>Column-by-column explanation</SectionTitle>
          <div className="stack-sm">
            {explanations.map((line, index) => (
              <div key={index} className="muted small">{line}</div>
            ))}
          </div>
        </div>
      ) : null}
      {compact && explanations.length ? (
        <div className="stack-sm">
          {explanations.slice(0, 8).map((line, index) => (
            <div key={index} className="muted small">{line}</div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
