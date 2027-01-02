import { expect, test, type Browser, type Page } from '@playwright/test';
import {
  API_BASE,
  approveDatasetAsAdmin,
  authHeaders,
  completeEtlJob,
  registerViaApi,
  uploadEtlCsv,
} from './helpers';

const WEB_BASE = process.env.E2E_WEB_BASE_URL ?? API_BASE.replace(/\/api\/v1$/, '');

const newAppPage = async (browser: Browser) => {
  const context = await browser.newContext({ baseURL: WEB_BASE });
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: WEB_BASE });
  const page = await context.newPage();
  return { context, page };
};

const fetchProfile = async (page: Page, token: string, publicUserId: string) => {
  const response = await page.request.get(`${API_BASE}/users/${publicUserId}`, {
    headers: authHeaders(token),
  });
  expect(response.status(), await response.text()).toBe(200);
  return response.json();
};

const relationIds = async (
  page: Page,
  token: string,
  publicUserId: string,
  kind: 'followers' | 'following',
) => {
  const response = await page.request.get(`${API_BASE}/users/${publicUserId}/${kind}`, {
    headers: authHeaders(token),
  });
  expect(response.status(), await response.text()).toBe(200);
  const body = (await response.json()) as { items: Array<{ publicUserId: string }> };
  return body.items.map((item) => item.publicUserId);
};

const expectCounts = async (
  page: Page,
  token: string,
  publicUserId: string,
  followersCount: number,
  followingCount: number,
) => {
  const profile = await fetchProfile(page, token, publicUserId);
  expect(profile).toMatchObject({ followersCount, followingCount });
};

