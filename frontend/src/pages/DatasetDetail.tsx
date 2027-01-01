import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Download, FlaskConical, Globe, KeyRound, Lock } from 'lucide-react';
import { SynthDirectGenerationModal } from '../components/SynthDirectGenerationModal';
import { AccessBadge, Alert, Badge, Button, Card, CardHeader, EmptyState, InfoRow, LoadingState, PageHeader, StatusBadge, StepNav, Tabs } from '../components/ui';
import { useDemo } from '../store/DemoStore';
import { api, type ApiDatasetPreview } from '../lib/api';
import { formatDate, formatDateTime, formatNumber } from '../lib/format';
import type { Dataset, SynthMedGeneratedEvaluationSummary, SynthMedVersionResponse } from '../types';

const getType = (d: Dataset) => (d.origin === 'Synthetic' ? 'Synthetic' : (d.versions?.length ?? 0) > 1 ? 'Processed' : 'Original');

export const DatasetDetail = () => {
  const { datasetId = '' } = useParams();
  const [searchParams] = useSearchParams();
  const justRegistered = searchParams.get('registered') === '1';
  const { datasets, requests, role, user, downloadDataset, getDatasetLineage, listSynthMedVersions, getSynthMedGeneratedEvaluation, getSynthMedQualityReport, getSynthMedPrivacyReport, getSynthMedClinicalReport, refresh } = useDemo();
  const listedDataset = datasets.find((d) => d.id === datasetId);
  const [fetchedDataset, setFetchedDataset] = useState<Dataset | null>(null);
  const [detailError, setDetailError] = useState('');
  const dataset = listedDataset ?? fetchedDataset;
  const [tab, setTab] = useState(() => searchParams.get('tab') || 'overview');
  const [directGeneration, setDirectGeneration] = useState<{ datasetId: string; label: string } | null>(null);
  const [lineage, setLineage] = useState<Record<string, unknown> | null>(null);
  const [synthVersions, setSynthVersions] = useState<SynthMedVersionResponse[]>([]);
  const [evaluation, setEvaluation] = useState<SynthMedGeneratedEvaluationSummary | null>(null);
  const [quality, setQuality] = useState<Record<string, unknown> | null>(null);
  const [privacy, setPrivacy] = useState<Record<string, unknown> | null>(null);
  const [clinical, setClinical] = useState<Record<string, unknown> | null>(null);
  const [preview, setPreview] = useState<ApiDatasetPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState('');
  const [loading, setLoading] = useState(false);
  const [lineageLoading, setLineageLoading] = useState(false);
  const lineageLoadedForRef = useRef('');
  const [visibilitySaving, setVisibilitySaving] = useState(false);
  const [visibilityError, setVisibilityError] = useState('');

  const isOwner = dataset?.ownerId ? dataset.ownerId === user.id : dataset?.owner === user.name;
  const isPublished = dataset?.visibility === 'public' || dataset?.isPublic === true;
  const approvedRequest = useMemo(() => requests.some((r) => r.datasetId === dataset?.id && r.direction === 'Outgoing' && r.status === 'Approved'), [requests, dataset?.id]);
  const hasAccess = isPublished || role === 'Administrator' || isOwner || approvedRequest;
  // Backend allows download for any user with access (owner/admin/approved/open/public); status is not required.
  const canDownload = !!dataset && hasAccess;
  const isSynthetic = dataset?.origin === 'Synthetic';
  const detailDatasetId = dataset?.id ?? '';
  const sourceGeneratedDatasetId = dataset?.sourceGeneratedDatasetId ?? '';
  const sourceDataset = datasets.find((d) => d.id === dataset?.sourceRepositoryDatasetId);

  useEffect(() => { void refresh().catch(() => undefined); }, [refresh]);
  useEffect(() => {
    if (listedDataset) {
      setFetchedDataset(null);
      setDetailError('');
      return;
    }
    let active = true;
    setFetchedDataset(null);
    setDetailError('');
    api.getDataset(datasetId)
      .then((result) => { if (active) setFetchedDataset(result); })
      .catch((caught: unknown) => {
        if (active) setDetailError(caught instanceof Error ? caught.message : 'Dataset could not be loaded.');
      });
    return () => { active = false; };
  }, [datasetId, listedDataset]);
  useEffect(() => {
    const next = searchParams.get('tab');
    if (next) setTab(next);
  }, [searchParams]);
  useEffect(() => {
    if (!isSynthetic || !sourceGeneratedDatasetId) {
      setSynthVersions([]); setEvaluation(null); setQuality(null); setPrivacy(null); setClinical(null);
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    Promise.all([
      listSynthMedVersions(sourceGeneratedDatasetId).then((v) => { if (active) setSynthVersions(v); }).catch(() => { if (active) setSynthVersions([]); }),
      getSynthMedGeneratedEvaluation(sourceGeneratedDatasetId).then((v) => { if (active) setEvaluation(v); }).catch(() => { if (active) setEvaluation(null); }),
      getSynthMedQualityReport(sourceGeneratedDatasetId).then((v) => { if (active) setQuality(v.report as Record<string, unknown>); }).catch(() => { if (active) setQuality(null); }),
      getSynthMedPrivacyReport(sourceGeneratedDatasetId).then((v) => { if (active) setPrivacy(v.report as Record<string, unknown>); }).catch(() => { if (active) setPrivacy(null); }),
      getSynthMedClinicalReport(sourceGeneratedDatasetId).then((v) => { if (active) setClinical(v.report as Record<string, unknown>); }).catch(() => { if (active) setClinical(null); }),
    ]).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [isSynthetic, sourceGeneratedDatasetId, listSynthMedVersions, getSynthMedGeneratedEvaluation, getSynthMedQualityReport, getSynthMedPrivacyReport, getSynthMedClinicalReport]);

  useEffect(() => {
    if (tab !== 'lineage' || !detailDatasetId) return;
    if (lineageLoadedForRef.current === detailDatasetId) return;
    let active = true;
    setLineage(null);
    setLineageLoading(true);
    getDatasetLineage(detailDatasetId)
      .then((result) => {
        if (!active) return;
        setLineage(result as unknown as Record<string, unknown>);
        lineageLoadedForRef.current = detailDatasetId;
      })
      .catch(() => { if (active) setLineage(null); })
      .finally(() => { if (active) setLineageLoading(false); });
    return () => { active = false; };
  }, [detailDatasetId, tab, getDatasetLineage]);

  useEffect(() => {
    if (tab !== 'preview' || !dataset || !hasAccess) return;
    let active = true;
    setPreviewLoading(true);
    setPreviewError('');
    api.getDatasetPreview(dataset.id, 10)
      .then((result) => { if (active) setPreview(result); })
      .catch((error: unknown) => {
        if (!active) return;
        setPreview(null);
        setPreviewError(error instanceof Error ? error.message : 'Preview could not be loaded.');
      })
      .finally(() => { if (active) setPreviewLoading(false); });
    return () => { active = false; };
  }, [tab, dataset?.id, hasAccess]);

  const toggleVisibility = async () => {
    if (!dataset) return;
    setVisibilitySaving(true);
    setVisibilityError('');
    try {
      await api.setDatasetVisibility(dataset.id, isPublished ? 'private' : 'public');
      await refresh();
      if (!listedDataset) {
        const updated = await api.getDataset(dataset.id);
        setFetchedDataset(updated);
      }
    } catch (caught) {
      setVisibilityError(caught instanceof Error ? caught.message : 'Visibility could not be updated.');
    } finally {
      setVisibilitySaving(false);
    }
  };

  if (!dataset) {
    return <Card><EmptyState title="Dataset unavailable" description={detailError || 'The requested dataset is unavailable.'} action={<Link to="/repository"><Button variant="secondary">Back to repository</Button></Link>} /></Card>;
  }

  const tabs = [
    { id: 'overview', label: 'Overview' },
    { id: 'schema', label: 'Schema' },
    { id: 'preview', label: 'Data Preview' },
    { id: 'versions', label: 'Versions' },
    { id: 'lineage', label: 'Lineage' },
    { id: 'validation', label: 'Validation' },
    { id: 'synthetic', label: 'Synthetic Evaluations' },
  ];

  return (
    <>
      <PageHeader
        eyebrow="Dataset detail"
        title={dataset.title}
        description={dataset.description}
        actions={<><Link to="/repository"><Button variant="secondary" icon={<ArrowLeft size={16} />}>Repository</Button></Link><Button icon={<FlaskConical size={16} />} data-testid={`dataset-generate-${dataset.id}`} disabled={Boolean(directGeneration)} onClick={() => setDirectGeneration({ datasetId: dataset.id, label: dataset.title })}>Generate Synthetic Data</Button>{isOwner ? <Button variant="secondary" disabled={visibilitySaving} icon={isPublished ? <Lock size={16} /> : <Globe size={16} />} onClick={() => { void toggleVisibility(); }} data-testid="dataset-visibility-toggle">{visibilitySaving ? 'Saving...' : (isPublished ? 'Make private' : 'Make public')}</Button> : null}{canDownload ? <Button icon={<Download size={16} />} onClick={() => void downloadDataset(dataset)}>Download</Button> : null}</>}
      />
      {isSynthetic && dataset?.sourceGeneratedDatasetId ? (
        <Alert
          tone="success"
          title={justRegistered ? 'Dataset added to repository' : 'Registered synthetic dataset'}
          data-testid="dataset-registration-banner"
        >
          This synthetic dataset was registered from the stored generation output with provenance preserved.
        </Alert>
      ) : null}
      <div className="detail-badges">
        <Badge tone={isSynthetic ? 'purple' : 'neutral'}>{getType(dataset)}</Badge>
        <StatusBadge status={dataset.status} />
        <AccessBadge access={dataset.access} />
        <Badge tone={isPublished ? 'success' : 'warning'} data-testid="dataset-visibility-badge"><span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>{isPublished ? <Globe size={11} /> : <Lock size={11} />}{isPublished ? 'Public' : 'Private'}</span></Badge>
        <Badge tone="neutral">{dataset.format}</Badge>
        {dataset.domain ? <Badge tone="purple">{dataset.domain}</Badge> : null}
      </div>

      {visibilityError ? <Alert tone="danger" title="Visibility update failed">{visibilityError}</Alert> : null}
      {!isPublished ? (
        <div style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          borderRadius: '12px',
          background: hasAccess ? 'rgba(64, 86, 107, 0.06)' : 'rgba(184, 135, 66, 0.08)',
          border: `1px solid ${hasAccess ? 'var(--primary)' : 'var(--amber)'}`,
          margin: '12px 0 16px'
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Lock size={18} style={{ color: hasAccess ? 'var(--primary)' : 'var(--amber)' }} />
            <div>
              <strong style={{ fontSize: 13 }}>Private Repository</strong>
              <p style={{ margin: 0, fontSize: 12, color: 'var(--text-2)' }}>
                {isOwner
                  ? 'Owned by you. Accessible only by you and collaborators you approve via access requests.'
                  : hasAccess
                  ? 'Access permitted. You have approved access to view and download this repository.'
                  : `Accessible only by the repository owner (${dataset.owner}) and approved users.`}
              </p>
            </div>
          </div>
          {!hasAccess ? (
            <Link to="/access-requests">
              <Button size="sm" icon={<KeyRound size={14} />}>Request Access</Button>
            </Link>
          ) : null}
        </div>
      ) : null}

      <Tabs tabs={tabs} active={tab} onChange={setTab} />
      <StepNav
        steps={tabs}
        active={tab}
        onChange={setTab}
        ariaLabel="Dataset detail step navigation"
        backTestId="dataset-detail-step-back"
      />

      {tab === 'overview' ? (
        <div className="grid-2">
          <Card>
            <CardHeader title="Overview" subtitle="Dataset metadata and status" />
            <div className="info-list">
              <InfoRow label="Dataset name">{dataset.title}</InfoRow>
              <InfoRow label="Type">{getType(dataset)}</InfoRow>
              <InfoRow label="Disease/category">{dataset.domain}</InfoRow>
              <InfoRow label="Records">{formatNumber(dataset.records)}</InfoRow>
              <InfoRow label="Columns">{formatNumber(dataset.columns)}</InfoRow>
              <InfoRow label="Format">{dataset.format}</InfoRow>
              <InfoRow label="Date added">{formatDate(dataset.createdAt || dataset.updatedAt)}</InfoRow>
              <InfoRow label="Owner">{dataset.owner}</InfoRow>
              <InfoRow label="Visibility">{isPublished ? 'Public (Anyone can preview and download this dataset)' : 'Private (Only you can view and download this dataset)'}</InfoRow>
              <InfoRow label="Status">{dataset.status}</InfoRow>
              <InfoRow label="Description">{dataset.description || '—'}</InfoRow>
            </div>
          </Card>
          <Card>
            <CardHeader title={isSynthetic ? 'Provenance' : 'Dataset context'} subtitle={isSynthetic ? 'Synthetic dataset origin and generation trace' : 'Repository metadata'} />
            <div className="info-list">
              {isSynthetic ? (
                <>
                  <InfoRow label="Source dataset">{sourceDataset ? <Link to={`/datasets/${sourceDataset.id}`} className="inline-link">{sourceDataset.title}</Link> : dataset.sourceRepositoryDatasetId || '—'}</InfoRow>
                  <InfoRow label="Generation job ID"><code className="code small">{dataset.generationJobId || '—'}</code></InfoRow>
                  <InfoRow label="Model">{dataset.generationModel || '—'}</InfoRow>
                  <InfoRow label="Timestamp">{formatDateTime(dataset.createdAt)}</InfoRow>
                  <InfoRow label="Generated dataset ID"><code className="code small">{dataset.sourceGeneratedDatasetId || '—'}</code></InfoRow>
                </>
              ) : (
                <>
                  <InfoRow label="Version">{dataset.version}</InfoRow>
                  <InfoRow label="Study design">{dataset.studyDesign || '—'}</InfoRow>

                  <InfoRow label="License">{dataset.license || '—'}</InfoRow>
                </>
              )}
            </div>
          </Card>
        </div>
      ) : null}

      {tab === 'schema' ? (
        <Card>
          <CardHeader title="Schema" subtitle="Schema metadata available from repository records" />
          {loading ? <LoadingState label="Loading schema..." /> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Field</th><th>Value</th></tr></thead>
                <tbody>
                  <tr><td>Columns</td><td>{formatNumber(dataset.columns)}</td></tr>
                  <tr><td>Label column</td><td>{dataset.labelColumn || '—'}</td></tr>
                  <tr><td>Format</td><td>{dataset.format}</td></tr>
                  <tr><td>Data dictionary</td><td>{dataset.dataDictionaryAvailable ? 'Available' : 'Not supplied'}</td></tr>
                  <tr><td>Intended tasks</td><td>{dataset.intendedTasks?.join(', ') || '—'}</td></tr>
                </tbody>
              </table>
            </div>
          )}
          {!dataset.dataDictionaryAvailable ? <p className="muted small" style={{ marginTop: 12 }}>Column-level schema is not exposed by the current repository API for this dataset.</p> : null}
        </Card>
      ) : null}

      {tab === 'preview' ? (
        <Card>
          <CardHeader
            title="Data Preview"
            subtitle="Read-only preview of the current processed dataset version"
            action={preview ? <Badge tone={preview.kind === 'Processed' ? 'success' : 'neutral'}>{preview.kind} · {preview.versionLabel}</Badge> : undefined}
          />
          {!hasAccess ? (
            <EmptyState title="Access required" description="Request access to preview rows from this dataset." />
          ) : previewLoading ? (
            <LoadingState label="Loading preview..." />
          ) : previewError ? (
            <EmptyState title="Preview unavailable" description={previewError} />
          ) : preview && preview.rows.length ? (
            <>
              <div className="job-facts">
                <div><span>Rows returned</span><strong>{formatNumber(preview.rows.length)}</strong></div>
                <div><span>Total rows</span><strong>{formatNumber(preview.totalRows)}</strong></div>
                <div><span>Columns</span><strong>{formatNumber(preview.totalColumns)}</strong></div>
                <div><span>Verification</span><strong>{preview.verification?.passed === true ? 'Passed' : 'Pending'}</strong></div>
              </div>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr>{preview.columns.map((column) => <th key={column}><code className="code">{column}</code></th>)}</tr></thead>
                  <tbody>
                    {preview.rows.map((row, index) => (
                      <tr key={index}>{preview.columns.map((column) => <td key={column}>{row[column] == null || row[column] === '' ? '—' : String(row[column])}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="field-hint">
                {preview.truncated ? 'Showing the first 10 rows. ' : ''}Preview values come from the staged processed output, not the original upload.
              </p>
            </>
          ) : (
            <EmptyState title="No preview rows" description="This dataset version has no rows to display." />
          )}
        </Card>
      ) : null}

      {tab === 'versions' ? (
        <Card>
          <CardHeader title="Versions" subtitle="Version history and provenance" />
          {isSynthetic ? (
            synthVersions.length === 0 ? <EmptyState title="No synthetic versions" description="No version records were returned for this generated dataset." /> : (
              <div className="table-wrap"><table className="table"><thead><tr><th>Version</th><th>Created</th><th>Records</th><th>Columns</th><th>Note</th></tr></thead><tbody>{synthVersions.map((v) => <tr key={v.id}><td>{v.versionLabel || v.id.slice(0, 8)}</td><td className="muted small">{formatDateTime(v.createdAt)}</td><td className="num">{formatNumber(v.recordCount)}</td><td className="num">{formatNumber(v.columnCount)}</td><td className="muted">{typeof v.metadata?.note === 'string' ? v.metadata.note : '—'}</td></tr>)}</tbody></table></div>
            )
          ) : dataset.versions?.length ? (
            <div className="table-wrap"><table className="table"><thead><tr><th>Version</th><th>Date</th><th>Records</th><th>Status</th><th>Note</th></tr></thead><tbody>{dataset.versions.map((v) => <tr key={v.version}><td>{v.version}</td><td className="muted small">{formatDate(v.date)}</td><td className="num">{formatNumber(v.records)}</td><td><Badge tone={v.status === 'Current' ? 'success' : 'neutral'}>{v.status}</Badge></td><td className="muted">{v.note}</td></tr>)}</tbody></table></div>
          ) : <EmptyState title="No versions" description="No version history is available for this dataset." />}
        </Card>
      ) : null}

      {tab === 'lineage' ? (
        <Card>
          <CardHeader title="Lineage" subtitle="Available provenance and lineage data" />
          {lineageLoading ? <LoadingState label="Loading lineage..." /> : lineage ? (
            <pre className="code-block">{JSON.stringify(lineage, null, 2)}</pre>
          ) : (
            <EmptyState title="No lineage data" description={isSynthetic ? 'Synthetic provenance is shown in Overview. Detailed lineage was not returned by the API.' : 'Lineage data is not available for this dataset.'} />
          )}
        </Card>
      ) : null}

      {tab === 'validation' ? (
        <Card>
          <CardHeader title="Validation" subtitle="Available validation metadata" />
          <div className="info-list">
            <InfoRow label="Missing rate">{dataset.missingRate != null ? `${dataset.missingRate}%` : '—'}</InfoRow>
            <InfoRow label="Duplicate rate">{dataset.duplicateRate != null ? `${dataset.duplicateRate}%` : '—'}</InfoRow>
          </div>
          {isSynthetic && dataset.sourceGeneratedDatasetId ? <Alert tone="info" title="Synthetic validation">Detailed synthetic quality, privacy, and clinical reports are available in the Synthetic Evaluations tab.</Alert> : null}
        </Card>
      ) : null}

      {tab === 'synthetic' ? (
        isSynthetic ? (
          <div className="stack">
            <Card>
              <CardHeader title="Synthetic Evaluations" subtitle="Real evaluation reports when available" action={dataset.sourceGeneratedDatasetId ? <Link to={`/synthmed/generated/${dataset.sourceGeneratedDatasetId}`} className="inline-link">Open generated detail</Link> : undefined} />
              <div className="info-list">
                <InfoRow label="Source dataset">{sourceDataset?.title || dataset.sourceRepositoryDatasetId || '—'}</InfoRow>
                <InfoRow label="Generation job">{dataset.generationJobId || '—'}</InfoRow>
                <InfoRow label="Model">{dataset.generationModel || '—'}</InfoRow>
                <InfoRow label="Generated dataset ID">{dataset.sourceGeneratedDatasetId || '—'}</InfoRow>
              </div>
            </Card>
            <Card><CardHeader title="Quality evaluation" /><pre className="code-block">{JSON.stringify(quality ?? evaluation?.quality ?? { message: 'No quality evaluation available.' }, null, 2)}</pre></Card>
            <Card><CardHeader title="Privacy evaluation" /><pre className="code-block">{JSON.stringify(privacy ?? evaluation?.privacy ?? { message: 'No privacy evaluation available.' }, null, 2)}</pre></Card>
            <Card><CardHeader title="Clinical validation" /><pre className="code-block">{JSON.stringify(clinical ?? { message: 'No clinical validation report available.' }, null, 2)}</pre></Card>
          </div>
        ) : (
          <Card>
            <CardHeader title="Synthetic Evaluations" subtitle="Synthetic reports for this dataset" />
            <EmptyState title="No synthetic evaluations" description="This repository dataset is not synthetic. Synthetic quality, privacy and clinical reports appear here for synthetic datasets." />
          </Card>
        )
      ) : null}
      {directGeneration ? (
        <SynthDirectGenerationModal
          key={directGeneration.datasetId}
          datasetId={directGeneration.datasetId}
          datasetLabel={directGeneration.label}
          onClose={() => setDirectGeneration(null)}
        />
      ) : null}
    </>
  );
};
