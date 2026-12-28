/**
 * Shared background job polling helper matching backend `job_queue.py` status constants (Round 27 Z6).
 *
 * Backend statuses (`backend/app/services/job_queue.py`):
 * - Active:   "queued", "running"
 * - Terminal: "succeeded", "failed", "cancelled"
 */

export const JOB_SUCCESS_STATUSES = new Set(['succeeded', 'done', 'completed']);
export const JOB_FAILURE_STATUSES = new Set(['failed', 'error']);
export const JOB_CANCELLED_STATUSES = new Set(['cancelled', 'canceled']);

export async function waitForBackgroundJob(
  request,
  jobId,
  {
    maxAttempts = 240,
    intervalMs = 2500,
    failedMessage = 'Background job failed.',
    cancelledMessage = 'Background job was cancelled.',
  } = {},
) {
  let lastJob = null;
  for (let i = 0; i < maxAttempts; i += 1) {
    if (intervalMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }
    const job = await request(`/jobs/${jobId}`, { silent: true });
    if (!job) continue;
    lastJob = job;
    const status = String(job.status || '').toLowerCase();
    if (JOB_SUCCESS_STATUSES.has(status)) {
      return { ok: true, timedOut: false, job };
    }
    if (JOB_FAILURE_STATUSES.has(status)) {
      throw new Error(job.error || job.message || failedMessage);
    }
    if (JOB_CANCELLED_STATUSES.has(status)) {
      throw new Error(job.error || job.message || cancelledMessage);
    }
  }
  return { ok: false, timedOut: true, job: lastJob };
}
