import {ShieldCheck} from 'lucide-react';
import { RoleQuickStart } from './RoleQuickStart';
import { roleHomeGuide } from './workspace-role-home';
import type {WorkspaceProfile} from './workspace-types';

export default function AccountingHelp({local,profile,onDone}:{
  local:boolean;profile:WorkspaceProfile|null|undefined;onDone:()=>void;
}) {
 return <>          <div className="help-content">
            {profile && (
              
                <RoleQuickStart guide={roleHomeGuide(profile)} />
              
            )}
            <p>
              适用于中国大陆企业、人民币账套。支持员工报销、采购 /
              费用、日常收支录入与附件上传；经部门审批和企业财务核验后交接凭证草稿。也支持 CSV
              流水导入、规则建议、人工修改与审核、凭证导出。
            </p>
            <ol>
              <li>
                <strong>创建账套并导入流水</strong>
                <span>每条流水须有稳定的外部编号。重复导入相同记录不会重复创建。</span>
              </li>
              <li>
                <strong>检查建议与原始依据</strong>
                <span>
                  建议来自规则或管理员配置的模型。模型结果会与业务事项、票据及关联流水核对；实际会计处理须由会计确认。
                </span>
              </li>
              <li>
                <strong>审核后导出</strong>
                <span>补全借贷分录与凭据引用后审核，再导出到目标财务系统并核对回执。</span>
              </li>
            </ol>
            <div className="info-callout">
              <ShieldCheck size={18} />
              <p>
                {local
                  ? '首次启动的三家企业、流水与人员均为演示用合成数据，与真实企业无关。'
                  : '仅可访问当前账户获授权的客户企业与账套。'}
                凭据引用是人工填写的索引，不代表附件已经验证。票据字段为模型识别转录，须核对原件。请独立复核后记账。导出完成后仍需核对 T+ 入账结果。
              </p>
            </div>
          </div>
          <div className="modal-footer">
            <button className="button primary" onClick={() => onDone()}>
              开始处理
            </button>
          </div>
</>
}
