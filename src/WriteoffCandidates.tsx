import { useState } from 'react';
import { Modal } from './AppPrimitives';
import type { WriteoffReceipt } from './writeoff-types';
import { matchedLines } from './writeoff-helpers';

export default function WriteoffCandidates({
  receipt,
  onSelect,
  onCheck,
  onClose,
}: {
  receipt: WriteoffReceipt;
  onSelect?: (lineId: string) => void;
  onCheck?: () => void;
  onClose: () => void;
}) {
  const [all, expand] = useState(false);
  const [rejected, reject] = useState(false);
  const lines = matchedLines(receipt, all);
  const count = receipt.candidate_count;
  return (
    <Modal
      title="核对候选流水"
      subtitle={`回单 ${receipt.receipt_no} · ${receipt.counterparty_name} · ${receipt.amount} 元`}
      onClose={onClose}
    >
      <div className="wo-choices">
        <p>
          {receipt.trade_date} ·{' '}
          {receipt.contract_no ? '合同 ' + receipt.contract_no : '回单未填合同号'}
        </p>
        {lines === null ? (
          <p role="alert">候选资料不完整，请关闭后刷新再核对。</p>
        ) : rejected || !count ? (
          <>
            <p role="status">
              {rejected ? '未选择流水。' : '暂无可匹配流水。'}
              请核实付款人、合同与银行原件，代付时请补齐代付依据。未核销，余额未变。
            </p>
            {onCheck && (
              <button type="button" className="button primary" onClick={onCheck}>
                发起调查
              </button>
            )}
            {rejected && (
              <button type="button" className="button secondary" onClick={() => reject(false)}>
                重新核对
              </button>
            )}
          </>
        ) : (
          <>
            <p>共 {count} 条，按匹配依据排序。选择后仅带入核销单，仍需核对分摊。</p>
            <ol>
              {lines.map((line) => (
                <li key={line.line_id}>
                  <strong>
                    {line.serial_no || '流水未编号'} · {line.amount} 元
                  </strong>
                  <div>
                    {line.line_date} · {line.counterparty_name} ·{' '}
                    {line.contract_no || '流水未填合同号'}
                  </div>
                  <div>{line.reasons.join('、')}</div>
                  {(!line.receipt_ref || !line.contract_no || !receipt.contract_no) && (
                    <small>
                      待核对：{!line.receipt_ref && '关联回单号 '}
                      {(!line.contract_no || !receipt.contract_no) && '合同号'}
                    </small>
                  )}
                  {onSelect && (
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() => onSelect(line.line_id)}
                    >
                      选用此流水
                    </button>
                  )}
                </li>
              ))}
            </ol>
            {!all && count > 3 && (
              <button type="button" className="button secondary" onClick={() => expand(true)}>
                查看全部 {count} 条
              </button>
            )}
            <button type="button" className="button secondary" onClick={() => reject(true)}>
              均不匹配
            </button>
          </>
        )}
      </div>
    </Modal>
  );
}
