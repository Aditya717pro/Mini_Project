from __future__ import annotations

import pandas as pd

from app.core.config import Settings
from app.etl.majority_cleanup import apply_majority_cleanup
from app.etl.missing_values import MissingValueConfig
from app.etl.options import EtlOptions
from app.etl.pipeline import run_pipeline
from app.services.storage_service import StorageService


def _run(frame: pd.DataFrame, options: EtlOptions | None = None):
    options = options or EtlOptions()
    with pd.option_context('mode.chained_assignment', None):
        pass
    import pathlib
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        raw = pathlib.Path(d) / 'raw.csv'
        frame.to_csv(raw, index=False)
        storage = StorageService(Settings(raw_storage_dir=d, processed_storage_dir=d))
        mapping = {str(c): str(c) for c in frame.columns}
        result = run_pipeline(
            raw_path=raw,
            file_format='CSV',
            approved_mapping=mapping,
            storage=storage,
            dataset_id='ds',
            version_id='v1',
            source_checksum='x',
            options=options,
        )
        processed = pd.read_csv(result.processed_path, dtype=str, keep_default_na=False)
        return result, processed


def test_majority_cleanup_100_row_example_exact_counts():
    rows = []
    for i in range(100):
        rows.append({
            'Weight': f'{50+i}' if i < 55 else '',
            'Height': f'{150+i}' if i < 40 else 'NA',
            'Age': '30' if i < 50 else None,
            'Gender': 'M' if i % 2 == 0 else 'F',
            'Blood_Group': 'A' if i < 10 else '',
            'Zero': '0' if i < 90 else '',
            'Categorical': '[75-100)' if i < 80 else '?',
        })
    frame = pd.DataFrame(rows)
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    assert frame.shape == (100, 7)
    assert cleaned.shape == (55, 4)
    assert list(cleaned.columns) == ['Weight', 'Gender', 'Zero', 'Categorical']
    assert report['rowsRemoved'] == 45
    assert report['finalMissingValueCount'] == 0
    assert report['validationStatus'] == 'passed'
    by_col = {c['column']: c for c in report['columns']}
    assert by_col['Weight']['decision'] == 'retain'
    assert by_col['Weight']['rowsRemoved'] == 45
    assert by_col['Height']['decision'] == 'remove'
    assert by_col['Age']['decision'] == 'remove'
    assert by_col['Gender']['rowsRemoved'] == 0
    assert by_col['Blood_Group']['decision'] == 'remove'
    assert by_col['Zero']['rowsRemoved'] == 10
    assert by_col['Categorical']['rowsRemoved'] == 20
    assert cleaned['Zero'].astype(str).eq('0').sum() == 55
    assert (cleaned['Categorical'] == '[75-100)').all()


def test_all_values_missing_fallback_keeps_columns_removes_empty_rows():
    frame = pd.DataFrame({'A': [None, '', 'NA'], 'B': [None, None, '?']})
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    assert report['fallbackApplied'] is True
    assert list(cleaned.columns) == ['A', 'B']
    assert len(cleaned) == 0
    assert report['finalRows'] == 0
    assert report['finalColumns'] == 2
    assert report['rowsRemoved'] == 3
    assert report['finalMissingValueCount'] == 0


def test_exactly_50_50_missing_is_removed_under_fallback_when_no_column_exceeds_50():
    frame = pd.DataFrame({'A': ['1', None, '3', None], 'B': ['x', None, 'y', None]})
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    assert report['fallbackApplied'] is True
    assert len(cleaned) == 2
    assert list(cleaned['A']) == ['1', '3']
    assert report['rowsRemoved'] == 2
    assert report['finalMissingValueCount'] == 0


def test_numeric_zero_and_boolean_false_are_not_missing():
    frame = pd.DataFrame({'num': [0, 1, None, 2], 'flag': [False, True, False, None]})
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    by_col = {c['column']: c for c in report['columns']}
    assert by_col['num']['missingCount'] == 1
    assert by_col['num']['decision'] == 'retain'
    assert by_col['flag']['missingCount'] == 1
    assert by_col['flag']['decision'] == 'retain'
    assert cleaned.shape == (2, 2)
    assert cleaned['num'].tolist() == [0, 1]
    assert cleaned['flag'].tolist() == [False, True]


