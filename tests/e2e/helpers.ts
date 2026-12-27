import { expect, type Page } from '@playwright/test';
import { createHash } from 'node:crypto';

export const API_BASE = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:5173/api/v1';
// New passwords are capped at 6 characters; seeded accounts keep their existing
// longer credentials and can still sign in.
export const PASSWORD = 'Play42';
export const SEEDED_PASSWORD = 'Playwright!42';

export const uniqueEmail = (prefix: string) =>
  `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}@example.test`;

export const authHeaders = (token: string) => ({ Authorization: `Bearer ${token}` });

export const sha256 = (content: Buffer | Uint8Array) => createHash('sha256').update(content).digest('hex');

export async function loginViaApi(page: Page, email: string, password = SEEDED_PASSWORD) {
  const login = await page.request.post(`${API_BASE}/auth/login`, {
    data: { email, password },
  });
  if (!login.ok()) throw new Error(await login.text());
  const token = (await login.json()).access_token as string;
  expect(token).toBeTruthy();

  await page.addInitScript(({ accessToken }) => {
    window.localStorage.setItem('meddatahub.access_token', accessToken);
  }, { accessToken: token });
  await page.goto('/');
  await expect(page.getByTestId('home-hero')).toBeVisible();
  return { email, token };
}

export async function registerViaApi(page: Page, prefix: string, fullName = 'Playwright Researcher') {
  const email = uniqueEmail(prefix);
  const register = await page.request.post(`${API_BASE}/auth/register`, {
    data: {
      email,
      password: PASSWORD,
      full_name: fullName,
      bio: 'Fictional public profile bio for browser verification',
      organisation: 'Fictional Test Organisation',
      title: 'Researcher',
    },
  });
  expect(register.status(), await register.text()).toBe(201);

  const login = await page.request.post(`${API_BASE}/auth/login`, {
    data: { email, password: PASSWORD },
  });
  if (!login.ok()) throw new Error(await login.text());
  const loginBody = (await login.json()) as {
    access_token: string;
    user: { public_user_id: string };
  };
  const token = loginBody.access_token;
  expect(token).toBeTruthy();
  expect(loginBody.user.public_user_id).toMatch(/^MDB-[0-9A-F]{8}$/);

  await page.addInitScript(({ accessToken }) => {
    window.localStorage.setItem('meddatahub.access_token', accessToken);
  }, { accessToken: token });
  await page.goto('/repository');
  await expect(page.getByRole('heading', { name: 'My Repository' })).toBeVisible();
  return { email, token, publicUserId: loginBody.user.public_user_id, fullName };
}

export async function approveDatasetAsAdmin(page: Page, datasetId: string) {
  const login = await page.request.post(`${API_BASE}/auth/login`, {
    data: { email: 'admin@meddatahub.local', password: SEEDED_PASSWORD },
  });
  expect(login.status(), await login.text()).toBe(200);
  const token = (await login.json()).access_token as string;
  const response = await page.request.post(`${API_BASE}/datasets/${datasetId}/approve`, {
    headers: authHeaders(token),
    data: { reason: 'Fictional browser verification approval' },
  });
  expect(response.status(), await response.text()).toBe(200);
}

export async function uploadEtlCsv(page: Page, token: string, options?: { description?: string | null; title?: string }) {
  const content = Buffer.from(
    'patient_id,Age,Outcome\nP001,30,stable\nP002,41,review\nP003,52,stable\nP004,38,review\n',
    'utf8',
  );
  const metadata: Record<string, unknown> = {
    title: options?.title ?? `Public visibility cohort ${Date.now()}`,
    domain: 'Clinical',
    access: 'Restricted',
    ageRange: '18-90 years',
    researchTask: 'General clinical research',
  };
  if (options?.description !== null) metadata.description = options?.description ?? 'Fictional data for browser verification';
  const response = await page.request.post(`${API_BASE}/datasets/`, {
    headers: authHeaders(token),
    multipart: {
      metadata: JSON.stringify(metadata),
      file: {
        name: 'playwright-public-visibility.csv',
        mimeType: 'text/csv',
        buffer: content,
      },
    },
  });
  expect(response.status(), await response.text()).toBe(201);
  const body = (await response.json()) as { dataset: { id: string }; jobId: string };
  expect(body.dataset.id).toBeTruthy();
  expect(body.jobId).toBeTruthy();
  return { datasetId: body.dataset.id, jobId: body.jobId };
}

export async function findEtlJob(page: Page, token: string, datasetId: string): Promise<string> {
  const response = await page.request.get(`${API_BASE}/etl/jobs`, { headers: authHeaders(token) });
  expect(response.status(), await response.text()).toBe(200);
  const jobs = (await response.json()) as Array<{ id: string; datasetId: string }>;
  const job = jobs.find((item) => item.datasetId === datasetId);
  expect(job, `ETL job for dataset ${datasetId}`).toBeTruthy();
  return job!.id;
}

export async function completeEtlJob(page: Page, token: string, jobId: string) {
  const profileResponse = await page.request.post(`${API_BASE}/etl/jobs/${jobId}/profile`, {
    headers: authHeaders(token),
  });
  expect(profileResponse.status(), await profileResponse.text()).toBe(200);
  const profile = (await profileResponse.json()) as {
    mappings: Array<{ source: string; target?: string | null; proposedTarget?: string | null }>;
  };
  const decisions = profile.mappings.map((item) => {
    const target = item.target || item.proposedTarget || '';
    return {
      source: item.source,
      decision: target ? 'Approved' : 'Unmapped',
      target,
      note: 'Fictional browser verification decision',
    };
  });
  const mappingsResponse = await page.request.post(`${API_BASE}/etl/jobs/${jobId}/mappings`, {
    headers: authHeaders(token),
    data: decisions,
  });
  expect(mappingsResponse.status(), await mappingsResponse.text()).toBe(200);
  const approveResponse = await page.request.post(`${API_BASE}/etl/jobs/${jobId}/approve`, {
    headers: authHeaders(token),
    data: {},
  });
  expect(approveResponse.status(), await approveResponse.text()).toBe(200);
  const runResponse = await page.request.post(`${API_BASE}/etl/jobs/${jobId}/run`, {
    headers: authHeaders(token),
    data: { task: 'Synthetic classification' },
  });
  expect(runResponse.status(), await runResponse.text()).toBe(200);
}

export async function uploadFictionalCsv(page: Page, token: string) {
  const rows = Array.from({ length: 12 }, (_, index) =>
    `P${String(index + 1).padStart(3, '0')},${30 + index},${index % 2 === 0 ? 'stable' : 'review'}`,
  ).join('\n');
  const content = Buffer.from(`patient_id,Age,Outcome\n${rows}\n`, 'utf8');
  const response = await page.request.post(`${API_BASE}/synthmed/upload`, {
    headers: authHeaders(token),
    multipart: {
      dataset_name: 'Playwright fictional cohort',
      description: 'Fictional data for browser verification',
      file: {
        name: 'playwright-cohort.csv',
        mimeType: 'text/csv',
        buffer: content,
      },
    },
  });
  expect(response.status(), await response.text()).toBe(201);
  const body = (await response.json()) as { dataset: { id: string } };
  expect(body.dataset.id).toBeTruthy();
  return body.dataset.id;
}
