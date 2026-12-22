import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outDir = path.join(frontendDir, '.test-dist-upload-reliability');
const tsconfigPath = path.join(frontendDir, '.test-tsconfig.upload-reliability.json');

const tsconfig = {
  compilerOptions: {
    target: 'ES2020',
    module: 'ESNext',
    moduleResolution: 'Bundler',
    lib: ['ES2020', 'DOM', 'DOM.Iterable'],
    strict: true,
    skipLibCheck: true,
    noEmit: false,
    allowImportingTsExtensions: false,
    outDir: '.test-dist-upload-reliability',
    rootDir: 'src',
    types: [],
  },
  files: [
    'src/lib/api.ts',
    'src/lib/uploadProgress.ts',
    'src/lib/uploadReliability.ts',
    'src/vite-env.d.ts',
  ],
};

fs.rmSync(outDir, { recursive: true, force: true });
fs.writeFileSync(tsconfigPath, JSON.stringify(tsconfig, null, 2));

let passed = 0;
const test = async (name, fn) => {
  await fn();
  passed += 1;
  console.log(`PASS ${name}`);
};

try {
  execFileSync(
    process.execPath,
    [path.join(frontendDir, 'node_modules', 'typescript', 'bin', 'tsc'), '-p', tsconfigPath],
    { cwd: frontendDir, stdio: 'inherit' },
  );

  const helper = await import(pathToFileURL(path.join(outDir, 'lib', 'uploadReliability.js')).href);
  const apiModule = await import(pathToFileURL(path.join(outDir, 'lib', 'api.js')).href);
  const progress = await import(pathToFileURL(path.join(outDir, 'lib', 'uploadProgress.js')).href);

  globalThis.window = {
    localStorage: { getItem: () => null, setItem: () => undefined, clear: () => undefined },
    dispatchEvent: () => undefined,
  };

  await test('successful upload followed by successful job fetch keeps IDs and job', async () => {
    let uploadCalls = 0;
    let fetchCalls = 0;
    const outcome = await helper.completeUpload({
      upload: async () => {
        uploadCalls += 1;
        return { record: { id: 'dataset-1' }, jobId: 'job-1' };
      },
      fetchJob: async (jobId) => {
        fetchCalls += 1;
        return { id: jobId, status: 'Queued', rowsIn: 101766, rowsOut: 0 };
      },
    });
    assert.equal(uploadCalls, 1);
    assert.equal(fetchCalls, 1);
    assert.equal(outcome.completion.datasetId, 'dataset-1');
    assert.equal(outcome.completion.jobId, 'job-1');
    assert.equal(outcome.completion.job?.status, 'Queued');
    assert.equal(outcome.completion.statusFetchError, null);
    assert.equal(outcome.completion.statusFetchStatus, null);
  });

  await test('successful upload followed by failed initial job fetch does not fail upload', async () => {
    let uploadCalls = 0;
    let fetchCalls = 0;
    const outcome = await helper.completeUpload({
      upload: async () => {
        uploadCalls += 1;
        return { record: { id: 'dataset-2' }, jobId: 'job-2' };
      },
      fetchJob: async () => {
        fetchCalls += 1;
        throw new TypeError('Failed to fetch');
      },
    });
    assert.equal(uploadCalls, 1);
    assert.equal(fetchCalls, 1);
    assert.equal(outcome.completion.datasetId, 'dataset-2');
    assert.equal(outcome.completion.jobId, 'job-2');
    assert.equal(outcome.completion.job, null);
    assert.match(outcome.completion.statusFetchError, /Failed to fetch/);
  });

  await test('later successful status fetch recovers without another upload', async () => {
    const failed = await helper.completeUpload({
      upload: async () => ({ record: { id: 'dataset-3' }, jobId: 'job-3' }),
      fetchJob: async () => {
        throw new TypeError('Failed to fetch');
      },
    });
    const recovered = helper.applyRecoveredJobStatus(failed.completion, {
      id: 'job-3',
      status: 'Processing',
      currentStage: 'transform',
    });
    assert.equal(recovered.datasetId, 'dataset-3');
    assert.equal(recovered.jobId, 'job-3');
    assert.equal(recovered.statusFetchError, null);
    assert.equal(recovered.statusFetchStatus, null);
    assert.equal(recovered.job?.status, 'Processing');
  });

  await test('actual upload failure propagates (no success state is produced)', async () => {
    let uploadCalls = 0;
    let fetchCalls = 0;
    await assert.rejects(
      helper.completeUpload({
        upload: async () => {
          uploadCalls += 1;
          throw new Error('422: Invalid metadata');
        },
        fetchJob: async () => {
          fetchCalls += 1;
          return { id: 'unexpected' };
        },
      }),
      /Invalid metadata/,
    );
    assert.equal(uploadCalls, 1);
    assert.equal(fetchCalls, 0);
  });

  await test('upsertById does not duplicate dataset or job records', async () => {
    const datasets = helper.upsertById([{ id: 'dataset-a' }, { id: 'dataset-b' }], { id: 'dataset-a', new: true });
    const jobs = helper.upsertById([{ id: 'job-a' }], { id: 'job-a', status: 'Queued' });
    assert.equal(datasets.length, 2);
    assert.equal(datasets[0].new, true);
    assert.equal(jobs.length, 1);
    assert.equal(jobs[0].status, 'Queued');
  });

  await test('modal distinguishes status-fetch failure from upload failure', async () => {
    const statusCopy = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: 'ETL status for job job-4 is temporarily unavailable: Failed to fetch',
      uploadError: '',
      formatCount: (value) => value.toLocaleString('en-US'),
    });
    assert.match(statusCopy.title, /Upload saved/);
    assert.doesNotMatch(statusCopy.title, /could not be completed/);
    assert.match(statusCopy.subtitle, /were created/);
    assert.equal(statusCopy.error, '');

    const failureCopy = helper.uploadModalCopy({
      stage: 'failed',
      job: null,
      statusFetchError: '',
      uploadError: '422: Invalid metadata',
    });
    assert.match(failureCopy.title, /Upload could not be completed/);
    assert.equal(failureCopy.error, '422: Invalid metadata');
  });

  await test('network errors are actionable and preserve the underlying message', async () => {
    const message = helper.describeNetworkFailure(
      new TypeError('Failed to fetch'),
      'http://127.0.0.1:8000/api/v1/etl/jobs/job-5',
    );
    assert.match(message, /Cannot reach the MedDataHub backend/);
    assert.match(message, /Failed to fetch/);
    assert.match(message, /API server is running/);
  });

  await test('api.getJob wraps transport failures without inventing an HTTP status', async () => {
    globalThis.fetch = async () => {
      throw new TypeError('Failed to fetch');
    };
    await assert.rejects(
      apiModule.api.getJob('job-6'),
      (error) => {
        assert.ok(error instanceof apiModule.ApiError);
        assert.equal(error.status, 0);
        assert.match(error.message, /Cannot reach the MedDataHub backend/);
        assert.match(error.message, /Failed to fetch/);
        return true;
      },
    );
  });

  await test('api.getJob preserves HTTP status codes and backend detail', async () => {
    globalThis.fetch = async () => ({
      ok: false,
      status: 422,
      statusText: 'Unprocessable Entity',
      json: async () => ({ detail: 'Invalid metadata' }),
    });
    await assert.rejects(
      apiModule.api.getJob('job-7'),
      (error) => {
        assert.ok(error instanceof apiModule.ApiError);
        assert.equal(error.status, 422);
        assert.equal(error.message, 'Invalid metadata');
        return true;
      },
    );
  });

  await test('ETL status errors distinguish transport failures from HTTP 403/404', async () => {
    const network = helper.describeStatusFetchFailure('job-8', new TypeError('Failed to fetch'));
    assert.match(network, /temporarily unavailable/i);
    assert.match(network, /Failed to fetch/);

    const wrappedNetwork = helper.describeStatusFetchFailure(
      'job-9',
      new apiModule.ApiError(0, helper.describeNetworkFailure(new TypeError('Failed to fetch'))),
    );
    assert.match(wrappedNetwork, /temporarily unavailable/i);
    assert.doesNotMatch(wrappedNetwork, /HTTP \d/);

    const forbidden = helper.describeStatusFetchFailure(
      'job-10',
      new apiModule.ApiError(403, 'No access to this ETL job'),
    );
    assert.match(forbidden, /permission denied/i);
    assert.match(forbidden, /HTTP 403/);
    assert.match(forbidden, /No access to this ETL job/);
    assert.doesNotMatch(forbidden, /temporarily unavailable/i);

    const notFound = helper.describeStatusFetchFailure(
      'job-11',
      new apiModule.ApiError(404, 'Job not found'),
    );
    assert.match(notFound, /not found/i);
    assert.match(notFound, /HTTP 404/);
    assert.match(notFound, /Job not found/);
    assert.doesNotMatch(notFound, /temporarily unavailable/i);

    assert.equal(helper.statusFetchHttpStatus(new apiModule.ApiError(403, 'Forbidden')), 403);
    assert.equal(helper.statusFetchHttpStatus(new apiModule.ApiError(0, 'Network')), null);
    assert.equal(helper.statusFetchHttpStatus(new TypeError('Failed to fetch')), null);
  });

  await test('HTTP 403/404 status-fetch errors do not fail the committed upload', async () => {
    const cases = [
      { status: 403, detail: 'No access to this ETL job' },
      { status: 404, detail: 'ETL job record not found' },
    ];

    for (const { status, detail } of cases) {
      let uploadCalls = 0;
      let fetchCalls = 0;
      const outcome = await helper.completeUpload({
        upload: async () => {
          uploadCalls += 1;
          return { record: { id: `dataset-${status}` }, jobId: `job-${status}` };
        },
        fetchJob: async () => {
          fetchCalls += 1;
          throw new apiModule.ApiError(status, detail);
        },
      });

      assert.equal(uploadCalls, 1);
      assert.equal(fetchCalls, 1);
      assert.equal(outcome.completion.datasetId, `dataset-${status}`);
      assert.equal(outcome.completion.jobId, `job-${status}`);
      assert.equal(outcome.completion.job, null);
      assert.equal(outcome.completion.statusFetchStatus, status);
      assert.match(outcome.completion.statusFetchError, new RegExp(`HTTP ${status}`));
      assert.ok(outcome.completion.statusFetchError.includes(detail));
      assert.doesNotMatch(outcome.completion.statusFetchError, /temporarily unavailable/i);
    }
  });

  await test('api.getJob preserves 403/404 status codes and backend detail', async () => {
    const cases = [
      { status: 403, statusText: 'Forbidden', detail: 'No access to this ETL job' },
      { status: 404, statusText: 'Not Found', detail: 'ETL job record not found' },
    ];

    for (const { status, statusText, detail } of cases) {
      const jobId = `job-http-${status}`;
      globalThis.fetch = async () => ({
        ok: false,
        status,
        statusText,
        json: async () => ({ detail }),
      });

      await assert.rejects(
        apiModule.api.getJob(jobId),
        (error) => {
          assert.ok(error instanceof apiModule.ApiError);
          assert.equal(error.status, status);
          assert.equal(error.message, detail);
          const message = helper.describeStatusFetchFailure(jobId, error);
          assert.match(message, new RegExp(`HTTP ${status}`));
          assert.ok(message.includes(detail));
          return true;
        },
      );
    }
  });

  await test('upload modal shows permission/not-found copy instead of temporary-unavailable copy', async () => {
    const forbidden = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: helper.describeStatusFetchFailure(
        'job-12',
        new apiModule.ApiError(403, 'No access to this ETL job'),
      ),
      statusFetchStatus: 403,
      uploadError: '',
    });
    assert.match(forbidden.title, /permission denied/i);
    assert.doesNotMatch(forbidden.title, /temporarily unavailable/i);
    assert.match(forbidden.detail, /HTTP 403/);
    assert.match(forbidden.detail, /No access to this ETL job/);

    const notFound = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: helper.describeStatusFetchFailure(
        'job-13',
        new apiModule.ApiError(404, 'ETL job record not found'),
      ),
      statusFetchStatus: 404,
      uploadError: '',
    });
    assert.match(notFound.title, /not found/i);
    assert.doesNotMatch(notFound.title, /temporarily unavailable/i);
    assert.match(notFound.detail, /HTTP 404/);

    const network = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: helper.describeStatusFetchFailure('job-14', new TypeError('Failed to fetch')),
      statusFetchStatus: null,
      uploadError: '',
    });
    assert.match(network.title, /temporarily unavailable/i);
    assert.match(network.detail, /Failed to fetch/);
  });

  await test('synchronous submission guard blocks rapid duplicate upload POSTs', async () => {
    const guard = helper.createSubmissionGuard();
    let uploadPosts = 0;
    const submit = () =>
      helper.runGuardedSubmission(guard, async () => {
        uploadPosts += 1;
        await Promise.resolve();
        return 'uploaded';
      });

    const results = await Promise.all([submit(), submit(), submit()]);
    assert.equal(uploadPosts, 1);
    assert.deepEqual(
      results.map((result) => result.started),
      [true, false, false],
    );
    assert.equal(results[0].result, 'uploaded');
    assert.equal(guard.isActive(), false);
  });

  await test('submission guard releases after upload failure for a later attempt', async () => {
    const guard = helper.createSubmissionGuard();
    let uploadPosts = 0;

    await assert.rejects(
      helper.runGuardedSubmission(guard, async () => {
        uploadPosts += 1;
        throw new apiModule.ApiError(422, 'Invalid metadata');
      }),
      /Invalid metadata/,
    );
    assert.equal(guard.isActive(), false);

    const retry = await helper.runGuardedSubmission(guard, async () => {
      uploadPosts += 1;
      return 'uploaded';
    });
    assert.equal(retry.started, true);
    assert.equal(retry.result, 'uploaded');
    assert.equal(uploadPosts, 2);
  });

  await test('combined upload percentage reflects real transfer and ETL phases', async () => {
    assert.equal(progress.combinedUploadPercent(0, 0), 0);
    assert.equal(progress.combinedUploadPercent(50, 0), 18);
    assert.equal(progress.combinedUploadPercent(100, 0), 35);
    assert.equal(progress.combinedUploadPercent(100, 50), 68);
    assert.equal(progress.combinedUploadPercent(100, 100), 100);
    assert.equal(progress.combinedUploadPercent(150, -10), 35);
    assert.equal(progress.transferPhasePercent(null), 0);
    assert.equal(progress.pipelinePhasePercent(undefined), 0);
  });

  await test('upload modal labels the active transfer phase correctly', async () => {
    const uploading = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: null,
      uploadError: '',
      transferPercent: 42,
    });
    assert.equal(uploading.stageLabel, 'Uploading file');

    const registering = helper.uploadModalCopy({
      stage: 'running',
      job: null,
      statusFetchError: null,
      uploadError: '',
      transferPercent: 100,
    });
    assert.equal(registering.stageLabel, 'Registering dataset');

    const etl = helper.uploadModalCopy({
      stage: 'running',
      job: { id: 'job-15', status: 'Profiling' },
      statusFetchError: null,
      uploadError: '',
      transferPercent: 100,
    });
    assert.equal(etl.stageLabel, 'Profiling medical columns');
  });

  console.log(`\n${passed} upload-reliability tests passed.`);
} finally {
  fs.rmSync(outDir, { recursive: true, force: true });
  fs.rmSync(tsconfigPath, { force: true });
}
