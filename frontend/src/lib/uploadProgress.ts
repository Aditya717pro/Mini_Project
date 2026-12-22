/** Share of the overall progress reserved for transferring the file bytes. */
export const UPLOAD_TRANSFER_SHARE = 35;

const clamp = (value: number) => Math.min(100, Math.max(0, value));

/**
 * Map real XHR upload progress into the transfer phase of the overall operation.
 * A generated dataset has no file transfer, so callers pass 100 immediately.
 */
export const transferPhasePercent = (uploadPercent: number | null | undefined): number =>
  clamp(uploadPercent ?? 0) * (UPLOAD_TRANSFER_SHARE / 100);

/** Map backend ETL job progress into the post-transfer phase. */
export const pipelinePhasePercent = (etlPercent: number | null | undefined): number =>
  clamp(etlPercent ?? 0) * ((100 - UPLOAD_TRANSFER_SHARE) / 100);

/**
 * One monotonic percentage for the whole upload-and-ETL operation.
 *
 * The file transfer is measured from XHR bytes; ETL progress is measured from
 * the job record. Neither phase is allowed to move backwards.
 */
export const combinedUploadPercent = (
  uploadPercent: number | null | undefined,
  etlPercent: number | null | undefined,
): number => Math.round(Math.min(100, transferPhasePercent(uploadPercent) + pipelinePhasePercent(etlPercent)));
