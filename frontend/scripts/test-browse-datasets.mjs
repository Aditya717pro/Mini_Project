import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const page = readFileSync(new URL('../src/pages/BrowseDatasets.tsx', import.meta.url), 'utf8');

// Browse must cover every dataset visible to the signed-in user (owner/admin/Available
// per GET /api/v1/datasets/), with an opt-in Open-access-only filter.
assert.match(page, /const searchableDatasets = useMemo\(/);
assert.doesNotMatch(
  page,
  /datasets\.filter\(\(dataset\) => dataset\.access === 'Open' && dataset\.status === 'Available'\),\s*\[datasets\],/,
  'Browse must not restrict the default dataset list to Open + Available records.',
);
assert.match(page, /openOnly\s*\?\s*datasets\.filter\(\(dataset\) => dataset\.access === 'Open' && dataset\.status === 'Available'\)/);
assert.match(page, /data-testid="dataset-open-only"/);
assert.match(page, /<AccessBadge access=\{dataset\.access\} \/>/);
assert.match(page, /<StatusBadge status=\{dataset\.status\} \/>/);
assert.match(page, /Visible to your account/);
assert.match(page, /<Link to=\{`\/datasets\/\$\{dataset\.id\}`\}>/);

console.log('Browse datasets checks passed.');
