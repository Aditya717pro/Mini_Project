import type {
  AccessLevel,
  AccessRequest,
  CurrentUser,
  Dataset,
  DatasetDeleteResponse,
  DatasetLineageResponse,
  DatasetVersionComparison,
  DatasetVersionRecord,
  DatasetVersionsResponse,
  Domain,
  EtlComparisonFormat,
  EtlJob,
  EtlJobListItem,
  EtlProcessJob,
  EtlProcessListResponse,
  EtlProcessOptions,
  EtlProcessPreview,
  EtlProcessReport,
  EtlProcessStatus,
  PublicDatasetPage,
  PublicUserProfile,
  FileFormat,
  FollowStatus,
  MappingDecisionInput,
  MissingValueConfig,
  MissingValuePreview,
  MissingValueWorkflow,
  PasswordResetChannel,
  PasswordResetRequestResult,
  Role,
  SynthMedComparisonCreatePayload,
  SynthMedComparisonDetail,
  SynthMedClinicalReferencesResponse,
  SynthMedClinicalRule,
  SynthMedClinicalVariable,
  SynthMedComparisonListItem,
  SynthMedConditionValidationRequest,
  SynthMedConditionValidationResponse,
  SynthMedDatasetColumns,
  SynthMedDatasetLineageResponse,
  SynthMedDownloads,
  SynthMedEvaluationReport,
  SynthMedConfigSnapshot,
  SynthMedExperimentCreatePayload,
  SynthMedExperimentHistory,
  SynthMedExperimentReusePayload,
  SynthMedExperimentResponse,
  SynthMedExperimentReport,
  SynthMedExportResponse,
  SynthMedGeneratedDataset,
  SynthMedGeneratedDatasetDeleteResponse,
  SynthMedGeneratedDatasetDetail,
  SynthMedGeneratedDatasetRegisterPayload,
  SynthMedGeneratedEvaluationSummary,
  SynthMedGeneratedPreview,
  SynthMedGenerationAnalysis,
  SynthMedGenerationJob,
  SynthMedGenerationProfile,
  SynthMedGenerationStartPayload,
  SynthMedMedicalProfileResponse,
  SynthMedModelName,
  SynthMedModelsResponse,
  SynthMedReferenceOverride,
  SynthMedRegisterResponse,
  SynthMedSourceClinicalValidationResponse,
  SynthMedSourceDataset,
  SynthMedUtilityEvaluation,
  SynthMedUtilityEvaluationCreatePayload,
  SynthMedVersionComparison,
  SynthMedVersionResponse,
  UserListPage,
  UserSearchPage,
} from '../types';
import { describeNetworkFailure } from './uploadReliability.js';

const RAW_BASE = (import.meta.env?.VITE_API_BASE_URL ?? '/api/v1')
  .trim()
  .replace(/\/+$/, '')
  .replace(/^http:\/\/localhost(?=:|\/|$)/i, 'http://127.0.0.1');
const API_ROOT =
  RAW_BASE === ''
    ? '/api/v1'
    : RAW_BASE.endsWith('/api/v1')
      ? RAW_BASE
      : `${RAW_BASE}/api/v1`;
const TOKEN_KEY = 'meddatahub.access_token';
export const AUTH_NOTICE_KEY = 'meddatahub.authNotice';

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export const tokenStore = {
  get: () => window.localStorage.getItem(TOKEN_KEY),
  set: (token: string) => window.localStorage.setItem(TOKEN_KEY, token),
  clear: () => window.localStorage.removeItem(TOKEN_KEY),
};

const errorDetail = async (response: Response): Promise<string> => {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === 'string') return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((item) => (typeof item === 'object' && item && 'msg' in item ? String(item.msg) : String(item)))
        .join('; ');
    }
  } catch {
    return response.statusText || 'Request failed';
  }
  return response.statusText || 'Request failed';
};

const detailFromText = (text: string, fallback: string): string => {
  try {
    const body = JSON.parse(text) as { detail?: unknown };
    if (typeof body.detail === 'string') return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((item) => (typeof item === 'object' && item && 'msg' in item ? String(item.msg) : String(item)))
        .join('; ');
    }
  } catch {
    return fallback || 'Request failed';
  }
  return fallback || 'Request failed';
};

const shouldRetryRequest = (path: string, options: RequestInit, error: unknown): boolean => {
  if (!(error instanceof ApiError)) return false;
  const method = (options.method ?? 'GET').toUpperCase();
  const safe = method === 'GET' || method === 'HEAD' || method === 'OPTIONS' || (method === 'POST' && path === '/auth/login');
  if (!safe) return false;
  if (error.status === 0) return true;
  return [502, 503, 504].includes(error.status);
};

const request = async <T>(path: string, options: RequestInit = {}): Promise<T> => {
  const headers = new Headers(options.headers);
  const token = tokenStore.get();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const attempt = async (): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(`${API_ROOT}${path}`, { ...options, headers });
    } catch (error) {
      throw new ApiError(0, describeNetworkFailure(error, `${API_ROOT}${path}`));
    }
    if (!response.ok) {
      const message = await errorDetail(response);
      if (response.status === 401) {
        tokenStore.clear();
        window.dispatchEvent(new Event('meddatahub:unauthorized'));
      }
      throw new ApiError(response.status, message);
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  };

  let lastError: unknown;
  for (let attemptIndex = 0; attemptIndex < 3; attemptIndex += 1) {
    try {
      return await attempt();
    } catch (error) {
      lastError = error;
      if (attemptIndex < 2 && shouldRetryRequest(path, options, error)) {
        await new Promise((resolve) => window.setTimeout(resolve, 800 * (attemptIndex + 1)));
        continue;
      }
      throw error;
    }
  }
  throw lastError instanceof Error ? lastError : new Error('Request failed');
};