test('completes A follows B and B follows back with independent directed relationships', async ({ browser }) => {
  const userAPage = await newAppPage(browser);
  const userBPage = await newAppPage(browser);
  const signupPage = await newAppPage(browser);
  try {
    await signupPage.page.goto('/');
    await signupPage.page.getByRole('button', { name: /Register as a contributor/ }).click();
    await expect(signupPage.page.getByRole('heading', { name: 'Create a contributor account' })).toBeVisible();
    const signupText = (await signupPage.page.locator('body').innerText()).toLowerCase();
    for (const forbidden of [
      'unique id',
      'public id',
      'public user id',
      'id generation',
      'generated id',
      'mdb-',
      'choose your own',
      'create your own',
    ]) {
      expect(signupText, `signup page must not mention ${forbidden}`).not.toContain(forbidden);
    }
    const fieldNames = await signupPage.page.locator('#register-form input').evaluateAll(
      (nodes) => nodes.map((node) => (node.getAttribute('name') ?? '').toLowerCase()),
    );
    expect(fieldNames.some((name) => name.includes('id'))).toBe(false);

    const userA = await registerViaApi(userAPage.page, 'follow-user-a', 'Alice Researcher');
    const userB = await registerViaApi(userBPage.page, 'follow-user-b', 'Bob Researcher');
    expect(userA.fullName).toBe('Alice Researcher');
    expect(userB.fullName).toBe('Bob Researcher');
    expect(await fetchProfile(userAPage.page, userA.token, userA.publicUserId)).toMatchObject({
      publicUserId: userA.publicUserId,
      fullName: userA.fullName,
      followersCount: 0,
      followingCount: 0,
      isFollowing: false,
      isFollowedByTarget: false,
    });
    expect(await fetchProfile(userBPage.page, userB.token, userB.publicUserId)).toMatchObject({
      publicUserId: userB.publicUserId,
      fullName: userB.fullName,
      followersCount: 0,
      followingCount: 0,
      isFollowing: false,
      isFollowedByTarget: false,
    });

    await userAPage.page.goto('/people');
    const search = userAPage.page.getByPlaceholder('Search by name or MDB public ID...');
    await search.fill(userB.fullName);
    let row = userAPage.page.locator('.people-row').filter({ hasText: userB.publicUserId });
    await expect(row).toBeVisible();
    await expect(row.locator('a.people-name')).toHaveText(userB.fullName);

    await search.fill('Bob');
    row = userAPage.page.locator('.people-row').filter({ hasText: userB.publicUserId });
    await expect(row).toBeVisible();

    await search.fill(userB.publicUserId);
    row = userAPage.page.locator('.people-row').filter({ hasText: userB.publicUserId });
    await expect(row).toBeVisible();
    await row.locator('a.people-name').click();
    await expect(userAPage.page).toHaveURL(`/users/${userB.publicUserId}`);
    await expect(userAPage.page.getByRole('button', { name: 'Follow', exact: true })).toBeVisible();

    await userAPage.page.getByRole('button', { name: 'Follow', exact: true }).click();
    await expect(userAPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    expect(await relationIds(userAPage.page, userA.token, userB.publicUserId, 'followers')).toEqual([userA.publicUserId]);
    expect(await relationIds(userAPage.page, userA.token, userA.publicUserId, 'following')).toEqual([userB.publicUserId]);
    expect(await relationIds(userAPage.page, userA.token, userA.publicUserId, 'followers')).toEqual([]);
    expect(await relationIds(userAPage.page, userA.token, userB.publicUserId, 'following')).toEqual([]);
    await expectCounts(userAPage.page, userA.token, userA.publicUserId, 0, 1);
    await expectCounts(userBPage.page, userB.token, userB.publicUserId, 1, 0);

    await userBPage.page.goto(`/users/${userB.publicUserId}`);
    await userBPage.page.getByRole('tab', { name: /Followers/ }).click();
    const followerRow = userBPage.page.locator('.people-row').filter({ hasText: userA.publicUserId });
    await expect(followerRow).toBeVisible();
    await expect(followerRow.locator('a.people-name')).toHaveText(userA.fullName);
    await followerRow.locator('a.people-name').click();
    await expect(userBPage.page).toHaveURL(`/users/${userA.publicUserId}`);
    await expect(userBPage.page.getByRole('tab', { name: /Public datasets/ })).toBeVisible();
    await expect(userBPage.page.getByRole('button', { name: 'Follow Back', exact: true })).toBeVisible();

    await userBPage.page.getByRole('button', { name: 'Follow Back', exact: true }).click();
    await expect(userBPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    await expectCounts(userAPage.page, userA.token, userA.publicUserId, 1, 1);
    await expectCounts(userBPage.page, userB.token, userB.publicUserId, 1, 1);
    expect(await fetchProfile(userBPage.page, userB.token, userA.publicUserId)).toMatchObject({
      isFollowing: true,
      isFollowedByTarget: true,
    });
    expect(await relationIds(userBPage.page, userB.token, userA.publicUserId, 'followers')).toEqual([userB.publicUserId]);
    expect(await relationIds(userBPage.page, userB.token, userB.publicUserId, 'following')).toEqual([userA.publicUserId]);

    await userBPage.page.goto(`/users/${userB.publicUserId}`);
    await userBPage.page.getByRole('tab', { name: /Following/ }).click();
    await expect(
      userBPage.page.locator('.people-row').filter({ hasText: userA.publicUserId }),
    ).toBeVisible();
    await userAPage.page.goto(`/users/${userA.publicUserId}`);
    await userAPage.page.getByRole('tab', { name: /Followers/ }).click();
    await expect(
      userAPage.page.locator('.people-row').filter({ hasText: userB.publicUserId }),
    ).toBeVisible();

    await userAPage.page.goto(`/users/${userB.publicUserId}`);
    await expect(userAPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    await userAPage.page.reload();
    await expect(userAPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    await userBPage.page.goto(`/users/${userA.publicUserId}`);
    await expect(userBPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    await userBPage.page.reload();
    await expect(userBPage.page.getByRole('button', { name: 'Following', exact: true })).toBeVisible();
    await expectCounts(userAPage.page, userA.token, userA.publicUserId, 1, 1);
    await expectCounts(userBPage.page, userB.token, userB.publicUserId, 1, 1);

    for (const { page, account } of [
      { page: userAPage.page, account: userA },
      { page: userBPage.page, account: userB },
    ]) {
      await page.goto('/profile');
      await expect(page.locator('.gh-public-id')).toContainText(account.publicUserId);
      const copyButton = page.getByRole('button', { name: 'Copy ID', exact: true });
      await expect(copyButton).toBeVisible();
      await page.bringToFront();
      await copyButton.click();
      await expect(copyButton).toContainText('Copied');
      await expect
        .poll(() => page.evaluate(() => navigator.clipboard.readText()))
        .toBe(account.publicUserId);
    }
  } finally {
    await userAPage.context.close();
    await userBPage.context.close();
    await signupPage.context.close();
  }
});

test('searches by public ID and follows another registered user', async ({ browser }) => {
  const owner = await newAppPage(browser);
  const viewer = await newAppPage(browser);
  try {
    const ownerAccount = await registerViaApi(owner.page, 'social-owner');
    const viewerAccount = await registerViaApi(viewer.page, 'social-viewer');

    await viewer.page.goto('/people');
    await viewer.page.getByPlaceholder('Search by name or MDB public ID...').fill(ownerAccount.publicUserId);

    const row = viewer.page.locator('.people-row').filter({ hasText: ownerAccount.publicUserId });
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Follow', exact: true }).click();
    await expect(row.getByRole('button', { name: 'Following', exact: true })).toBeVisible();

    const status = await viewer.page.request.get(
      `${API_BASE}/users/${ownerAccount.publicUserId}/follow-status`,
      { headers: authHeaders(viewerAccount.token) },
    );
    expect(status.status(), await status.text()).toBe(200);
    expect(await status.json()).toMatchObject({ isFollowing: true, followersCount: 1 });

    await row.locator('a.people-name').click();
    await expect(viewer.page).toHaveURL(`/users/${ownerAccount.publicUserId}`);
    await expect(viewer.page.locator('.public-profile-id')).toContainText(ownerAccount.publicUserId);
  } finally {
    await owner.context.close();
    await viewer.context.close();
  }
});

test('publishes a processed dataset and lets another user download it', async ({ browser }) => {
  const owner = await newAppPage(browser);
  const viewer = await newAppPage(browser);
  try {
    const ownerAccount = await registerViaApi(owner.page, 'visibility-owner');
    const { datasetId, jobId } = await uploadEtlCsv(owner.page, ownerAccount.token);
    await completeEtlJob(owner.page, ownerAccount.token, jobId);
    await approveDatasetAsAdmin(owner.page, datasetId);

    const viewerAccount = await registerViaApi(viewer.page, 'visibility-viewer');
    await viewer.page.goto(`/datasets/${datasetId}`);
    await expect(viewer.page.getByText('Private Repository')).toBeVisible();
    await expect(viewer.page.getByRole('button', { name: 'Download', exact: true })).toHaveCount(0);

    const visibility = await owner.page.request.patch(
      `${API_BASE}/datasets/${datasetId}/visibility`,
      { headers: authHeaders(ownerAccount.token), data: { isPublic: true } },
    );
    expect(visibility.status(), await visibility.text()).toBe(200);
    expect((await visibility.json()).isPublic).toBe(true);

    await viewer.page.reload();
    await expect(viewer.page.getByTestId('dataset-visibility-badge')).toContainText('Public');
    const downloadPromise = viewer.page.waitForEvent('download');
    await viewer.page.getByRole('button', { name: 'Download', exact: true }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/\.csv$/);
  } finally {
    await owner.context.close();
    await viewer.context.close();
  }
});
