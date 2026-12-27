import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { formatPercentagePoints, formatSimilarityPercent } from '../src/lib/format.ts';

// Condition satisfaction and other 0-100 percentage-point values must be converted exactly once.
assert.equal(formatPercentagePoints(0), '0.0%');
assert.equal(formatPercentagePoints(50), '50.0%');
assert.equal(formatPercentagePoints(100), '100.0%');
assert.equal(formatPercentagePoints(100.0, 1), '100.0%');
assert.equal(formatPercentagePoints(12.345, 2), '12.35%');
assert.equal(formatPercentagePoints(null), '—');
assert.equal(formatPercentagePoints(undefined), '—');
assert.equal(formatPercentagePoints(Number.NaN), '—');

// Distribution similarities and distances are 0-1 proportions and require one *100 conversion.
assert.equal(formatSimilarityPercent(0), '0.0%');
assert.equal(formatSimilarityPercent(0.5), '50.0%');
assert.equal(formatSimilarityPercent(1), '100.0%');
assert.equal(formatSimilarityPercent(null), '—');

const page = readFileSync(new URL('../src/pages/SynthMedComparison.tsx', import.meta.url), 'utf8');
assert.match(
  page,
  /formatPercentagePoints\(comparisonSatisfaction\.combined\.satisfactionPercentage\)/,
  'Condition satisfaction must use the 0-100 percentage-point formatter directly.',
);
assert.doesNotMatch(
  page,
  /percent\(comparisonSatisfaction\.combined\.satisfactionPercentage\)/,
  'Condition satisfaction must not be multiplied by 100 a second time.',
);
assert.match(page, /Clinical validity not assessed/);
assert.match(page, /failedChecks/);
assert.match(page, /notEvaluatedChecks/);
assert.match(page, /Schema passed/);
assert.match(page, /comparisonNormalization/);
assert.match(
  page,
  /Not applicable – No conditions requested/,
  'No requested conditions must render an explicit not-applicable message rather than a pass percentage.',
);
assert.match(
  page,
  /const comparisonSatisfaction = hasRequestedConditions\s+\? asConditionSatisfaction/,
  'Pass percentages are only used when conditions were requested.',
);
assert.match(page, /Normalized overall similarity/);
assert.match(page, /Raw unnormalized similarity/);
assert.match(page, /does not mean record-level\s+identity, clinical validity, or privacy safety/);
assert.match(page, /Original unique categories/);
assert.match(page, /Raw synthetic unique values/);
assert.match(page, /Normalized synthetic unique categories/);
assert.match(page, /Mapped<\/th>/);
assert.match(page, /Unmapped<\/th>/);
assert.match(page, /Missing<\/th>/);
assert.match(page, /intervalInclusivity/);
assert.match(page, /ordinalPolicy/);
assert.match(page, /metricRationale/);
assert.match(page, /Not available — NewRowSynthesis could not be computed/);
assert.match(page, /downloadSynthMedComparisonReport\(detail\.id, 'json'\)/);
assert.match(page, /downloadSynthMedComparisonReport\(detail\.id, 'pdf'\)/);

const store = readFileSync(new URL('../src/store/DemoStore.tsx', import.meta.url), 'utf8');
assert.match(
  store,
  /async \(comparisonId: string, format: 'json' \| 'pdf' = 'json'\) => \{[\s\S]*?await api\.downloadSynthMedComparisonReport\(comparisonId, format\)/,
  'Store must forward the selected report format to the API client.',
);
const api = readFileSync(new URL('../src/lib/api.ts', import.meta.url), 'utf8');
assert.match(api, /report\/download\?format=\$\{encodeURIComponent\(format\)\}/);
assert.match(api, /`comparison_report\.\$\{format\}`/);

for (const rel of [
  '../src/pages/SynthMedComparison.tsx',
  '../src/pages/SynthMedGenerate.tsx',
  '../src/store/DemoStore.tsx',
]) {
  const text = readFileSync(new URL(rel, import.meta.url), 'utf8');
  assert.ok(!text.includes('Â·') && !text.includes('â€“') && !text.includes('â€”') && !text.includes('â†’'), `${rel} contains mojibake`);
  assert.ok(!text.includes('\ufffd'), `${rel} contains a replacement character`);
}

console.log('Comparison formatting checks passed.');