export interface UploadTransferStats {
  loadedBytes: number;
  totalBytes: number;
  bytesPerSecond: number | null;
  etaSeconds: number | null;
}

const uploadWithProgress = <T>(
  path: string,
  form: FormData,
  onProgress: (percent: number) => void,
  onTransfer?: (stats: UploadTransferStats) => void,
  signal?: AbortSignal,
): Promise<T> =>
  new Promise<T>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiError(0, 'Upload was cancelled before it started.'));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_ROOT}${path}`);
    // Stay below the 10-minute Vite dev proxy timeout so clients receive a
    // clear error instead of a half-open connection.
    xhr.timeout = 9 * 60 * 1000;
    const onAbort = () => xhr.abort();
    signal?.addEventListener('abort', onAbort, { once: true });
    const cleanup = () => signal?.removeEventListener('abort', onAbort);
    const token = tokenStore.get();
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    const startedAt = performance.now();
    let lastTime = startedAt;
    let lastLoaded = 0;
    let lastTotal = 0;
    let smoothedBps: number | null = null;
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      lastTotal = event.total;
      const now = performance.now();
      const elapsed = Math.max((now - lastTime) / 1000, 0.001);
      const deltaBytes = Math.max(event.loaded - lastLoaded, 0);
      if (deltaBytes > 0) {
        const instantBps = deltaBytes / elapsed;
        smoothedBps = smoothedBps === null ? instantBps : smoothedBps * 0.65 + instantBps * 0.35;
        lastTime = now;
        lastLoaded = event.loaded;
      }
      const remaining = Math.max(event.total - event.loaded, 0);
      const adequateSample = event.loaded >= Math.min(1024 * 1024, event.total * 0.05);
      onProgress(Math.round((event.loaded / event.total) * 100));
      onTransfer?.({
        loadedBytes: event.loaded,
        totalBytes: event.total,
        bytesPerSecond: smoothedBps,
        etaSeconds:
          adequateSample && smoothedBps && smoothedBps > 0 ? remaining / smoothedBps : null,
      });
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(100);
        onTransfer?.({
          loadedBytes: lastTotal,
          totalBytes: lastTotal,
          bytesPerSecond: smoothedBps,
          etaSeconds: null,
        });
        cleanup();
        try {
          resolve(JSON.parse(xhr.responseText) as T);
        } catch (error) {
          reject(error);
        }
        return;
      }
      if (xhr.status === 401) {
        tokenStore.clear();
        window.dispatchEvent(new Event('meddatahub:unauthorized'));
      }
      cleanup();
      reject(new ApiError(xhr.status, detailFromText(xhr.responseText, xhr.statusText)));
    };
    xhr.onerror = () => {
      cleanup();
      reject(
        new ApiError(
          0,
          describeNetworkFailure(
            new Error(xhr.statusText || 'Network request failed'),
            `${API_ROOT}${path}`,
          ),
        ),
      );
    };
    xhr.ontimeout = () => {
      cleanup();
      reject(new ApiError(0, `Upload timed out while waiting for ${API_ROOT}${path}.`));
    };
    xhr.onabort = () => {
      cleanup();
      reject(new ApiError(0, `Upload was interrupted before ${API_ROOT}${path} responded.`));
    };
    xhr.send(form);
  });

const downloadBlob = async (path: string, filename: string): Promise<void> => {
  const token = tokenStore.get();
  let response: Response;
  try {
    response = await fetch(`${API_ROOT}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    });
  } catch (error) {
    throw new ApiError(0, describeNetworkFailure(error, `${API_ROOT}${path}`));
  }
  if (!response.ok) {
    const message = await errorDetail(response);
    if (response.status === 401) {
      tokenStore.clear();
      window.dispatchEvent(new Event('meddatahub:unauthorized'));
    }
    throw new ApiError(response.status, message);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
};

interface ApiUser {
  id: string;
  email: string;
  phone_number: string | null;
  public_user_id: string;
  full_name: string;
  bio?: string;
  role: Role;
  organisation: string;
  title: string;
  is_active: boolean;
}

interface ApiTokenResponse {
  access_token: string;
  expires_in: number;
  user: ApiUser;
}

interface ApiDataset {
  id: string;
  title: string;
  description: string;
  domain: string;
  access: AccessLevel;
  status: Dataset['status'];
  visibility?: 'public' | 'private';
  isPublic?: boolean;
  owner: string;
  ownerId?: string;
  ownerOrganisation: string;
  format: FileFormat;
  records: number;
  columns: number;
  sizeMb: number;
  createdAt: string;
  updatedAt: string;
  version: string;
  tags: string[];
  ageRange: string;
  geography: string[];
  ethicsApproved: boolean;
  license: string;
  studyDesign: string;
  collectionPeriod: string;
  dataDictionaryAvailable: boolean;
  consentScope: string;
  checksum: string;
  missingRate: number;
  duplicateRate: number;
  intendedTasks: string[];
  labelColumn: string | null;
  versions: Dataset['versions'];
  origin?: Dataset['origin'];
  sourceGeneratedDatasetId?: string | null;
  sourceRepositoryDatasetId?: string | null;
  generationJobId?: string | null;
  generationModel?: string | null;
  provenance?: Record<string, unknown> | null;
}

export interface ApiDatasetPreview {
  datasetId: string;
  versionId: string;
  versionLabel: string;
  kind: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  totalRows: number;
  totalColumns: number;
  truncated: boolean;
  etlQualityReport: Record<string, unknown>;
  verification: Record<string, unknown>;
}

interface ApiUploadResponse {
  dataset: ApiDataset;
  jobId: string;
  message: string;
}

