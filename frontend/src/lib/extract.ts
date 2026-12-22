import readXlsxFile from 'read-excel-file';
import type { ColumnProfile, ExtractPreview, FileFormat } from '../types';

export const MAX_FILE_BYTES = 25 * 1024 * 1024;
export const ACCEPTED_EXTENSIONS = ['.csv', '.xlsx', '.json'];

export class UploadValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'UploadValidationError';
  }
}

const extensionOf = (name: string) => {
  const index = name.lastIndexOf('.');
  return index === -1 ? '' : name.slice(index).toLowerCase();
};

export const formatFromFile = (file: File): FileFormat | null => {
  const ext = extensionOf(file.name);
  if (ext === '.csv') return 'CSV';
  if (ext === '.xlsx') return 'XLSX';
  if (ext === '.json') return 'JSON';
  return null;
};

export const validateFileBasics = (file: File) => {
  const format = formatFromFile(file);
  if (!format) {
    throw new UploadValidationError(
      `Unsupported file type “${extensionOf(file.name) || 'unknown'}”. Upload a CSV, XLSX or JSON file.`,
    );
  }
  if (file.size === 0) {
    throw new UploadValidationError('The selected file is empty.');
  }
  if (file.size > MAX_FILE_BYTES) {
    throw new UploadValidationError(
      `File is ${(file.size / 1024 / 1024).toFixed(1)} MB. The demo limit is 25 MB.`,
    );
  }
  return format;
};

const isBlank = (value: unknown) =>
  value === null ||
  value === undefined ||
  (typeof value === 'string' && value.trim() === '');

const normaliseCell = (value: unknown): unknown => {
  if (value instanceof Date) return value.toISOString().slice(0, 10);
  if (typeof value === 'string') return value.trim();
  return value ?? null;
};

