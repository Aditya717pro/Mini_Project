import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  ArrowRight,
  CheckCircle2,
  Database,
  UploadCloud,
  Wand2,
  Workflow,
} from 'lucide-react';
import { Button, Card, CardHeader, StatCard } from '../components/ui';
import { useDemo } from '../store/DemoStore';
import { domains } from '../data/mockData';
import { formatNumber } from '../lib/format';
import type { EtlJob } from '../types';

const PRIMARY_OPTIONS = [
  {
    testId: 'home-synthetic-card',
    to: '/synthmed',
    icon: Wand2,
    title: 'SYNTHETIC',
    description: 'Generate synthetic medical datasets from new datasets or existing repository datasets.',
    foot: 'Open SynthMed workspace',
  },
  {
    testId: 'home-upload-card',
    to: '/upload',
    icon: UploadCloud,
    title: 'UPLOAD TO REPOSITORY',
    description: 'Upload, extract, transform, validate and store datasets in My Repository.',
    foot: 'Start governed ingestion',
  },
  {
    testId: 'home-etl-process-card',
    to: '/etl-process',
    icon: Workflow,
    title: 'ETL PROCESS',
    description: 'Clean, validate and process your dataset with our ETL pipeline.',
    foot: 'Open ETL Process workspace',
  },
] as const;

const tooltipStyle = {
  borderRadius: 10,
  border: '1px solid var(--border)',
  background: 'var(--surface-2)',
  color: 'var(--text)',
  fontSize: 12,
  boxShadow: 'var(--shadow)',
};

const CHART_PALETTE = ['#40566B', '#78958A', '#527A9B', '#B9C9BE', '#477B62'];