export interface SynthMedUploadPayload {
  file: File;
  datasetName: string;
  description: string;
}

export interface SynthMedSourceClinicalValidationPayload {
  sourceDatasetId: string;
  generationProfile: SynthMedGenerationProfile;
  clinicalVariables: SynthMedClinicalVariable[];
  referenceOverrides: SynthMedReferenceOverride[];
  diseaseRules: SynthMedClinicalRule[];
  approvedOutputColumns?: string[];
  enforceStrictSchema?: boolean;
}

export interface UploadPayload {
  file?: File;
  format?: FileFormat;
  generatedDatasetId?: string;
  title: string;
  description: string;
  domain: string;
  access: AccessLevel;
  visibility: 'public' | 'private';
  tags: string[];
  ageRange: string;
  studyDesign: string;
  license: string;
  labelColumn: string | null;
  researchTask: string;
  medicalOnly?: boolean;
  removeDuplicates?: boolean;
  deduplicateColumns?: string[];
  dropEmptyColumns?: boolean;
}

export interface EtlProcessPublishPayload {
  title: string;
  description: string;
  domain: string;
  access: string;
  visibility: 'public' | 'private';
  tags?: string[];
  ageRange?: string;
  studyDesign?: string;
  license?: string;
}

export const toCurrentUser = (user: ApiUser): CurrentUser => ({
  id: user.id,
  name: user.full_name,
  email: user.email,
  phone: user.phone_number,
  publicUserId: user.public_user_id,
  bio: user.bio || '',
  role: user.role,
  organisation: user.organisation,
  title: user.title,
});

const toDataset = (dataset: ApiDataset): Dataset => ({
  ...dataset,
  domain: dataset.domain as Domain,
  ownerId: dataset.ownerId ?? dataset.owner,
  visibility: dataset.visibility ?? (dataset.isPublic ? 'public' : 'private'),
  isPublic: Boolean(dataset.isPublic ?? dataset.visibility === 'public'),
  versions: [...(dataset.versions ?? [])].sort((a, b) => b.version.localeCompare(a.version)),
});