const parseCsv = (text: string): string[][] => {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (inQuotes) {
      if (char === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += char;
      }
      continue;
    }

    if (char === '"') {
      inQuotes = true;
    } else if (char === ',') {
      row.push(field);
      field = '';
    } else if (char === '\n') {
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else if (char === '\r') {
      if (text[i + 1] === '\n') i += 1;
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else {
      field += char;
    }
  }

  if (inQuotes) {
    throw new UploadValidationError('CSV appears to be malformed: an opening quote was never closed.');
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
};

const DATE_PATTERN = /^(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})([T ].*)?$/;
const BOOLEAN_TOKENS = new Set(['true', 'false', 'yes', 'no', 'y', 'n']);

interface ColumnAccumulator {
  missing: number;
  present: number;
  numeric: number;
  dates: number;
  booleans: number;
  unique: Set<string>;
  samples: string[];
}

const inferType = (column: ColumnAccumulator): ColumnProfile['inferredType'] => {
  if (column.present === 0) return 'Empty';
  const ratio = (count: number) => count / column.present;
  if (ratio(column.booleans) >= 0.95) return 'Boolean';
  if (ratio(column.numeric) >= 0.9) return 'Numeric';
  if (ratio(column.dates) >= 0.8) return 'Date';
  if (ratio(column.numeric) >= 0.5 || ratio(column.dates) >= 0.5) return 'Mixed';
  return 'Text';
};

const roundTenth = (value: number) => Math.round(value * 1000) / 10;

/**
 * Build an exact preview in one pass over the rows.
 *
 * The previous implementation materialised every row as an object and then
 * scanned each column several times. Large CSVs spent most of the upload wait
 * in the browser before a single byte was sent.
 */
const buildPreview = (
  sheetName: string,
  headerRow: unknown[],
  dataRows: Iterable<unknown[]>,
): ExtractPreview => {
  const headers = headerRow.map((header, index) => {
    const cleaned = String(header ?? '').trim();
    return cleaned || `column_${index + 1}`;
  });
  const accumulators: ColumnAccumulator[] = headers.map(() => ({
    missing: 0,
    present: 0,
    numeric: 0,
    dates: 0,
    booleans: 0,
    unique: new Set<string>(),
    samples: [],
  }));
  const seenRows = new Set<string>();
  const previewRows: Record<string, unknown>[] = [];
  let rowCount = 0;
  let missingCells = 0;
  let duplicateRows = 0;

  for (const sourceRow of dataRows) {
    if (!sourceRow.some((cell) => !isBlank(cell))) continue;

    const row: unknown[] = new Array(headers.length);
    for (let index = 0; index < headers.length; index += 1) {
      row[index] = normaliseCell(sourceRow[index]);
    }
    rowCount += 1;

    const duplicateKey = JSON.stringify(row);
    if (seenRows.has(duplicateKey)) duplicateRows += 1;
    else seenRows.add(duplicateKey);

    if (previewRows.length < 5) {
      const record: Record<string, unknown> = {};
      for (let index = 0; index < headers.length; index += 1) record[headers[index]] = row[index];
      previewRows.push(record);
    }

    for (let index = 0; index < headers.length; index += 1) {
      const value = row[index];
      const accumulator = accumulators[index];
      if (isBlank(value)) {
        accumulator.missing += 1;
        missingCells += 1;
        continue;
      }

      accumulator.present += 1;
      const text = String(value);
      if (text !== '' && Number.isFinite(Number(text))) accumulator.numeric += 1;
      if (DATE_PATTERN.test(text.trim()) && Number.isNaN(Number(text))) accumulator.dates += 1;
      if (BOOLEAN_TOKENS.has(text.trim().toLowerCase())) accumulator.booleans += 1;

      if (!accumulator.unique.has(text)) {
        accumulator.unique.add(text);
        if (accumulator.samples.length < 3) accumulator.samples.push(text.slice(0, 40));
      }
    }
  }

  if (rowCount === 0) {
    throw new UploadValidationError('No data rows were found below the header row.');
  }

  const columns: ColumnProfile[] = headers.map((name, index) => {
    const accumulator = accumulators[index];
    return {
      name,
      inferredType: inferType(accumulator),
      missing: accumulator.missing,
      missingPct: roundTenth((accumulator.missing / rowCount) * 100),
      uniqueSample: accumulator.unique.size,
      sampleValues: accumulator.samples,
    };
  });

  const totalCells = rowCount * headers.length;
  return {
    sheetName,
    rowCount,
    columnCount: headers.length,
    missingCells,
    missingPct: totalCells === 0 ? 0 : roundTenth((missingCells / totalCells) * 100),
    duplicateRows,
    duplicatePct: roundTenth((duplicateRows / rowCount) * 100),
    columns,
    previewRows,
  };
};

const extractCsv = (buffer: ArrayBuffer): ExtractPreview => {
  const bytes = new Uint8Array(buffer.slice(0, 4096));
  if (bytes.includes(0)) {
    throw new UploadValidationError('File content is binary but the extension is .csv.');
  }
  const text = new TextDecoder('utf-8', { fatal: false }).decode(buffer).replace(/^\uFEFF/, '');
  const rows = parseCsv(text).filter((row) => row.some((cell) => cell.trim() !== ''));
  if (rows.length < 2) {
    throw new UploadValidationError('CSV must contain a header row and at least one data row.');
  }
  return buildPreview('CSV data', rows[0], rows.slice(1));
};

const extractJson = (buffer: ArrayBuffer): ExtractPreview => {
  const text = new TextDecoder('utf-8', { fatal: false }).decode(buffer);
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new UploadValidationError('JSON could not be parsed. Check for syntax errors or truncation.');
  }

  let records: unknown;
  if (Array.isArray(parsed)) {
    records = parsed;
  } else if (parsed && typeof parsed === 'object') {
    const firstArray = Object.values(parsed as Record<string, unknown>).find((value) =>
      Array.isArray(value),
    );
    records = firstArray ?? [parsed];
  }

  if (!Array.isArray(records) || records.length === 0) {
    throw new UploadValidationError('JSON must contain a non-empty array of records.');
  }
  if (!records.every((item) => item !== null && typeof item === 'object' && !Array.isArray(item))) {
    throw new UploadValidationError('JSON records must be objects with named fields.');
  }

  const objects = records as Record<string, unknown>[];
  const headers = Array.from(new Set(objects.flatMap((record) => Object.keys(record))));
  if (headers.length === 0) {
    throw new UploadValidationError('JSON records do not contain any fields.');
  }

  function* jsonRows(): Iterable<unknown[]> {
    for (const record of objects) {
      yield headers.map((header) => record[header] ?? null);
    }
  }

  return buildPreview('JSON records', headers, jsonRows());
};

const extractXlsx = async (buffer: ArrayBuffer): Promise<ExtractPreview> => {
  const signature = new Uint8Array(buffer.slice(0, 4));
  if (!(signature[0] === 0x50 && signature[1] === 0x4b)) {
    throw new UploadValidationError('File content is not a valid XLSX workbook (missing ZIP signature).');
  }

  let rows: unknown[][];
  try {
    rows = (await readXlsxFile(buffer)) as unknown[][];
  } catch {
    throw new UploadValidationError('Workbook could not be read. It may be corrupt or password protected.');
  }

  const cleaned = rows.filter((row) => row.some((cell) => !isBlank(cell)));
  if (cleaned.length < 2) {
    throw new UploadValidationError('The first worksheet must contain a header row and data rows.');
  }
  return buildPreview('Worksheet 1', cleaned[0], cleaned.slice(1));
};

export const extractFile = async (
  file: File,
): Promise<{ preview: ExtractPreview; checksum: string; format: FileFormat }> => {
  const format = validateFileBasics(file);
  const buffer = await file.arrayBuffer();
  const digest = await crypto.subtle.digest('SHA-256', buffer);
  const checksum = Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');

  let preview: ExtractPreview;
  if (format === 'CSV') preview = extractCsv(buffer);
  else if (format === 'JSON') preview = extractJson(buffer);
  else preview = await extractXlsx(buffer);

  return { preview, checksum, format };
};
