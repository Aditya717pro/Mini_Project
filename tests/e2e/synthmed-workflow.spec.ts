import { expect, test, type Page } from '@playwright/test';
import { API_BASE, authHeaders, loginViaApi } from './helpers';

const DIRECT_CSV = Buffer.from(
  'Age,Gender,Outcome\n34,Female,stable\n41,Male,review\n38,Female,stable\n',
  'utf8',
);

function idsFromAcknowledgementUrl(url: string) {
  const parsed = new URL(url);
  return {
    datasetId: parsed.searchParams.get('datasetId') || '',
    jobId: parsed.searchParams.get('jobId') || '',
  };
}

async function fillUploadMetadata(page: Page, title: string) {
  await page.locator('#title').fill(title);
  await page.locator('#description').fill('Fictional synthetic cohort used only for browser verification.');
  await page.locator('#domain').fill("Women's health");
  await page.locator('#ageRange').fill('18-90 years');
}

test('homepage exposes governed entry points in the sidebar and keeps analytics', async ({ page }) => {
  await loginViaApi(page, 'contributor@meddatahub.local');

  await expect(page.getByTestId('home-primary-options').locator('a')).toHaveCount(2);
  await expect(page.getByTestId('home-synthetic-card')).toContainText('SYNTHETIC');
  await expect(page.getByTestId('home-synthetic-card')).toContainText(
    'Generate synthetic medical datasets from new datasets or existing repository datasets.',
  );
  await expect(page.getByTestId('home-upload-card')).toContainText('UPLOAD TO REPOSITORY');
  await expect(page.getByTestId('home-upload-card')).toContainText(
    'Upload, extract, transform, validate and store datasets in My Repository.',
  );
  await expect(page.getByTestId('home-generated-card')).toHaveCount(0);
  await expect(page.getByTestId('home-generate-card')).toHaveCount(0);
  await expect(page.getByTestId('home-repository-card')).toHaveCount(0);
  await expect(page.getByText('Available Datasets')).toBeVisible();
  await expect(page.getByTestId('topbar-browse-datasets')).toHaveText('Browse datasets');

  await page.getByRole('button', { name: 'Toggle navigation' }).click();
  await expect(page.getByRole('link', { name: 'Generated Datasets' })).toBeVisible();
  await page.getByRole('link', { name: 'Generated Datasets' }).click();
  await expect(page).toHaveURL(/\/synthmed\/generated$/);
});

test('home search bars target people and browse datasets', async ({ page }) => {
  await loginViaApi(page, 'contributor@meddatahub.local');

  const peopleSearch = page.getByRole('search', { name: 'Search people' });
  await peopleSearch.getByRole('textbox').fill('aditya');
  await peopleSearch.getByRole('textbox').press('Enter');
  await expect(page).toHaveURL(/\/people\?q=aditya/);
  await expect(page.getByTestId('people-search').getByPlaceholder('Search by name or MDB public ID...')).toHaveValue('aditya');

  await page.getByTestId('topbar-browse-datasets').click();
  await expect(page).toHaveURL(/\/browse-datasets$/);
  const datasetInput = page.getByTestId('dataset-search-input');
  await datasetInput.fill('p');
  await expect(page.getByTestId('dataset-suggestions')).toBeVisible();
  const firstSuggestion = page.getByTestId('dataset-suggestion').first();
  await expect(firstSuggestion).toBeVisible();
  const suggestedTitle = (await firstSuggestion.locator('.dataset-suggestion-title').textContent())?.trim() ?? '';
  expect(suggestedTitle).toBeTruthy();
  await datasetInput.fill(suggestedTitle);
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page).toHaveURL(/\/browse-datasets\?q=/);
  const results = page.getByTestId('dataset-results');
  await expect(results).toBeVisible();
  await expect(page.getByTestId('dataset-result').first()).toContainText(suggestedTitle);
});

