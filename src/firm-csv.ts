export function csvCell(raw: string): string {
  const safe = /^\s*[=+\-@\t\r\n]/.test(raw) ? `'${raw}` : raw;
  return `"${safe.replace(/"/g, '""')}"`;
}