def test_categorical_bracket_ranges_are_not_missing():
    frame = pd.DataFrame({'range': ['[75-100)', '[50-75)', '[75-100)', None], 'x': [1, 2, 3, 4]})
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    by_col = {c['column']: c for c in report['columns']}
    assert by_col['range']['missingCount'] == 1
    assert by_col['range']['decision'] == 'retain'
    assert cleaned['range'].tolist() == ['[75-100)', '[50-75)', '[75-100)']


def test_numeric_column_unparseable_values_count_as_invalid():
    frame = pd.DataFrame({'num': ['1', '2', 'abc', '4', None], 'ok': ['a', 'b', 'c', 'd', 'e']})
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    by_col = {c['column']: c for c in report['columns']}
    assert by_col['num']['dataType'] == 'Numeric'
    assert by_col['num']['missingCount'] == 2
    assert by_col['num']['rowsRemoved'] == 2
    assert cleaned.shape == (3, 2)
    assert cleaned['num'].astype(str).tolist() == ['1', '2', '4']


def test_rows_missing_across_multiple_retained_columns_are_removed_once():
    frame = pd.DataFrame({
        'a': [1, None, 3, 4, None],
        'b': ['x', 'y', None, 'z', None],
        'c': [10, 20, 30, 40, 50],
    })
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    assert report['originalRows'] == 5
    assert report['finalRows'] == 2
    assert report['rowsRemoved'] == 3
    assert sorted(report['removedRowNumbers']) == [2, 3, 5]
    assert cleaned['c'].tolist() == [10, 40]


def test_explicit_approved_missing_strategy_bypasses_majority_cleanup():
    frame = pd.DataFrame({'a': [1, None, 3, None], 'b': ['x', 'y', None, 'z']})
    options = EtlOptions.from_dict({
        'majorityCleanup': True,
        'missingValues': {
            'strategy': 'impute',
            'approvalRequired': True,
            'approvalObtained': True,
            'approvedBy': 'tester',
            'approvalNote': 'unit test',
            'numericImputation': 'mean',
            'categoricalImputation': 'mode',
        },
    })
    result, processed = _run(frame, options)
    log = result.transformation_log
    assert log.get('majority_cleanup') is None
    assert (log.get('missing_values') or {}).get('strategy') == 'impute'
    assert len(processed) == 4
    assert 'a' in processed.columns and 'b' in processed.columns


def test_pipeline_validation_and_persistence_after_cleanup():
    frame = pd.DataFrame({
        'keep': ['1', '2', None, '4'],
        'drop': [None, None, None, 'x'],
    })
    result, processed = _run(frame)
    report = result.transformation_log['etl_quality_report']['majorityCleanup']
    assert report['validationStatus'] == 'passed'
    assert report['finalMissingValueCount'] == 0
    assert list(processed.columns) == ['keep']
    assert processed.shape == (3, 1)
    assert str(result.processed_path)
    verification = result.transformation_log.get('verification') or {}
    load_verification = result.transformation_log.get('load_verification') or {}
    assert verification.get('passed') is True or load_verification.get('passed') is True


def test_report_contains_before_after_and_explanations():
    frame = pd.DataFrame({'A': ['1', None, '3'], 'B': [None, None, None]})
    result, _processed = _run(frame)
    report = result.transformation_log['etl_quality_report']['majorityCleanup']
    assert report['originalRows'] == 3
    assert report['originalColumns'] == 2
    assert report['finalRows'] == 2
    assert report['finalColumns'] == 1
    assert report['rowsRemoved'] == 1
    assert report['columnsRemoved'][0]['column'] == 'B'
    assert any('A:' in e and 'retained' in e.lower() for e in report['explanations'])
    assert any('B:' in e and 'removed' in e.lower() for e in report['explanations'])


def test_all_columns_evaluated_against_original_dataset():
    frame = pd.DataFrame({
        'mostly_missing': [None, None, 'x', None],
        'mostly_present': [1, 2, None, 4],
        'all_missing': [None, None, None, None],
    })
    cleaned, result = apply_majority_cleanup(frame, MissingValueConfig())
    report = result.majority_cleanup
    assert {c['column'] for c in report['columns']} == {'mostly_missing', 'mostly_present', 'all_missing'}
    assert all(c['totalRows'] == 4 for c in report['columns'])
    assert report['originalRows'] == 4
    assert report['originalColumns'] == 3
    assert list(cleaned.columns) == ['mostly_present']
    assert cleaned.shape == (3, 1)