test('direct file upload creates a real shared ETL job', async ({ page }) => {
  test.setTimeout(180_000);
  const { token } = await loginViaApi(page, 'contributor@meddatahub.local');

  await page.getByTestId('home-upload-card').click();
  await expect(page).toHaveURL(/\/upload$/);
  await expect(page.locator('#geography')).toHaveCount(0);
  await expect(page.getByText('Intended AI research tasks')).toHaveCount(0);
  await expect(page.getByText('A data dictionary is available for this dataset.')).toHaveCount(0);
  await expect(page.getByText(/I confirm this file contains/)).toHaveCount(0);
  await page.locator('input[type="file"]').setInputFiles({
    name: 'playwright-direct.csv',
    mimeType: 'text/csv',
    buffer: DIRECT_CSV,
  });
  await expect(page.locator('.file-card')).toContainText('3 rows');
  await fillUploadMetadata(page, 'Fictional direct upload cohort');
  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();

  await expect(page.getByTestId('auto-etl-panel')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Uploading your dataset' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Uploaded successfully!' })).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText('Your dataset has been uploaded successfully.')).toBeVisible();
  await page.getByRole('button', { name: 'Done' }).click();
  await page.waitForURL(/\/(\?|&)uploaded=1/, { timeout: 120_000 });
  await expect(page.getByTestId('home-upload-acknowledgement')).toBeVisible();
  await expect(page.getByTestId('home-upload-acknowledgement')).toContainText('Dataset uploaded successfully');

  const { datasetId, jobId } = idsFromAcknowledgementUrl(page.url());
  expect(datasetId).toBeTruthy();
  expect(jobId).toBeTruthy();

  const jobResponse = await page.request.get(`${API_BASE}/etl/jobs/${jobId}`, { headers: authHeaders(token) });
  expect(jobResponse.status(), await jobResponse.text()).toBe(200);
  expect((await jobResponse.json()).status).toBe('Completed');

  const detailResponse = await page.request.get(`${API_BASE}/datasets/${datasetId}`, { headers: authHeaders(token) });
  expect(detailResponse.status(), await detailResponse.text()).toBe(200);
  expect((await detailResponse.json()).origin).toBe('Original');

  await page.goto('/repository');
  await expect(page.getByTestId(`repo-generate-${datasetId}`)).toBeVisible();
  await page.getByTestId(`repo-generate-${datasetId}`).click();
  await expect(page.getByTestId('synthmed-progress-modal')).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/synthmed\/generated\/[0-9a-f-]+$/, { timeout: 240_000 });
  const generatedId = page.url().split('/').pop() ?? '';
  expect(generatedId).toBeTruthy();
  await expect(page.getByTestId('generation-success')).toBeVisible();
});

