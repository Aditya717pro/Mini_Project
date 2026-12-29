import { expect, test, type Page } from '@playwright/test';
import { API_BASE, authHeaders, loginViaApi, PASSWORD, registerViaApi, uploadEtlCsv } from './helpers';

async function fillUploadMetadata(page: Page, title: string) {
  await page.locator('#title').fill(title);
  await page.locator('#domain').fill("Women's health");
  await page.locator('#ageRange').fill('18-90 years');
}

test('upload form validates required fields, focuses first invalid, and keeps description optional', async ({ page }) => {
  const created = await registerViaApi(page, 'upload-validation');
  await page.goto('/upload');
  await page.evaluate(() => sessionStorage.removeItem('meddatahub.activeEtlJobId'));
  await expect(page.getByRole('heading', { name: 'Upload to Repository' })).toBeVisible();
  await expect(page.locator('label[for="description"]')).not.toContainText('*');

  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();
  await expect(page.locator('#file-error')).toHaveText('Select and validate a dataset file first.');
  await expect(page.locator('#title-error')).toHaveText('Provide a dataset title of at least 4 characters.');
  await expect(page.locator('#domain-error')).toHaveText('Choose a medical domain.');
  await expect(page.locator('#ageRange-error')).toHaveText('State the age range covered by the dataset.');
  await expect(page.locator('[data-testid="upload-file-field"]')).toBeFocused();

  await page.locator('input[type="file"]').setInputFiles({
    name: 'upload-validation.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('Age,Outcome\n34,stable\n41,review\n', 'utf8'),
  });
  await expect(page.locator('#file-error')).toHaveCount(0);
  await expect(page.locator('.file-card')).toContainText('2 rows');

  await page.locator('#title').fill('');
  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();
  await expect(page.locator('#title')).toBeFocused();
  await expect(page.locator('#title-error')).toBeVisible();
  await expect(page.locator('#file-error')).toHaveCount(0);

  await page.locator('#title').fill('Validation cohort');
  await expect(page.locator('#title-error')).toHaveCount(0);
  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();
  await expect(page.locator('#domain')).toBeFocused();
  await expect(page.locator('#domain-error')).toBeVisible();

  await page.locator('#domain').fill("Women's health");
  await expect(page.locator('#domain-error')).toHaveCount(0);
  await page.locator('#ageRange').fill('18-65 years');
  await expect(page.locator('#ageRange-error')).toHaveCount(0);

  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();
  await expect(page.getByTestId('auto-etl-panel')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Uploaded successfully!' })).toBeVisible({ timeout: 120_000 });

  await page.goto('/repository');
  const row = page.locator('[data-testid^="repository-row-"]').filter({ hasText: 'Validation cohort' }).first();
  await expect(row).toBeVisible();

  await page.goto('/upload');
  await page.locator('input[type="file"]').setInputFiles({
    name: 'upload-description.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('Age,Outcome\n50,stable\n52,review\n', 'utf8'),
  });
  await fillUploadMetadata(page, 'Validation cohort with description');
  await page.locator('#description').fill('Optional description supplied by uploader.');
  await page.getByRole('button', { name: 'Upload to Repository' }).last().click();
  await expect(page.getByRole('heading', { name: 'Uploaded successfully!' })).toBeVisible({ timeout: 120_000 });
  await page.goto('/repository');
  await expect(page.getByText('Validation cohort with description')).toBeVisible();
});

test('repository dataset deletion requires exact confirmation, refreshes state, and shows real backend errors', async ({ page }) => {
  const created = await registerViaApi(page, 'repo-delete');
  const other = await registerViaApi(page, 'repo-delete-other');
  const keep = await uploadEtlCsv(page, created.token, { title: 'Dataset to keep', description: null });
  const target = await uploadEtlCsv(page, created.token, { title: 'Dataset to delete', description: null });

  await loginViaApi(page, created.email, PASSWORD);
  await page.goto('/repository');
  const targetRow = page.getByTestId(`repository-row-${target.datasetId}`);
  const keepRow = page.getByTestId(`repository-row-${keep.datasetId}`);
  await expect(page.getByTestId(`repo-delete-${keep.datasetId}`)).toBeVisible();
  await expect(targetRow).toBeVisible();
  await expect(keepRow).toBeVisible();
  const initialCount = Number((await page.locator('.result-bar').innerText()).match(/(\d+) datasets? found/)?.[1]);

  await page.getByTestId(`repo-delete-${target.datasetId}`).click();
  await expect(page.getByTestId('repo-delete-dialog')).toBeVisible();
  await page.getByTestId('repo-delete-yes').click();
  await expect(page.getByTestId('repo-delete-submit')).toBeDisabled();
  await page.getByTestId('repo-delete-confirmation-input').fill('DELETE');
  await expect(page.getByTestId('repo-delete-submit')).toBeDisabled();
  await page.getByTestId('repo-delete-confirmation-input').fill('delete');
  await expect(page.getByTestId('repo-delete-submit')).toBeEnabled();

  await page.route(`**/api/v1/datasets/${target.datasetId}`, async (route) => {
    if (route.request().method() !== 'DELETE') {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 500,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Injected delete failure: storage unavailable' }),
    });
  });

  await page.getByTestId('repo-delete-submit').click();
  await expect(page.getByTestId('repo-delete-dialog')).toContainText('Injected delete failure: storage unavailable');
  await expect(targetRow).toBeVisible();
  await page.getByTestId('repo-delete-dialog').getByRole('button', { name: 'Back' }).click();
  await page.getByTestId('repo-delete-dialog').getByRole('button', { name: 'Cancel' }).click();
  await page.unroute(`**/api/v1/datasets/${target.datasetId}`);

  await page.getByTestId(`repo-delete-${target.datasetId}`).click();
  await page.getByTestId('repo-delete-yes').click();
  await page.getByTestId('repo-delete-confirmation-input').fill('delete');
  await page.getByTestId('repo-delete-submit').click();
  await expect(page.getByTestId(`repository-row-${target.datasetId}`)).toHaveCount(0);
  await expect(keepRow).toBeVisible();
  await expect(page.locator('.result-bar')).toContainText(`${initialCount - 1} dataset`);

  await page.reload();
  await expect(page.getByTestId(`repository-row-${target.datasetId}`)).toHaveCount(0);
  await expect(page.getByTestId(`repository-row-${keep.datasetId}`)).toBeVisible();

  const detail = await page.request.get(`${API_BASE}/datasets/${target.datasetId}`, {
    headers: authHeaders(created.token),
  });
  expect(detail.status()).toBe(404);

  await loginViaApi(page, other.email, PASSWORD);
  await page.goto('/repository');
  await expect(page.getByTestId(`repo-delete-${keep.datasetId}`)).toHaveCount(0);
});
