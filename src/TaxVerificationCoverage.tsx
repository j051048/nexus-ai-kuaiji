export function VerificationCoverageNotice({
  coverage,
  filing = false,
}: {
  coverage: unknown;
  filing?: boolean;
}) {
  if (!coverage || typeof coverage !== 'object') return null;
  const {
    would_lack_verifier: short,
    filings_at_risk: filings,
    pending_without_verifier: pending,
  } = coverage as Record<string, unknown>;
  const count = (value: unknown) =>
    typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : 0;
  const alerts = [
    short === true &&
      (filing
        ? '由你登记申报后，当前账套将无人可独立核验对应回执。'
        : '由你登记的回执，当前账套无人可独立核验。'),
    !filing &&
      count(filings) > 0 &&
      `本期有 ${count(filings)} 笔申报，若由你登记相应回执，将缺少独立核验人。`,
    count(pending) > 0 && `本期已有 ${count(pending)} 笔回执缺少独立核验人。`,
  ].filter(Boolean);
  if (!alerts.length) return null;
  return (
    <p role="alert" className={filing ? 'tax-alert' : 'dw-notice tw-danger'}>
      {alerts.join('')}
      请联系财务主管，另行安排未参与申报及回执登记的本账套复核人。临时复核授权或管理员身份不能代替独立核验。
    </p>
  );
}