test('repository source generation and generated upload share the ETL path', async ({ page }) => {
  test.setTimeout(300_000);
  const { token } = await loginViaApi(page, 'contributor@meddatahub.local');

  await page.getByTestId('home-synthetic-card').click();
  await expect(page).toHaveURL(/\/synthmed$/);
  await expect(page.getByTestId('synthmed-source-methods')).toBeVisible();
  await expect(page.getByTestId('synthmed-source-repository')).toBeVisible();
  await expect(page.getByTestId('synthmed-source-upload')).toBeVisible();
  await expect(page.getByTestId('synthmed-stepper')).toBeVisible();

  const sourceLink = page.locator('[data-testid^="select-dataset-"]').first();
  await expect(sourceLink).toBeVisible({ timeout: 20_000 });
  const sourceTestId = await sourceLink.getAttribute('data-testid');
  const sourceId = sourceTestId?.replace('select-dataset-', '') ?? '';
  expect(sourceId).toBeTruthy();
  await sourceLink.click();

  await expect(page).toHaveURL(new RegExp(`/synthmed/generate\\?datasetId=${sourceId}(?!.*versionId=)`));
  await expect(page.getByTestId('generate-source-summary')).toBeVisible();
  await expect(page.getByText('Ready to prepare')).toBeVisible();
  await expect(page.getByTestId('generate-automatic-summary')).not.toContainText('Analysing…');
  await expect(page.getByTestId('generate-automatic-summary')).toContainText('Medical Numerical Perturbation');
  await page.getByTestId('generate-advanced-settings').locator('summary').click();
  await page.locator('#synthmed-generation-strategy').selectOption('DistributionBased');
  await expect(page.getByTestId('generate-automatic-summary')).toContainText('Distribution-Based');
  await page.locator('#synthmed-generation-records').fill('1');
  await page.getByTestId('generate-primary-action').click();

  await expect(page.getByTestId('synthmed-progress-modal')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('heading', { name: /Generating synthetic data|Synthetic data generated successfully!/ })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Synthetic data generated successfully!' })).toBeVisible({
    timeout: 240_000,
  });
  await expect(page.getByText('Your synthetic dataset is ready.')).toBeVisible();
  await page.getByRole('button', { name: 'View generated dataset', exact: true }).click();
  await page.waitForURL(/\/synthmed\/generated\/[0-9a-f-]+$/, { timeout: 240_000 });
  const generatedId = page.url().split('/').pop() ?? '';
  expect(generatedId).toBeTruthy();
  await expect(page.getByTestId('generation-success')).toBeVisible();
  const generatedModel =
    (await page.getByTestId('generated-model-used').locator('.info-value').textContent())?.trim() ?? '';
  expect(['CTGAN', 'TVAE', 'GaussianCopula']).toContain(generatedModel);

  const autoDetailResponse = await page.request.get(`${API_BASE}/synthmed/generated/${generatedId}`, {
    headers: authHeaders(token),
  });
  expect(autoDetailResponse.status(), await autoDetailResponse.text()).toBe(200);
  const autoDetail = (await autoDetailResponse.json()) as {
    recordCount: number;
    generationStrategy: string;
    selectedModel: string;
    modelSelection?: { requestedModel?: string; selectedModel?: string; reason?: string };
  };
  expect(autoDetail.recordCount).toBe(1);
  expect(autoDetail.generationStrategy).toBe('DistributionBased');
  expect(autoDetail.selectedModel).toBe(generatedModel);
  expect(autoDetail.modelSelection?.requestedModel).toBe('AUTO');
  expect(autoDetail.modelSelection?.selectedModel).toBe(generatedModel);
  expect(autoDetail.modelSelection?.reason).toBeTruthy();

  await expect(page.getByTestId('generated-primary-actions').locator('button')).toHaveCount(3);
  await expect(page.getByTestId('generated-preview-action')).toContainText('PREVIEW');
  await expect(page.getByTestId('generated-download-action')).toContainText('DOWNLOAD');
  await expect(page.getByTestId('generated-upload-action')).toContainText('UPLOAD');
  await expect(page.getByTestId('generation-success')).toContainText('Not registered');

  await page.getByRole('link', { name: 'All generated datasets' }).click();
  await expect(page).toHaveURL(/\/synthmed\/generated$/);
  const generatedRow = page.getByTestId(`generated-row-${generatedId}`);
  await expect(generatedRow).toBeVisible();
  await expect(generatedRow).toContainText(generatedModel);
  await expect(generatedRow).toContainText('Not registered');
  await expect(page.getByTestId(`generated-row-upload-${generatedId}`)).toBeVisible();

  await page.getByTestId(`generated-row-upload-${generatedId}`).click();
  await expect(page).toHaveURL(new RegExp(`/upload\\?generatedId=${generatedId}`));
  await expect(page.getByTestId('upload-generated-banner')).toBeVisible();
  await expect(page.getByTestId('upload-generated-banner')).toContainText(generatedId);
  await expect(page.locator('input[type="file"]')).toHaveCount(0);
  await fillUploadMetadata(page, 'Fictional generated upload cohort');
  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();

  await expect(page.getByTestId('auto-etl-panel')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Uploading your dataset' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Uploaded successfully!' })).toBeVisible({ timeout: 120_000 });
  await page.getByRole('button', { name: 'Done' }).click();
  await page.waitForURL(/\/(\?|&)uploaded=1/, { timeout: 120_000 });
  await expect(page.getByTestId('home-upload-acknowledgement')).toBeVisible();

  const { datasetId: repositoryDatasetId } = idsFromAcknowledgementUrl(page.url());
  expect(repositoryDatasetId).toBeTruthy();

  const detailResponse = await page.request.get(`${API_BASE}/datasets/${repositoryDatasetId}`, {
    headers: authHeaders(token),
  });
  expect(detailResponse.status(), await detailResponse.text()).toBe(200);
  const detail = (await detailResponse.json()) as {
    origin: string;
    sourceGeneratedDatasetId: string | null;
    generationModel: string | null;
    provenance: { ingestionPath?: string; storage?: string };
  };
  expect(detail.origin).toBe('Synthetic');
  expect(detail.sourceGeneratedDatasetId).toBe(generatedId);
  expect(detail.generationModel).toBe(generatedModel);
  expect(detail.provenance.ingestionPath).toBe('shared-etl');
  expect(detail.provenance.storage).toBe('independent-copy');

  const generatedResponse = await page.request.get(`${API_BASE}/synthmed/generated`, {
    headers: authHeaders(token),
  });
  expect(generatedResponse.status(), await generatedResponse.text()).toBe(200);
  const generatedRows = (await generatedResponse.json()) as Array<{
    id: string;
    repositoryRegistrationStatus: string;
    repositoryDatasetId: string | null;
  }>;
  const generatedApiRow = generatedRows.find((row) => row.id === generatedId);
  expect(generatedApiRow).toBeTruthy();
  expect(generatedApiRow?.repositoryRegistrationStatus).toBe('In Repository ETL');
  expect(generatedApiRow?.repositoryDatasetId).toBe(repositoryDatasetId);

  await page.goto(`/synthmed/generated/${generatedId}`);
  await expect(page.getByTestId('generated-upload-action')).toBeDisabled();
  await expect(page.getByTestId('generated-registered-action')).toBeVisible();

  const versionsResponse = await page.request.get(`${API_BASE}/datasets/${repositoryDatasetId}/versions`, {
    headers: authHeaders(token),
  });
  expect(versionsResponse.status(), await versionsResponse.text()).toBe(200);
  const versions = (await versionsResponse.json()) as { versions?: Array<{ id: string }> };
  const versionId = versions.versions?.[0]?.id ?? '';
  expect(versionId).toBeTruthy();

  await page.goto(`/datasets/${repositoryDatasetId}/versions/${versionId}`);
  await expect(page.getByTestId(`version-generate-${versionId}`)).toBeVisible();
  await page.getByTestId(`version-generate-${versionId}`).click();
  await expect(page.getByTestId('synthmed-progress-modal')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('heading', { name: 'Generation could not be started' })).toBeVisible({
    timeout: 60_000,
  });
  await expect(
    page.getByTestId('synthmed-progress-modal').getByText('No modelable columns remain').first(),
  ).toBeVisible();
  await page.getByTestId('synthmed-progress-modal').getByRole('button', { name: 'Close', exact: true }).click();

  const datasetsResponse = await page.request.get(`${API_BASE}/datasets`, { headers: authHeaders(token) });
  expect(datasetsResponse.status(), await datasetsResponse.text()).toBe(200);
  const datasets = (await datasetsResponse.json()) as Array<{ id: string; title: string; recordCount: number }>;
  const multiRowDataset = datasets.find((dataset) => dataset.title === 'Adolescent Wellbeing Survey');
  expect(multiRowDataset?.id).toBeTruthy();
  const multiRowVersionsResponse = await page.request.get(
    `${API_BASE}/datasets/${multiRowDataset!.id}/versions`,
    { headers: authHeaders(token) },
  );
  expect(multiRowVersionsResponse.status(), await multiRowVersionsResponse.text()).toBe(200);
  const multiRowVersions = (await multiRowVersionsResponse.json()) as { versions?: Array<{ id: string }> };
  const multiRowVersionId = multiRowVersions.versions?.[0]?.id ?? '';
  expect(multiRowVersionId).toBeTruthy();

  await page.goto(`/datasets/${multiRowDataset!.id}/versions/${multiRowVersionId}`);
  await expect(page.getByTestId(`version-generate-${multiRowVersionId}`)).toBeVisible();
  await page.getByTestId(`version-generate-${multiRowVersionId}`).click();
  await expect(page).toHaveURL(/\/synthmed\/generated\/[0-9a-f-]+$/, { timeout: 240_000 });
  await expect(page.getByTestId('generation-success')).toBeVisible();
});