export const Dashboard = () => {
  const { datasets, jobs, getJobDetails } = useDemo();
  const [searchParams] = useSearchParams();
  const [uploadedJobDetail, setUploadedJobDetail] = useState<EtlJob | null>(null);
  const showUploadAcknowledgement = searchParams.get('uploaded') === '1';
  const uploadedDatasetId = searchParams.get('datasetId') || '';
  const uploadedJobId = searchParams.get('jobId') || '';
  const uploadedDataset = datasets.find((dataset) => dataset.id === uploadedDatasetId);
  const uploadedJob = uploadedJobDetail ?? jobs.find((job) => job.id === uploadedJobId);
  const uploadedQuality = uploadedJobDetail?.etlQualityReport ?? uploadedJobDetail?.transformationSummary?.etlQualityReport;
  const uploadedDuplicates = uploadedQuality?.duplicatesDetected ?? uploadedQuality?.duplicateCount ?? uploadedJobDetail?.transformationSummary?.duplicates;
  const uploadedDuplicatesRemoved = uploadedQuality?.duplicatesRemoved ?? uploadedJobDetail?.transformationSummary?.duplicatesRemoved ?? 0;

  useEffect(() => {
    if (!showUploadAcknowledgement || !uploadedJobId) {
      setUploadedJobDetail(null);
      return;
    }
    let active = true;
    void getJobDetails(uploadedJobId)
      .then((job) => {
        if (active) setUploadedJobDetail(job);
      })
      .catch(() => {
        if (active) setUploadedJobDetail(null);
      });
    return () => {
      active = false;
    };
  }, [getJobDetails, showUploadAcknowledgement, uploadedJobId]);

  const available = datasets.filter((dataset) => dataset.status === 'Available');
  const monthlyData = useMemo(() => {
    return Array.from({ length: 12 }, (_, index) => {
      const point = new Date();
      point.setDate(1);
      point.setMonth(point.getMonth() - (11 - index));
      const key = `${point.getFullYear()}-${String(point.getMonth() + 1).padStart(2, '0')}`;
      return {
        month: point.toLocaleDateString('en-GB', { month: 'short' }),
        uploads: datasets.filter((dataset) => dataset.createdAt?.slice(0, 7) === key).length,
        published: datasets.filter(
          (dataset) => dataset.status === 'Available' && dataset.updatedAt?.slice(0, 7) === key,
        ).length,
      };
    });
  }, [datasets]);

  const domainData = useMemo(() => {
    return domains.map((domain) => ({
      name: domain,
      count: datasets.filter((dataset) => dataset.domain === domain).length,
    }));
  }, [datasets]);

  return (
    <div className="dashboard-page" style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: 24 }}>
      <section className="hero-section" data-testid="home-hero" style={{ width: '100%' }}>
        <div className="hero-eyebrow">MedDataHub · SynthMed</div>
        <h1 className="hero-title">What would you like to do?</h1>
        <p className="hero-subtitle">
          Generate governed synthetic cohorts, clean and validate datasets with ETL Process, or upload to My Repository.
        </p>
        <div className="hero-actions" data-testid="home-primary-options">
          {PRIMARY_OPTIONS.map((option) => {
            const Icon = option.icon;
            return (
              <Link key={option.testId} to={option.to} className="action-card" data-testid={option.testId}>
                <span className="action-icon"><Icon size={20} /></span>
                <h3>{option.title}</h3>
                <p>{option.description}</p>
                <span className="action-card-foot">{option.foot} <ArrowRight size={14} /></span>
              </Link>
            );
          })}
        </div>
      </section>

      {showUploadAcknowledgement ? (
        <Card className="success-panel" data-testid="home-upload-acknowledgement">
          <div className="success-icon"><CheckCircle2 size={26} /></div>
          <div>
            <h2>Dataset uploaded successfully</h2>
            <p>
              {uploadedDataset?.title || 'Your dataset'} completed the real ETL pipeline and is now in My Repository,
              awaiting governance review. Dataset <strong>{uploadedDatasetId}</strong> · ETL job{' '}
              <strong>{uploadedJobId}</strong>.
            </p>
            {uploadedJob ? (
              <p className="muted small">
                Final ETL summary: {formatNumber(uploadedJob.rowsIn)} rows in → {formatNumber(uploadedJob.rowsOut)} rows out ·{' '}
                {uploadedDuplicates == null ? '-' : formatNumber(uploadedDuplicates)} exact duplicates detected,{' '}
                {formatNumber(uploadedDuplicatesRemoved)} removed ·{' '}
                {uploadedQuality?.verificationPassed ? 'post-load verification passed' : 'verification pending'}.
              </p>
            ) : null}
            <div className="success-actions">
              <Link to={`/datasets/${uploadedDatasetId}`}>
                <Button icon={<ArrowRight size={16} />}>View uploaded dataset</Button>
              </Link>
              <Link to={`/etl?job=${encodeURIComponent(uploadedJobId)}`}>
                <Button variant="secondary">View final ETL summary</Button>
              </Link>
            </div>
          </div>
        </Card>
      ) : null}

      <div className="stats-grid" style={{ width: '100%' }}>
        <Link to="/repository" className="stat-card-link" aria-label="View available datasets in My Repository">
          <StatCard
            label="Available Datasets"
            value={available.length}
            hint="Ready for research use"
            icon={<Database size={20} />}
            tone="info"
          />
        </Link>
      </div>

      {/* Graphs & Plots row 1: Domain distribution + Monthly trend */}
      <div className="grid-2" style={{ width: '100%' }}>
        <Card>
          <CardHeader
            title="Disease & clinical category coverage"
            subtitle="Distribution of datasets by clinical domain"
            action={<Link to="/repository" className="inline-link">All datasets <ArrowRight size={13} /></Link>}
          />
          <div className="chart-box" style={{ height: 260, width: '100%' }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={domainData} margin={{ top: 12, right: 16, left: -16, bottom: 28 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 11, fill: 'var(--text-2)' }}
                  angle={-15}
                  textAnchor="end"
                  interval={0}
                  axisLine={{ stroke: 'var(--border)' }}
                  tickLine={false}
                />
                <YAxis
                  allowDecimals={false}
                  tick={{ fontSize: 11, fill: 'var(--text-2)' }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip contentStyle={tooltipStyle} />
                <Bar dataKey="count" name="Datasets" radius={[6, 6, 0, 0]}>
                  {domainData.map((entry, index) => (
                    <Cell key={entry.name} fill={CHART_PALETTE[index % CHART_PALETTE.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card>
          <CardHeader
            title="Repository ingestion & activity"
            subtitle="Dataset intake and publication velocity over 12 months"
          />
          <div className="chart-box" style={{ height: 260, width: '100%' }}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={monthlyData} margin={{ top: 12, right: 16, left: -16, bottom: 8 }}>
                <defs>
                  <linearGradient id="areaFillUploads" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#40566B" stopOpacity={0.22} />
                    <stop offset="95%" stopColor="#40566B" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="areaFillPublished" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#78958A" stopOpacity={0.18} />
                    <stop offset="95%" stopColor="#78958A" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                <XAxis dataKey="month" tick={{ fontSize: 11, fill: 'var(--text-2)' }} axisLine={{ stroke: 'var(--border)' }} tickLine={false} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--text-2)' }} axisLine={false} tickLine={false} />
                <Tooltip contentStyle={tooltipStyle} />
                <Area type="monotone" dataKey="uploads" name="Uploads" stroke="#40566B" strokeWidth={2.5} fill="url(#areaFillUploads)" />
                <Area type="monotone" dataKey="published" name="Published" stroke="#78958A" strokeWidth={2} fill="url(#areaFillPublished)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>
    </div>
  );
};
