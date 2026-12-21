import type { ReactNode } from 'react';
import './investigation.css';

export type Finding = {
  headline: string;
  owner: string;
  next: string;
  checked: string[];
  checked_steps?: number[];
  missing: string[];
  signed: boolean;
};

export function InvestigationCard({
  company,
  book,
  period,
  finding,
  children,
}: {
  company: string;
  book: string;
  period: string;
  finding?: Finding | null;
  children?: ReactNode;
}) {
  const verified = !!finding?.checked.length && !finding.missing.length && finding.signed;
  return (
    <section className="ki-card" aria-label="交付调查" data-verified={verified}>
      <div className="ki-context">
        <strong>{company}</strong>
        <span>
          {book} · {period}
        </span>
      </div>
      <div role="status">
        <h3>{finding?.headline || '交付状态尚未核实'}</h3>
        {finding && (
          <dl>
            {!!finding.checked.length && (
              <>
                <dt>已核实</dt>
                <dd>
                  {finding.checked.map((fact, index) => (
                    <div key={index}>
                      {fact}
                      {finding.checked_steps?.[index] && (
                        <small> · 见第 {finding.checked_steps[index]} 步</small>
                      )}
                    </div>
                  ))}
                </dd>
              </>
            )}
            {!!finding.missing.length && (
              <>
                <dt>未查明</dt>
                <dd>{finding.missing.join('、')}</dd>
              </>
            )}
            <dt>责任岗</dt>
            <dd>{finding.owner}</dd>
            <dt>建议</dt>
            <dd>{finding.next}</dd>
          </dl>
        )}
      </div>
      {children}
    </section>
  );
}