test('strict source-aligned strategy preserves one-to-one source rows in the browser', async ({ page }) => {
  test.setTimeout(300_000);
  const { token } = await loginViaApi(page, 'contributor@meddatahub.local');

  await page.getByTestId('home-synthetic-card').click();
  const sourceLink = page.locator('[data-testid^="select-dataset-"]').first();
  await expect(sourceLink).toBeVisible({ timeout: 20_000 });
  await sourceLink.click();

  await expect(page.getByTestId('generate-source-summary')).toBeVisible();
  await expect(page.getByTestId('generate-automatic-summary')).not.toContainText('Analysing…');
  await expect(page.getByTestId('generate-automatic-summary')).toContainText('Medical Numerical Perturbation');
  await expect(page.locator('#synthmed-generation-records')).toBeDisabled();
  await page.getByTestId('generate-primary-action').click();

  await expect(page.getByTestId('synthmed-progress-modal')).toBeVisible();
  await expect(page.getByRole('heading', { name: /Generating synthetic data|Synthetic data generated successfully!/ })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Synthetic data generated successfully!' })).toBeVisible({
    timeout: 240_000,
  });
  await page.getByRole('button', { name: 'View generated dataset', exact: true }).click();
  await page.waitForURL(/\/synthmed\/generated\/[0-9a-f-]+$/, { timeout: 240_000 });
  const generatedId = page.url().split('/').pop() ?? '';
  expect(generatedId).toBeTruthy();
  await expect(page.getByTestId('generation-success')).toContainText('Medical Numerical Perturbation');

  const detailResponse = await page.request.get(`${API_BASE}/synthmed/generated/${generatedId}`, {
    headers: authHeaders(token),
  });
  expect(detailResponse.status(), await detailResponse.text()).toBe(200);
  const detail = (await detailResponse.json()) as {
    generationStrategy: string;
    selectedModel: string;
    sourceDatasetId: string;
    recordCount: number;
    trainingConfig: { generationStrategy?: string };
    sourceIdentity: {
      verified: boolean;
      originalFilename: string;
      checksumSha256: string;
      recordCount: number;
      columnCount: number;
      firstRow: Record<string, { column: string; value: unknown }>;
    };
    artifactVerification: { status: string; storedPath: string; firstRowVerified: { passed: boolean } };
  };
  expect(detail.generationStrategy).toBe('StrictSourceAligned');
  expect(detail.selectedModel).toBe('MedicalNumericalPerturbation');
  expect(detail.trainingConfig.generationStrategy).toBe('StrictSourceAligned');
  expect(detail.sourceIdentity.verified).toBe(true);
  expect(detail.sourceIdentity.recordCount).toBe(detail.recordCount);
  expect(detail.artifactVerification.status).toBe('Passed');
  expect(detail.artifactVerification.firstRowVerified.passed).toBe(true);
  expect(detail.artifactVerification.storedPath).toContain(`generated/${generatedId}/`);

  const sourceResponse = await page.request.get(`${API_BASE}/synthmed/sources/${detail.sourceDatasetId}`, {
    headers: authHeaders(token),
  });
  expect(sourceResponse.status(), await sourceResponse.text()).toBe(200);
  const source = (await sourceResponse.json()) as {
    originalFilename: string;
    checksumSha256: string;
    rowCount: number;
    columnCount: number;
  };
  expect(source.originalFilename).toBe(detail.sourceIdentity.originalFilename);
  expect(source.checksumSha256).toBe(detail.sourceIdentity.checksumSha256);
  expect(source.rowCount).toBe(detail.sourceIdentity.recordCount);
  expect(source.columnCount).toBe(detail.sourceIdentity.columnCount);

  await expect(page.getByTestId('source-identity-verified')).toContainText('true');
  await expect(page.getByTestId('artifact-verification')).toContainText('Passed');

  const previewResponse = await page.request.get(`${API_BASE}/synthmed/generated/${generatedId}/preview?pageSize=10`, {
    headers: authHeaders(token),
  });
  expect(previewResponse.status(), await previewResponse.text()).toBe(200);
  const preview = (await previewResponse.json()) as { rows: Record<string, unknown>[] };
  const firstRow = preview.rows[0];
  const sourceGender = detail.sourceIdentity.firstRow.gender;
  const sourceAge = detail.sourceIdentity.firstRow.age;
  expect(String(firstRow[sourceGender.column])).toBe(String(sourceGender.value));
  expect(Number(firstRow[sourceAge.column])).toBe(Number(sourceAge.value));

  const downloadResponse = await page.request.get(
    `${API_BASE}/synthmed/generated/${generatedId}/download?file_format=CSV`,
    { headers: authHeaders(token) },
  );
  expect(downloadResponse.status(), await downloadResponse.text()).toBe(200);
  const csvLines = (await downloadResponse.text()).trim().split(/\r?\n/);
  expect(csvLines.length - 1).toBe(detail.recordCount);
  const header = csvLines[0].split(',');
  const downloadedFirst = csvLines[1].split(',');
  expect(downloadedFirst[header.indexOf(sourceGender.column)]).toBe(String(sourceGender.value));
  expect(Number(downloadedFirst[header.indexOf(sourceAge.column)])).toBe(Number(sourceAge.value));
});
