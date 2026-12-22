// One budget spans month resolution and the read-only board. No background retry.
export async function readProgress<T extends { period: string; close_matrix?: unknown[] }>(
  period: string,
  outer: AbortSignal,
  request: (signal: AbortSignal) => Promise<T>,
) {
  const timer = new AbortController();
  const timeout = setTimeout(() => timer.abort(), 8000);
  const signal = AbortSignal.any([outer, timer.signal]);
  try {
    const value = await request(signal);
    signal.throwIfAborted();
    if (
      !value ||
      !Array.isArray(value.close_matrix) ||
      !/^\d{4}-(0[1-9]|1[0-2])$/.test(value.period) ||
      (period && period !== value.period)
    )
      throw new Error('进度清单缺失或会计期间不符，请刷新。');
    return value;
  } catch (error) {
    if (timer.signal.aborted && !outer.aborted)
      throw new Error('读取结账进度超时，请点击刷新重试。');
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}