export const api = {
  login: async (email: string, password: string): Promise<CurrentUser> => {
    const response = await request<ApiTokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    tokenStore.set(response.access_token);
    return toCurrentUser(response.user);
  },

  register: async (input: {
    email: string;
    password: string;
    fullName: string;
    phoneNumber?: string;
    bio?: string;
    organisation: string;
    title: string;
  }): Promise<CurrentUser> => {
    await request<ApiUser>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        email: input.email,
        password: input.password,
        full_name: input.fullName,
        phone_number: input.phoneNumber?.trim() || null,
        bio: input.bio?.trim() || '',
        organisation: input.organisation,
        title: input.title,
      }),
    });
    return api.login(input.email, input.password);
  },

  me: async (): Promise<CurrentUser> => toCurrentUser(await request<ApiUser>('/auth/me')),

  updateProfile: async (input: {
    fullName: string;
    phoneNumber?: string;
    bio?: string;
    organisation: string;
    title: string;
  }): Promise<CurrentUser> =>
    toCurrentUser(
      await request<ApiUser>('/auth/me', {
        method: 'PATCH',
        body: JSON.stringify({
          full_name: input.fullName,
          phone_number: input.phoneNumber?.trim() || null,
          bio: input.bio?.trim() || '',
          organisation: input.organisation,
          title: input.title,
        }),
      }),
    ),

  searchUsers: async (query: string, limit = 50, offset = 0): Promise<UserSearchPage> => {
    const params = new URLSearchParams({ query, limit: String(limit), offset: String(offset) });
    return request<UserSearchPage>(`/users/search?${params.toString()}`);
  },

  getPublicUser: async (publicUserId: string): Promise<PublicUserProfile> =>
    request<PublicUserProfile>(`/users/${encodeURIComponent(publicUserId)}`),

  getFollowStatus: async (publicUserId: string): Promise<FollowStatus> =>
    request<FollowStatus>(`/users/${encodeURIComponent(publicUserId)}/follow-status`),

  followUser: async (publicUserId: string): Promise<FollowStatus> =>
    request<FollowStatus>(`/users/${encodeURIComponent(publicUserId)}/follow`, { method: 'POST' }),

  unfollowUser: async (publicUserId: string): Promise<FollowStatus> =>
    request<FollowStatus>(`/users/${encodeURIComponent(publicUserId)}/follow`, { method: 'DELETE' }),

  removeFollower: async (publicUserId: string): Promise<FollowStatus> =>
    request<FollowStatus>(`/users/followers/${encodeURIComponent(publicUserId)}`, { method: 'DELETE' }),

  getFollowers: async (publicUserId: string, limit = 50, offset = 0): Promise<UserListPage> => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return request<UserListPage>(`/users/${encodeURIComponent(publicUserId)}/followers?${params.toString()}`);
  },

  getFollowing: async (publicUserId: string, limit = 50, offset = 0): Promise<UserListPage> => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return request<UserListPage>(`/users/${encodeURIComponent(publicUserId)}/following?${params.toString()}`);
  },

  getPublicUserDatasets: async (publicUserId: string, limit = 50, offset = 0): Promise<PublicDatasetPage> => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return request<PublicDatasetPage>(`/users/${encodeURIComponent(publicUserId)}/datasets?${params.toString()}`);
  },

  setDatasetVisibility: async (datasetId: string, visibility: 'public' | 'private'): Promise<Dataset> =>
    toDataset(
      await request<ApiDataset>(`/datasets/${encodeURIComponent(datasetId)}/visibility`, {
        method: 'PATCH',
        body: JSON.stringify({ visibility, isPublic: visibility === 'public' }),
      }),
    ),

  changePassword: async (currentPassword: string, newPassword: string): Promise<void> => {
    await request<void>('/auth/me/password', {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
  },

  requestPasswordReset: async (
    channel: PasswordResetChannel,
    identifier: string,
  ): Promise<PasswordResetRequestResult> => {
    const body = channel === 'sms' ? { channel, phone_number: identifier } : { channel, email: identifier };
    const response = await request<{
      message: string;
      preview_code?: string | null;
      preview_url?: string | null;
    }>('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return {
      message: response.message,
      previewCode: response.preview_code,
      previewUrl: response.preview_url,
    };
  },

  resetPassword: async (token: string, newPassword: string): Promise<void> => {
    await request<void>('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ token, new_password: newPassword }),
    });
    tokenStore.clear();
  },

  verifyPasswordReset: async (
    channel: PasswordResetChannel,
    identifier: string,
    otp: string,
    newPassword: string,
  ): Promise<void> => {
    const body =
      channel === 'sms'
        ? { channel, phone_number: identifier, otp, new_password: newPassword }
        : { channel, email: identifier, otp, new_password: newPassword };
    await request<void>('/auth/forgot-password/verify', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  listDatasets: async (): Promise<Dataset[]> =>
    (await request<ApiDataset[]>('/datasets/')).map(toDataset),

  getDataset: async (datasetId: string): Promise<Dataset> =>
    toDataset(await request<ApiDataset>(`/datasets/${encodeURIComponent(datasetId)}`)),

  deleteDataset: async (datasetId: string): Promise<DatasetDeleteResponse> =>
    request<DatasetDeleteResponse>(`/datasets/${encodeURIComponent(datasetId)}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirmation: 'delete' }),
    }),

  getDatasetPreview: async (datasetId: string, limit = 10): Promise<ApiDatasetPreview> =>
    request<ApiDatasetPreview>(
      `/datasets/${encodeURIComponent(datasetId)}/preview?limit=${encodeURIComponent(String(limit))}`,
    ),

  uploadDataset: async (
    payload: UploadPayload,
    onProgress?: (percent: number) => void,
    onTransfer?: (stats: UploadTransferStats) => void,
  ): Promise<{ dataset: Dataset; jobId: string }> => {
    const form = new FormData();
    if (payload.file) form.append('file', payload.file);
    if (payload.generatedDatasetId) form.append('generated_dataset_id', payload.generatedDatasetId);
    form.append('visibility', payload.visibility);
    form.append(
      'metadata',
      JSON.stringify({
        title: payload.title,
        description: payload.description,
        domain: payload.domain,
        access: payload.access,
        visibility: payload.visibility,
        tags: payload.tags,
        age_range: payload.ageRange,
        study_design: payload.studyDesign,
        license: payload.license,
        label_column: payload.labelColumn || null,
        research_task: payload.researchTask,
        medical_only: payload.medicalOnly ?? false,
        remove_duplicates: payload.removeDuplicates ?? false,
        deduplicate_columns: payload.deduplicateColumns ?? [],
        drop_empty_columns: payload.dropEmptyColumns ?? false,
      }),
    );
    const response = await uploadWithProgress<ApiUploadResponse>(
      '/datasets/',
      form,
      onProgress ?? (() => undefined),
      onTransfer,
    );
    return { dataset: toDataset(response.dataset), jobId: response.jobId };
  },

  approveDataset: async (datasetId: string, reason: string): Promise<Dataset> =>
    toDataset(
      await request<ApiDataset>(`/datasets/${encodeURIComponent(datasetId)}/approve`, {
        method: 'POST',
        body: JSON.stringify({ reason }),
      }),
    ),

  rejectDataset: async (datasetId: string, reason: string): Promise<Dataset> =>
    toDataset(
      await request<ApiDataset>(`/datasets/${encodeURIComponent(datasetId)}/reject`, {
        method: 'POST',
        body: JSON.stringify({ reason }),
      }),
    ),

  createEtlProcessJob: async (
    payload: { file: File; title?: string; options?: EtlProcessOptions },
    onProgress?: (percent: number) => void,
    onTransfer?: (stats: UploadTransferStats) => void,
  ): Promise<EtlProcessJob> => {
    const form = new FormData();
    form.append('file', payload.file);
    if (payload.title) form.append('title', payload.title);
    if (payload.options) form.append('options', JSON.stringify(payload.options));
    if (onProgress || onTransfer) {
      return uploadWithProgress<EtlProcessJob>(
        '/etl-process/jobs',
        form,
        onProgress ?? (() => undefined),
        onTransfer,
      );
    }
    return request<EtlProcessJob>('/etl-process/jobs', { method: 'POST', body: form });
  },

  listEtlProcessJobs: async (params: {
    search?: string;
    status?: EtlProcessStatus | '';
    sort?: 'newest' | 'oldest' | 'title' | 'rows';
    page?: number;
    pageSize?: number;
  } = {}): Promise<EtlProcessListResponse> => {
    const query = new URLSearchParams();
    if (params.search) query.set('search', params.search);
    if (params.status) query.set('status', params.status);
    if (params.sort) query.set('sort', params.sort);
    if (params.page) query.set('page', String(params.page));
    if (params.pageSize) query.set('pageSize', String(params.pageSize));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<EtlProcessListResponse>(`/etl-process/jobs${suffix}`);
  },

  getEtlProcessJob: async (jobId: string): Promise<EtlProcessJob> =>
    request<EtlProcessJob>(`/etl-process/jobs/${encodeURIComponent(jobId)}`),

  getLatestEtlProcessJob: async (): Promise<EtlProcessJob | null> =>
    request<EtlProcessJob | null>('/etl-process/jobs/latest'),

  getEtlProcessPreview: async (jobId: string, limit = 10): Promise<EtlProcessPreview> =>
    request<EtlProcessPreview>(
      `/etl-process/jobs/${encodeURIComponent(jobId)}/preview?limit=${encodeURIComponent(String(limit))}`,
    ),

  getEtlProcessReport: async (jobId: string): Promise<EtlProcessReport> =>
    request<EtlProcessReport>(`/etl-process/jobs/${encodeURIComponent(jobId)}/report`),

downloadEtlProcessJob: async (jobId: string, title: string): Promise<void> =>
    downloadBlob(
      `/etl-process/jobs/${encodeURIComponent(jobId)}/download`,
      `${title.replace(/[^a-z0-9_-]+/gi, '_')}_processed.csv`,
    ),
  downloadEtlProcessJobReport: async (jobId: string): Promise<void> =>
    downloadBlob(
      `/etl-process/jobs/${encodeURIComponent(jobId)}/report/download`,
      `etl_report_${jobId.slice(0, 8)}.json`,
    ),

  publishEtlProcessJob: async (
    jobId: string,
    metadata: EtlProcessPublishPayload,
  ): Promise<{ dataset: Dataset; jobId: string; message: string }> => {
    const response = await request<ApiUploadResponse>(
      `/etl-process/jobs/${encodeURIComponent(jobId)}/publish`,
      {
        method: 'POST',
        body: JSON.stringify({
          ...metadata,
          visibility: metadata.visibility,
        }),
      },
    );
    return { dataset: toDataset(response.dataset), jobId: response.jobId, message: response.message };
  },

  listJobs: async (): Promise<EtlJobListItem[]> => request<EtlJobListItem[]>('/etl/jobs'),

  getJob: async (jobId: string): Promise<EtlJob> => request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}`),

  profileJob: async (jobId: string): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/profile`, { method: 'POST' }),

  recordMappingDecisions: async (jobId: string, decisions: MappingDecisionInput[]): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/mappings`, {
      method: 'POST',
      body: JSON.stringify(decisions),
    }),

  approveMappings: async (jobId: string, note = ''): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/approve`, {
      method: 'POST',
      body: JSON.stringify({ note }),
    }),

  runJob: async (
    jobId: string,
    task: string,
    missingValues?: MissingValueConfig,
  ): Promise<{ jobId: string; status: string; message: string }> =>
    request<{ jobId: string; status: string; message: string }>(
      `/etl/jobs/${encodeURIComponent(jobId)}/run`,
      { method: 'POST', body: JSON.stringify(missingValues ? { task, missingValues } : { task }) },
    ),

  getMissingValueWorkflow: async (jobId: string): Promise<MissingValueWorkflow> =>
    request<MissingValueWorkflow>(`/etl/jobs/${encodeURIComponent(jobId)}/missing-values`),

  analyseMissingValues: async (
    jobId: string,
    config: MissingValueConfig,
  ): Promise<MissingValueWorkflow> =>
    request<MissingValueWorkflow>(`/etl/jobs/${encodeURIComponent(jobId)}/missing-values/analyse`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  previewMissingValues: async (
    jobId: string,
    config: MissingValueConfig,
  ): Promise<MissingValuePreview> =>
    request<MissingValuePreview>(`/etl/jobs/${encodeURIComponent(jobId)}/missing-values/preview`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  approveMissingValues: async (
    jobId: string,
    config: MissingValueConfig,
  ): Promise<MissingValuePreview> =>
    request<MissingValuePreview>(`/etl/jobs/${encodeURIComponent(jobId)}/missing-values/approve`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  retryEtlJob: async (jobId: string): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/retry`, { method: 'POST' }),

  cancelJob: async (jobId: string): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),

  rejectJob: async (jobId: string, reason: string): Promise<EtlJob> =>
    request<EtlJob>(`/etl/jobs/${encodeURIComponent(jobId)}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),

  listAccessRequests: async (): Promise<AccessRequest[]> => request<AccessRequest[]>('/access-requests'),

  requestAccess: async (
    datasetId: string,
    input: { projectTitle: string; purpose: string },
  ): Promise<AccessRequest> =>
    request<AccessRequest>(`/datasets/${encodeURIComponent(datasetId)}/access-requests`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  decideAccessRequest: async (
    requestId: string,
    status: 'Approved' | 'Rejected',
    note: string,
  ): Promise<AccessRequest> =>
    request<AccessRequest>(`/access-requests/${encodeURIComponent(requestId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status, note }),
    }),

  withdrawAccessRequest: async (requestId: string): Promise<AccessRequest> =>
    request<AccessRequest>(`/access-requests/${encodeURIComponent(requestId)}/withdraw`, {
      method: 'POST',
    }),

  downloadDataset: async (dataset: Dataset): Promise<void> =>
    downloadBlob(
      `/datasets/${encodeURIComponent(dataset.id)}/download`,
      `${dataset.title.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}.${dataset.format.toLowerCase()}`,
    ),

  downloadDatasetById: async (datasetId: string, title: string, format = 'CSV'): Promise<void> =>
    downloadBlob(
      `/datasets/${encodeURIComponent(datasetId)}/download`,
      `${title.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}.${format.toLowerCase()}`,
    ),

  downloadEtlQualityReport: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/report`, `etl-quality-report-${jobId}.json`),

  downloadEtlTransformationHistory: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/transformation-history`, `etl-transformation-history-${jobId}.json`),

  downloadEtlDatasetSummaryReport: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/reports/dataset-summary`, `etl-dataset-summary-${jobId}.json`),

  downloadEtlMissingValueReport: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/reports/missing-values`, `etl-missing-values-${jobId}.json`),

  downloadEtlDuplicateReport: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/reports/duplicates`, `etl-duplicates-${jobId}.json`),

  downloadEtlDataQualityReport: async (jobId: string): Promise<void> =>
    downloadBlob(`/etl/jobs/${encodeURIComponent(jobId)}/reports/data-quality`, `etl-data-quality-${jobId}.json`),

  downloadEtlComparisonReport: async (
    jobId: string,
    format: EtlComparisonFormat = 'json',
  ): Promise<void> =>
    downloadBlob(
      `/etl/jobs/${encodeURIComponent(jobId)}/reports/comparison?format=${format}`,
      `etl-comparison-${jobId}.${format}`,
    ),

  downloadProcessedExcel: async (dataset: Dataset): Promise<void> =>
    downloadBlob(
      `/datasets/${encodeURIComponent(dataset.id)}/download?format=xlsx`,
      `${dataset.title.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}-processed.xlsx`,
    ),

  listDatasetVersions: async (datasetId: string): Promise<DatasetVersionsResponse> =>
    request<DatasetVersionsResponse>(`/datasets/${encodeURIComponent(datasetId)}/versions`),

  getDatasetVersion: async (datasetId: string, versionId: string): Promise<DatasetVersionRecord> =>
    request<DatasetVersionRecord>(
      `/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}`,
    ),

  getDatasetLineage: async (datasetId: string): Promise<DatasetLineageResponse> =>
    request<DatasetLineageResponse>(`/datasets/${encodeURIComponent(datasetId)}/lineage`),

  compareDatasetVersions: async (
    datasetId: string,
    versionAId: string,
    versionBId: string,
  ): Promise<DatasetVersionComparison> =>
    request<DatasetVersionComparison>(`/datasets/${encodeURIComponent(datasetId)}/versions/compare`, {
      method: 'POST',
      body: JSON.stringify({ versionAId, versionBId }),
    }),

  restoreDatasetVersion: async (datasetId: string, versionId: string): Promise<DatasetVersionRecord> =>
    request<DatasetVersionRecord>(
      `/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}/restore`,
      { method: 'POST' },
    ),

  downloadDatasetVersion: async (datasetId: string, versionId: string, filename: string): Promise<void> =>
    downloadBlob(
      `/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}/download`,
      filename,
    ),

  createDatasetVersion: async (datasetId: string, note?: string): Promise<DatasetVersionRecord> =>
    request<DatasetVersionRecord>(`/datasets/${encodeURIComponent(datasetId)}/versions`, {
      method: 'POST',
      body: JSON.stringify(note?.trim() ? { note: note.trim() } : {}),
    }),

  uploadSynthMedSource: async (
    payload: SynthMedUploadPayload,
    onProgress: (percent: number) => void,
    signal?: AbortSignal,
  ): Promise<SynthMedSourceDataset> => {
    const form = new FormData();
    form.append('file', payload.file);
    form.append('dataset_name', payload.datasetName);
    form.append('description', payload.description);
    const response = await uploadWithProgress<{ dataset: SynthMedSourceDataset; message: string }>(
      '/synthmed/upload',
      form,
      onProgress,
      undefined,
      signal,
    );
    return response.dataset;
  },

  createSynthMedSourceFromRepository: async (datasetId: string, versionId?: string): Promise<SynthMedSourceDataset> => {
    const suffix = versionId ? `?version_id=${encodeURIComponent(versionId)}` : '';
    const response = await request<{ dataset?: SynthMedSourceDataset } & SynthMedSourceDataset>(
      `/synthmed/sources/from-repository/${encodeURIComponent(datasetId)}${suffix}`,
      { method: 'POST' },
    );
    return response.dataset ?? response;
  },

  registerGeneratedDataset: async (
    generatedId: string,
    payload: SynthMedGeneratedDatasetRegisterPayload,
  ): Promise<SynthMedRegisterResponse> => {
    const response = await request<SynthMedRegisterResponse>(
      `/synthmed/generated/${encodeURIComponent(generatedId)}/register-in-repository`,
      { method: 'POST', body: JSON.stringify(payload) },
    );
    return { ...response, dataset: toDataset(response.dataset as unknown as ApiDataset) };
  },

  listSynthMedSources: async (): Promise<SynthMedSourceDataset[]> => request<SynthMedSourceDataset[]>('/synthmed/sources'),

  listSynthMedModels: async (): Promise<SynthMedModelsResponse> => request<SynthMedModelsResponse>('/synthmed/models'),

  getSynthMedDatasetColumns: async (datasetId: string, model: SynthMedModelName): Promise<SynthMedDatasetColumns> =>
    request<SynthMedDatasetColumns>(
      `/synthmed/datasets/${encodeURIComponent(datasetId)}/columns?model=${encodeURIComponent(model)}`,
    ),

  listSynthMedClinicalReferences: async (): Promise<SynthMedClinicalReferencesResponse> =>
    request<SynthMedClinicalReferencesResponse>('/synthmed/clinical/references'),

  getSynthMedMedicalProfile: async (datasetId: string): Promise<SynthMedMedicalProfileResponse> =>
    request<SynthMedMedicalProfileResponse>(
      `/synthmed/sources/${encodeURIComponent(datasetId)}/medical-profile`,
    ),

  validateSynthMedSourceClinical: async (
    payload: SynthMedSourceClinicalValidationPayload,
  ): Promise<SynthMedSourceClinicalValidationResponse> =>
    request<SynthMedSourceClinicalValidationResponse>(
      `/synthmed/sources/${encodeURIComponent(payload.sourceDatasetId)}/clinical-validation`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),

  getSynthMedSource: async (datasetId: string): Promise<SynthMedSourceDataset> =>
    request<SynthMedSourceDataset>(`/synthmed/sources/${encodeURIComponent(datasetId)}`),

  listSynthMedGenerated: async (): Promise<SynthMedGeneratedDataset[]> =>
    request<SynthMedGeneratedDataset[]>('/synthmed/generated'),

  getSynthMedDownloads: async (): Promise<SynthMedDownloads> => request<SynthMedDownloads>('/synthmed/downloads'),

  deleteSynthMedGenerated: async (generatedId: string): Promise<SynthMedGeneratedDatasetDeleteResponse> =>
    request<SynthMedGeneratedDatasetDeleteResponse>(
      `/synthmed/generated/${encodeURIComponent(generatedId)}`,
      { method: 'DELETE', body: JSON.stringify({ confirmation: 'delete' }) },
    ),

  downloadSynthMedSource: async (dataset: SynthMedSourceDataset): Promise<void> =>
    downloadBlob(`/synthmed/sources/${encodeURIComponent(dataset.id)}/download`, dataset.originalFilename),

  downloadSynthMedGenerated: async (dataset: SynthMedGeneratedDataset): Promise<void> =>
    downloadBlob(
      `/synthmed/generated/${encodeURIComponent(dataset.id)}/download`,
      dataset.fileName || `${dataset.datasetName.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}.${dataset.fileFormat.toLowerCase()}`,
    ),

  analyseSynthMedGeneration: async (sourceDatasetId: string): Promise<SynthMedGenerationAnalysis> =>
    request<SynthMedGenerationAnalysis>(
      `/synthmed/generation/analyse/${encodeURIComponent(sourceDatasetId)}`,
      { method: 'POST' },
    ),

  validateSynthMedConditions: async (
    payload: SynthMedConditionValidationRequest,
  ): Promise<SynthMedConditionValidationResponse> =>
    request<SynthMedConditionValidationResponse>('/synthmed/generation/validate-conditions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  startSynthMedGeneration: async (payload: SynthMedGenerationStartPayload): Promise<SynthMedGenerationJob> =>
    request<SynthMedGenerationJob>('/synthmed/generation/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listSynthMedGenerationJobs: async (): Promise<SynthMedGenerationJob[]> =>
    request<SynthMedGenerationJob[]>('/synthmed/generation/jobs'),

  getSynthMedGenerationJob: async (jobId: string): Promise<SynthMedGenerationJob> =>
    request<SynthMedGenerationJob>(`/synthmed/generation/jobs/${encodeURIComponent(jobId)}`),

  cancelSynthMedGenerationJob: async (jobId: string): Promise<SynthMedGenerationJob> =>
    request<SynthMedGenerationJob>(`/synthmed/generation/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
    }),

  getSynthMedGenerationJobConditions: async (jobId: string): Promise<SynthMedEvaluationReport> =>
    request<SynthMedEvaluationReport>(`/synthmed/generation/jobs/${encodeURIComponent(jobId)}/conditions`),

  getSynthMedGeneratedConditions: async (generatedId: string): Promise<SynthMedEvaluationReport> =>
    request<SynthMedEvaluationReport>(`/synthmed/generated/${encodeURIComponent(generatedId)}/conditions`),

  getSynthMedGeneratedEvaluation: async (generatedId: string): Promise<SynthMedGeneratedEvaluationSummary> =>
    request<SynthMedGeneratedEvaluationSummary>(`/synthmed/generated/${encodeURIComponent(generatedId)}/evaluation`),

  getSynthMedGeneratedDetail: async (generatedId: string): Promise<SynthMedGeneratedDatasetDetail> =>
    request<SynthMedGeneratedDatasetDetail>(`/synthmed/generated/${encodeURIComponent(generatedId)}`),

  getSynthMedGeneratedPreview: async (
    generatedId: string,
    page: number,
    pageSize: number,
  ): Promise<SynthMedGeneratedPreview> =>
    request<SynthMedGeneratedPreview>(
      `/synthmed/generated/${encodeURIComponent(generatedId)}/preview?page=${page}&pageSize=${pageSize}`,
    ),

  getSynthMedClinicalReport: async (generatedId: string): Promise<SynthMedEvaluationReport> =>
    request<SynthMedEvaluationReport>(`/synthmed/generated/${encodeURIComponent(generatedId)}/clinical`),

  getSynthMedQualityReport: async (generatedId: string): Promise<SynthMedEvaluationReport> =>
    request<SynthMedEvaluationReport>(`/synthmed/generated/${encodeURIComponent(generatedId)}/quality`),

  getSynthMedPrivacyReport: async (generatedId: string): Promise<SynthMedEvaluationReport> =>
    request<SynthMedEvaluationReport>(`/synthmed/generated/${encodeURIComponent(generatedId)}/privacy`),

  exportSynthMedGenerated: async (generatedId: string, format: FileFormat): Promise<SynthMedExportResponse> =>
    request<SynthMedExportResponse>(`/synthmed/generated/${encodeURIComponent(generatedId)}/export`, {
      method: 'POST',
      body: JSON.stringify({ format }),
    }),

  downloadSynthMedGeneratedFormat: async (generatedId: string, format: FileFormat): Promise<void> =>
    downloadBlob(
      `/synthmed/generated/${encodeURIComponent(generatedId)}/download?file_format=${format}`,
      `synthetic_data.${format.toLowerCase()}`,
    ),

  downloadSynthMedReport: async (generatedId: string, reportType: string): Promise<void> =>
    downloadBlob(
      `/synthmed/generated/${encodeURIComponent(generatedId)}/reports/${encodeURIComponent(reportType)}/download`,
      `${reportType}_report.json`,
    ),

  listSynthMedComparisons: async (): Promise<SynthMedComparisonListItem[]> =>
    request<SynthMedComparisonListItem[]>('/synthmed/comparisons'),

  getSynthMedComparison: async (comparisonId: string): Promise<SynthMedComparisonDetail> =>
    request<SynthMedComparisonDetail>(`/synthmed/comparisons/${encodeURIComponent(comparisonId)}`),

  createSynthMedComparison: async (payload: SynthMedComparisonCreatePayload): Promise<SynthMedComparisonDetail> =>
    request<SynthMedComparisonDetail>('/synthmed/comparisons', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  downloadSynthMedComparisonReport: async (comparisonId: string, format: 'json' | 'pdf' = 'json'): Promise<void> =>
    downloadBlob(
      `/synthmed/comparisons/${encodeURIComponent(comparisonId)}/report/download?format=${encodeURIComponent(format)}`,
      `comparison_report.${format}`,
    ),

  createSynthMedUtilityEvaluation: async (payload: SynthMedUtilityEvaluationCreatePayload): Promise<SynthMedUtilityEvaluation> =>
    request<SynthMedUtilityEvaluation>('/synthmed/utility-evaluations', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listSynthMedUtilityEvaluations: async (): Promise<SynthMedUtilityEvaluation[]> =>
    request<SynthMedUtilityEvaluation[]>('/synthmed/utility-evaluations'),

  getSynthMedUtilityEvaluation: async (evaluationId: string): Promise<SynthMedUtilityEvaluation> =>
    request<SynthMedUtilityEvaluation>(`/synthmed/utility-evaluations/${encodeURIComponent(evaluationId)}`),

  getSynthMedUtilityEvaluationReport: async (evaluationId: string): Promise<Record<string, unknown>> =>
    request<Record<string, unknown>>(`/synthmed/utility-evaluations/${encodeURIComponent(evaluationId)}/report`),

  downloadSynthMedUtilityEvaluationReport: async (evaluationId: string, format: 'json' | 'csv' | 'pdf' = 'json'): Promise<void> =>
    downloadBlob(
      `/synthmed/utility-evaluations/${encodeURIComponent(evaluationId)}/download?format=${encodeURIComponent(format)}`,
      `utility_report.${format}`,
    ),

  listSynthMedVersions: async (datasetId: string): Promise<SynthMedVersionResponse[]> =>
    request<SynthMedVersionResponse[]>(`/synthmed/datasets/${encodeURIComponent(datasetId)}/versions`),

  getSynthMedVersion: async (datasetId: string, versionId: string): Promise<SynthMedVersionResponse> =>
    request<SynthMedVersionResponse>(
      `/synthmed/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}`,
    ),

  getSynthMedDatasetLineage: async (datasetId: string): Promise<SynthMedDatasetLineageResponse> =>
    request<SynthMedDatasetLineageResponse>(`/synthmed/datasets/${encodeURIComponent(datasetId)}/lineage`),

  compareSynthMedVersions: async (
    datasetId: string,
    versionAId: string,
    versionBId: string,
  ): Promise<SynthMedVersionComparison> =>
    request<SynthMedVersionComparison>(`/synthmed/datasets/${encodeURIComponent(datasetId)}/versions/compare`, {
      method: 'POST',
      body: JSON.stringify({ versionAId, versionBId }),
    }),

  restoreSynthMedVersion: async (datasetId: string, versionId: string): Promise<SynthMedVersionResponse> =>
    request<SynthMedVersionResponse>(
      `/synthmed/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}/restore`,
      { method: 'POST' },
    ),

  downloadSynthMedVersion: async (datasetId: string, versionId: string, filename: string): Promise<void> =>
    downloadBlob(
      `/synthmed/datasets/${encodeURIComponent(datasetId)}/versions/${encodeURIComponent(versionId)}/download`,
      filename,
    ),

  listSynthMedExperiments: async (): Promise<SynthMedExperimentResponse[]> =>
    request<SynthMedExperimentResponse[]>('/synthmed/experiments'),

  createSynthMedExperiment: async (
    payload: SynthMedExperimentCreatePayload,
  ): Promise<SynthMedExperimentResponse> =>
    request<SynthMedExperimentResponse>('/synthmed/experiments', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getSynthMedExperiment: async (experimentId: string): Promise<SynthMedExperimentResponse> =>
    request<SynthMedExperimentResponse>(`/synthmed/experiments/${encodeURIComponent(experimentId)}`),

  reuseSynthMedExperimentConfiguration: async (
    experimentId: string,
    payload: SynthMedExperimentReusePayload = {},
  ): Promise<SynthMedGenerationJob> =>
    request<SynthMedGenerationJob>(
      `/synthmed/experiments/${encodeURIComponent(experimentId)}/reuse-configuration`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),

  getSynthMedExperimentReport: async (experimentId: string): Promise<SynthMedExperimentReport> =>
    request<SynthMedExperimentReport>(`/synthmed/experiments/${encodeURIComponent(experimentId)}/report`),

  downloadSynthMedExperimentReport: async (experimentId: string): Promise<void> =>
    downloadBlob(
      `/synthmed/experiments/${encodeURIComponent(experimentId)}/report`,
      `experiment_${experimentId.slice(0, 8)}_report.json`,
    ),

  getSynthMedExperimentHistory: async (experimentId: string): Promise<SynthMedExperimentHistory> =>
    request<SynthMedExperimentHistory>(`/synthmed/experiments/${encodeURIComponent(experimentId)}/history`),

  getSynthMedExperimentConfigurations: async (experimentId: string): Promise<SynthMedConfigSnapshot[]> =>
    request<SynthMedConfigSnapshot[]>(`/synthmed/experiments/${encodeURIComponent(experimentId)}/configurations`),
};
