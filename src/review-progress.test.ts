import { expect, it, vi } from 'vitest';
import { readProgress } from './read-progress';

it('T104 只读进度拒绝错月、缺失清单，不显示假空白', async () => {
  const signal = new AbortController().signal;
  for (const reply of [{ period: '2026-09', close_matrix: [] }, { period: '2026-10' }])
    await expect(readProgress('2026-10', signal, async () => reply)).rejects.toThrow(/期间|进度/);
});
it('T104 读取超时只中断当前请求，提示重读，不自动重发', async () => {
  vi.useFakeTimers();
  try {
    const query = vi.fn(
      (signal: AbortSignal) =>
        new Promise<never>((_, reject) =>
          signal.addEventListener('abort', () => reject(signal.reason)),
        ),
    );
    const signal = new AbortController().signal;
    const check = expect(readProgress('2026-10', signal, query)).rejects.toThrow(/超时/);
    await vi.advanceTimersByTimeAsync(9000);
    await check;
    expect(signal.aborted).toBe(false);
    expect(query).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});
