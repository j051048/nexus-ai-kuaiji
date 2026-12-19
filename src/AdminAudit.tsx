import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api, errorMessage } from './api';
import { EmptyState, PageControls, Spinner } from './AppPrimitives';
import type { Session } from './types';
import type { AdminAuditEvent } from './admin-types';

const auditLabels: Record<string, string> = {
  'workflow.definition.create': '建立审批流程',
  'workflow.definition.publish': '发布审批流程',
  'workflow.definition.rollback': '恢复审批流程版本',
  'member.handover': '人员工作交接',
  'security.sensitive.reveal': '查看完整税号',
  'company.create': '新建企业',
  'company.update': '修改企业资料',
  'admin.intake_mode.update': '调整资料来源',
  'company.status': '企业状态变更',
  'company.member.grant': '配置企业成员',
  'company.member.revoke': '移除企业成员',
  'company.department.create': '新建部门',
  'company.department.approver.grant': '配置部门审批人',
  'company.department.approver.revoke': '撤销部门审批人',
  'firm.member.grant': '配置事务所成员',
  'firm.member.revoke': '移除事务所成员',
  'book.member.grant': '配置账套授权',
  'book.member.revoke': '撤销账套授权',
  'admin.account.request': '发起账号开通',
  'admin.account.link_created': '生成账号激活链接',
  'admin.account.failed': '账号开通失败',
  'admin.account.cancel': '撤销账号邀请',
  'admin.account.accept': '成员接受授权',
  'admin.ai.configure': '企业AI暂停与恢复',
  'admin.ai.policy': '调整AI费用限额与提醒',
  'admin.ai.default_enabled': '企业AI默认开启',
};

export function auditActionLabel(action: string) {
  return auditLabels[action] ?? action;
}

const processLabels: Record<string, string> = {
  expense_reimbursement: '费用报销',
  payment_approval: '付款审批',
  fee_variance: '费用差异处理',
  monthly_close: '月度结账',
};

function eventDescription(event: AdminAuditEvent) {
  if (event.action === 'security.sensitive.reveal')
    return '经授权查看完整税号。操作记录不保存税号原文。';
  const details = event.details as Record<string, unknown> | null;
  if (event.action.startsWith('workflow.definition.')) {
    const kind = processLabels[String(details?.process_kind)] ?? '审批流程';
    return kind + ' · 第 ' + (details?.version ?? '待核实') + ' 版';
  }
  if (event.action === 'member.handover') {
    const count = (value: unknown) => (Number.isInteger(value) ? value : '待核实');
    return (
      '账套 ' +
      count(details?.book_count) +
      ' · 服务计划 ' +
      count(details?.plan_count) +
      ' · 事项 ' +
      count(details?.case_count)
    );
  }
  return null;
}

export function AdminAudit({
  session,
  companyId,
  firmManager = false,
}: {
  session: Session;
  companyId?: string;
  firmManager?: boolean;
}) {
  const [data, setData] = useState<{
    events: AdminAuditEvent[];
    total: number;
    limit: number;
    offset: number;
  }>();
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState('');
  const [query, setQuery] = useState('');
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setData(undefined);
    const params = new URLSearchParams({
      limit: '25',
      offset: String(offset),
      ...(query ? { action: query } : {}),
      ...(companyId ? { company_id: companyId } : {}),
    });
    void api<NonNullable<typeof data>>(`/admin/audit?${params}`, session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setData(value);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, offset, query, revision]);
  return (
    <>
      <form
        className="admin-filters"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(action.trim());
          setOffset(0);
        }}
      >
        <label className="admin-audit-filter">
          操作类型
          <select
            aria-label="筛选操作类型"
            value={action}
            onChange={(event) => setAction(event.target.value)}
          >
            <option value="">全部操作</option>
            {Object.entries(auditLabels)
              .filter(([key]) => {
                if (key === 'member.handover') return firmManager && !companyId;
                if (key === 'security.sensitive.reveal' || key.startsWith('workflow.definition.'))
                  return firmManager;
                return true;
              })
              .map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
          </select>
        </label>
        <button className="button secondary">查询</button>
        <button
          type="button"
          className="icon-button"
          aria-label="刷新操作记录"
          onClick={() => setRevision((value) => value + 1)}
        >
          <RefreshCw size={16} />
        </button>
      </form>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {loading ? (
        <div className="loading-block">
          <Spinner />
          正在读取操作记录…
        </div>
      ) : data?.events.length ? (
        <div className="admin-audit-list">
          {data.events.map((event) => {
            const summary = eventDescription(event);
            return (
              <article className="admin-audit-event" key={event.id}>
                <div>
                  <strong>{event.user_name || event.user_id}</strong>
                  <span className="admin-audit-action">{auditActionLabel(event.action)}</span>
                  <time dateTime={event.created_at}>
                    {new Date(event.created_at).toLocaleString('zh-CN')}
                  </time>
                </div>
                {summary && <p className="field-help">{summary}</p>}
                <details>
                  <summary>查看变更详情</summary>
                  {!summary && <pre>{JSON.stringify(event.details, null, 2)}</pre>}
                  <p className="field-help">对象：{event.object_id}</p>
                </details>
              </article>
            );
          })}
        </div>
      ) : (
        !error && <EmptyState title="暂无操作记录">企业和权限变更会在这里留下记录。</EmptyState>
      )}
      {data && (
        <PageControls
          label="操作记录"
          busy={loading}
          page={{ ...data, has_more: data.offset + data.limit < data.total }}
          onPage={setOffset}
        />
      )}
    </>
  );
}
