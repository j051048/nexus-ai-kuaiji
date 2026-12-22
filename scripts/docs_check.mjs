#!/usr/bin/env node
/**
 * 文档状态、索引、现行链接与术语守卫。
 *
 * 日常检查：node scripts/docs_check.mjs
 * 维护辅助：
 *   node scripts/docs_check.mjs --sync-banners  给受管文档补齐标记/历史与参考横幅
 *   node scripts/docs_check.mjs --write-index   重新生成 docs/DOCUMENTATION_INDEX.md
 * 不带参数时不会写入任何文件。
 */
import {
  existsSync,
  readFileSync,
  readdirSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkMigrationDocs } from './docs_migrations.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const DOCS_INDEX = 'docs/DOCUMENTATION_INDEX.md';

/** 现行入口与专项证据：只允许这里列出的文档标 current。 */
const CURRENT = [
  'README.md',
  'docs/CURRENT_STATUS.md',
  'docs/CURRENT_ACCEPTANCE.md',
  'docs/FSC_CAPABILITY_MAP.md',
  'docs/TERMINOLOGY_AND_CONCEPTS.md',
  'docs/SHARED_CENTER_USER_MANUAL.md',
  'docs/DOCUMENTATION_STANDARDS.md',
  'docs/DOCUMENTATION_INDEX.md',
  'docs/T10_PILOT_FIELD_GUIDE_20261218.md',
  'docs/T19_T23_FOLLOWUP_20261219.md',
  'docs/T24_FRONTEND_FOLLOWUP_20261219.md',
  'docs/T24_RECHECK_F_20261219.md',
  'docs/T66_T71_ACCEPTANCE_20261220.md',
  'docs/T72_ACCEPTANCE_20261220.md',
];

const CURRENT_NOTICES = {
  'docs/T10_PILOT_FIELD_GUIDE_20261218.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 本文是合成试点的现场操作指南，不是真实客户试点或生产上线证明；总体状态见 [当前状态索引](CURRENT_STATUS.md)。',
  'docs/T19_T23_FOLLOWUP_20261219.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 本文记录 T19–T23 的本地合成验收，不外推到其他模块、真实 PG 或生产发布；总体状态见 [当前状态索引](CURRENT_STATUS.md)。',
  'docs/T24_FRONTEND_FOLLOWUP_20261219.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 本文是 T24 前端专项证据（单测、浏览器、预算），不是后端/PostgreSQL/发布准入结论；总体状态见 [当前状态索引](CURRENT_STATUS.md)。',
  'docs/T24_RECHECK_F_20261219.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 下文保留复验 F 当时的失败及结论。四项后续本地复验见[当前验收索引](CURRENT_ACCEPTANCE.md)，对外发布状态以[当前状态索引](CURRENT_STATUS.md)为准。',
  'docs/T66_T71_ACCEPTANCE_20261220.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 本文记录 T66–T71 五岗日常办理的本地合成验收，不外推到真实客户资料、外部系统或生产发布；总体状态见 [当前状态索引](CURRENT_STATUS.md)。',
  'docs/T72_ACCEPTANCE_20261220.md':
    '> **文档状态：现行专项证据（仅对应所述范围）。** 本文记录 T72 的本地合成综合验收与性能保留风险，不外推到真实客户资料、外部系统或生产发布；总体状态见 [当前状态索引](CURRENT_STATUS.md)。',
};

/** 技术/运维参考：步骤可供参考，但不能作为当前验收/发布结论。 */
const REFERENCE = [
  'docs/AI_PROVIDER_SETUP.md',
  'docs/AUTH_SETUP.md',
  'docs/BACKUP_RECOVERY.md',
  'docs/CONTROLLED_RELEASE_CHECKS.md',
  'docs/DEMO_VERCEL_ZEABUR_SUPABASE.md',
  'docs/DEPLOY_PADDLE_OCR_SERVICE_20261027.md',
  'docs/FRONTEND_DEPLOYMENT_RECOVERY.md',
  'docs/G2_ONCALL_SLA_RUNBOOK.md',
  'docs/LOCAL_TEST_NOTES.md',
  'docs/N04_API_CONTRACT.md',
  'docs/OPS_UNIFIED_WORKER.md',
  'docs/PG_PROJECTION_AUTH_DECISION.md',
  'docs/POSTGRES_SETUP.md',
  'docs/RELEASE_MIGRATION_HISTORY_20261027.md',
  'docs/STRUCTURED_INVOICES.md',
  'docs/TAX_ESTIMATE_CONTRACT.md',
  'docs/UPLOADS_AND_INVOICE_IMPORTS.md',
  'docs/VERCEL_DEPLOYMENT.md',
  'docs/WORKSPACE_PROJECTIONS.md',
  'docs/WRITE_SCOPE_AND_MIGRATIONS.md',
  'docs/ops/PRODUCTION_RUNBOOK.md',
  'services/paddle_ocr/README.md',
];

const EXTRA_MANAGED = [
  'README.md',
  'nexus_backend/CONTRACT.md',
  'services/paddle_ocr/README.md',
  'services/paddle_ocr/VALIDATION.md',
];

const HISTORICAL_BANNER = '> **文档状态：历史快照（非现行口径）。**';
const REFERENCE_BANNER = '> **文档状态：技术/运维参考（非发布结论）。**';

function abs(relPath) {
  return join(ROOT, ...relPath.split('/'));
}

function toPosix(path) {
  return path.split(sep).join('/');
}

function relFromRoot(absPath) {
  return toPosix(relative(ROOT, absPath));
}

function readDoc(relPath) {
  return readFileSync(abs(relPath), 'utf8').replace(/^\uFEFF/, '');
}

function writeDoc(relPath, text) {
  writeFileSync(abs(relPath), text, 'utf8');
}

function walkDocs(dirAbs, out = []) {
  for (const entry of readdirSync(dirAbs, { withFileTypes: true }).sort((a, b) =>
    a.name.localeCompare(b.name, 'en'),
  )) {
    const full = join(dirAbs, entry.name);
    if (entry.isDirectory()) walkDocs(full, out);
    else if (entry.isFile() && entry.name.endsWith('.md')) out.push(relFromRoot(full));
  }
  return out;
}

function listManaged() {
  const all = new Set([...walkDocs(abs('docs')), ...EXTRA_MANAGED]);
  // 索引文件即使还没创建也属于受管集合，方便先写索引再检查。
  all.add(DOCS_INDEX);
  return [...all].sort((a, b) => a.localeCompare(b, 'en'));
}

function classify(relPath) {
  if (CURRENT.includes(relPath)) return 'current';
  if (REFERENCE.includes(relPath)) return 'reference';
  return 'historical';
}

function docsLinkPrefix(relPath) {
  const fromDir = dirname(abs(relPath));
  const relDir = toPosix(relative(fromDir, abs('docs')));
  return relDir ? `${relDir}/` : '';
}

function markerPattern() {
  return /^<!--\s*doc-status:\s*(current|reference|historical)\s*-->\r?\n?/;
}

function historicalBanner(relPath) {
  const p = docsLinkPrefix(relPath);
  const extra =
    relPath === 'docs/ops/PRODUCTION_RUNBOOK.md'
      ? '\n> **特别注意：** 文中 PG324 / SQLite231 等迁移水位已经过期，仅作运维参考，不代表当前候选。'
      : '';
  return (
    `${HISTORICAL_BANNER} 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。` +
    `当前口径：[当前状态索引](${p}CURRENT_STATUS.md) · [术语与核心概念](${p}TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](${p}SHARED_CENTER_USER_MANUAL.md)。${extra}`
  );
}

function referenceBanner(relPath) {
  const p = docsLinkPrefix(relPath);
  return (
    `${REFERENCE_BANNER} 本文步骤、字段或运维建议须结合当前候选、实际环境与发布门禁复核；` +
    `文中旧日期、旧测试数、旧迁移水位或旧候选结论不构成当前验收/发布结论。` +
    `现行口径：[当前状态索引](${p}CURRENT_STATUS.md) · [当前验收索引](${p}CURRENT_ACCEPTANCE.md) · [术语与核心概念](${p}TERMINOLOGY_AND_CONCEPTS.md)。`
  );
}

function ensureStatus(relPath, original) {
  let text = original.replace(/^\uFEFF/, '');
  const priorMarker = text.match(markerPattern());
  if (priorMarker) text = text.slice(priorMarker[0].length);
  const status = classify(relPath);
  const marker = `<!-- doc-status: ${status} -->\n`;

  if (status === 'historical') {
    const banner = historicalBanner(relPath);
    // 已有的规范历史横幅不重复追加；正文里的旧横幅不动。
    if (!text.startsWith(HISTORICAL_BANNER)) text = `${banner}\n\n${text}`;
    // 保留旧文档自己的开头；统一把状态标记放在首行。
    return `${marker}${text}`;
  }

  if (status === 'reference') {
    if (!text.startsWith(REFERENCE_BANNER)) text = `${referenceBanner(relPath)}\n\n${text}`;
    return `${marker}${text}`;
  }

  const notice = CURRENT_NOTICES[relPath];
  if (notice && !text.includes('现行专项证据（仅对应所述范围）')) {
    const headingEnd = text.indexOf('\n');
    if (text.startsWith('# ') && headingEnd !== -1) {
      text = `${text.slice(0, headingEnd + 1)}\n${notice}\n${text.slice(headingEnd + 1)}`;
    } else {
      text = `${notice}\n\n${text}`;
    }
  }
  return `${marker}${text}`;
}

const ROOT_GROUPS = [
  ['A–B', 'AB'],
  ['C–D', 'CD'],
  ['E–G', 'EFG'],
  ['H–K', 'HIJK'],
  ['L–N', 'LMN'],
  ['O–P', 'OP'],
  ['Q–R', 'QR'],
  ['S', 'S'],
  ['T–U', 'TU'],
  ['V–Z', 'VWXYZ'],
];

function statusLabel(relPath) {
  if (relPath === DOCS_INDEX) return '现行·索引';
  if (CURRENT.includes(relPath)) return '现行';
  if (REFERENCE.includes(relPath)) return '技术/运维参考';
  return '历史快照';
}

function buildIndex() {
  const docs = [...new Set([...walkDocs(abs('docs')), DOCS_INDEX])].sort((a, b) =>
    a.localeCompare(b, 'en'),
  );
  const link = (relPath) => `[${relPath.slice('docs/'.length)}](${relPath.slice('docs/'.length)})`;
  const root = docs.filter((p) => !p.slice('docs/'.length).includes('/'));
  const nested = docs.filter((p) => p.slice('docs/'.length).includes('/'));

  const lines = [];
  lines.push('<!-- doc-status: current -->');
  lines.push('# 文档总索引');
  lines.push('');
  lines.push(
    '> 文档状态：现行 · 更新日期：2026-12-19 · 维护方式：由 `npm run docs:check -- --write-index`（或 `node scripts/docs_check.mjs --write-index`）生成，不要手工调整“完整清单”。',
  );
  lines.push(
    '> 用途：一页看全本仓库受管 Markdown 的状态与位置。**历史快照只作沿革证据，不能作为当前功能、权限、术语、测试数字或发布许可的依据。** 先读上方现行入口，再按需追溯。',
  );
  lines.push('');
  lines.push('## 一、先读这些（现行）');
  lines.push('');
  lines.push('| 文档 | 用途 |');
  lines.push('| --- | --- |');
  const purposes = {
    'README.md': '仓库入口、本地快速开始、常用验证、当前能力与发布边界',
    'docs/CURRENT_STATUS.md': '当前候选结论、实现事实、未验证项与下一步',
    'docs/CURRENT_ACCEPTANCE.md': '当前候选的验收证据、命令结果与同候选发布缺口',
    'docs/FSC_CAPABILITY_MAP.md': '能力、入口、验证范围与明确不能做的边界',
    'docs/TERMINOLOGY_AND_CONCEPTS.md': '账套、账期、月度开期、三层授权等统一口径',
    'docs/SHARED_CENTER_USER_MANUAL.md': '给共享中心实际人员的操作说明书（10 分钟上手、按岗位流程、检查表）',
    'docs/DOCUMENTATION_STANDARDS.md': '文档状态标记、术语规则、事实优先级与维护流程',
    'docs/DOCUMENTATION_INDEX.md': '本文：所有受管文档的完整索引',
    'docs/T10_PILOT_FIELD_GUIDE_20261218.md': '专项证据：合成试点现场指南与证据链',
    'docs/T19_T23_FOLLOWUP_20261219.md': '专项证据：T19–T23 本地合成验收与能力补齐',
    'docs/T24_FRONTEND_FOLLOWUP_20261219.md': '专项证据：T24 前端单测、浏览器与预算',
    'docs/T24_RECHECK_F_20261219.md': 'T24 看板四项旧反例，后续结果见[当前验收索引](CURRENT_ACCEPTANCE.md)',
    'docs/T66_T71_ACCEPTANCE_20261220.md': '专项证据：T66–T71 五岗日常办理、本地合成验收与使用边界',
    'docs/T72_ACCEPTANCE_20261220.md': '专项证据：T72 本地综合验收、压缩回收修复、性能保留风险与发布阻断',
  };
  // 根 README 在 docs 目录外，用人可读的链接形式。
  lines.push(`| [README.md](../README.md) | ${purposes['README.md']} |`);
  for (const p of CURRENT.filter((p) => p.startsWith('docs/') && p !== DOCS_INDEX)) {
    lines.push(`| ${link(p)} | ${purposes[p] ?? '现行专项说明'} |`);
  }
  lines.push(`| 文档总索引（本文） | ${purposes[DOCS_INDEX]} |`);
  lines.push('');
  lines.push('**现行专项证据的使用范围：** 只证明文中所述的本地合成范围；不得外推为真实客户试点、真实供应商接通、后端全量、PostgreSQL 或发布通过。总体结论仍以 [当前状态索引](CURRENT_STATUS.md) 与 [当前验收索引](CURRENT_ACCEPTANCE.md) 为准。');
  lines.push('');
  lines.push('## 二、技术/运维参考（非发布结论）');
  lines.push('');
  lines.push('这些文档提供环境接入、运维或契约字段参考，**其中的步骤仍须按当前候选、实际环境和发布门禁复核**，旧数字与旧迁移水位不代表当前基线。');
  lines.push('');
  lines.push('| 文档 | 状态 |');
  lines.push('| --- | --- |');
  for (const p of REFERENCE.filter((p) => p.startsWith('docs/')).sort()) {
    lines.push(`| ${link(p)} | 技术/运维参考 |`);
  }
  lines.push('');
  lines.push('仓库其他受管参考：[PaddleOCR 服务说明](../services/paddle_ocr/README.md)（服务边界参考）；[PaddleOCR 历史验证](../services/paddle_ocr/VALIDATION.md) 与 [后端早期契约](../nexus_backend/CONTRACT.md) 均为历史快照。');
  lines.push('');
  lines.push('## 三、历史快照（完整清单）');
  lines.push('');
  lines.push('以下文档全部标为 `<!-- doc-status: historical -->`，并在正文顶部显示历史提示；它们保留原始阶段记录，**不逐篇改写原文**。若某篇内容被重新核实并纳入现行清单，须先更新分类、正文与检查规则。');
  lines.push('');
  lines.push('### docs 根目录（按文件名首字母；不含上方已单列的现行入口）');
  lines.push('');
  const rootHistorical = root.filter((p) => !CURRENT.includes(p) && !REFERENCE.includes(p));
  for (const [label, letters] of ROOT_GROUPS) {
    const items = rootHistorical.filter((p) => {
      const name = p.slice('docs/'.length);
      const first = name[0]?.toUpperCase() ?? '';
      return letters.includes(first);
    });
    if (!items.length) continue;
    lines.push(`**${label}**`);
    lines.push('');
    for (const p of items) lines.push(`- ${link(p)} — 历史快照`);
    lines.push('');
  }
  lines.push('');
  lines.push('### 子目录（按目录分组）');
  lines.push('');
  const dirs = [...new Set(nested.map((p) => p.slice('docs/'.length).split('/').slice(0, -1).join('/')))].sort();
  for (const dir of dirs) {
    const items = nested.filter((p) => p.slice('docs/'.length).startsWith(`${dir}/`));
    const currentItems = items.filter((p) => CURRENT.includes(p));
    const referenceItems = items.filter((p) => REFERENCE.includes(p));
    const historicalItems = items.filter((p) => !CURRENT.includes(p) && !REFERENCE.includes(p));
    lines.push(`**${dir}/**（${items.length} 篇）`);
    lines.push('');
    for (const p of [...currentItems, ...referenceItems, ...historicalItems]) {
      lines.push(`- ${link(p)} — ${statusLabel(p)}`);
    }
    lines.push('');
  }
  lines.push('---');
  lines.push('');
  lines.push('**如何新增或改版文档：** 见 [文档维护规则](DOCUMENTATION_STANDARDS.md)；改完运行 `npm run docs:check`（需要刷新本文时加 `-- --write-index`）。');
  lines.push('');
  return `${lines.join('\n')}`;
}

function stripCode(text) {
  return text
    .replace(/```[\s\S]*?```/g, '')
    .replace(/`[^`\n]*`/g, '');
}

function checkLinksOfCurrent(currentDocs) {
  const errors = [];
  let checked = 0;
  for (const relPath of currentDocs) {
    if (!existsSync(abs(relPath))) continue;
    const text = stripCode(readDoc(relPath));
    const linkPattern = /!?\[[^\]\n]*\]\(([^)\n]+)\)/g;
    for (const match of text.matchAll(linkPattern)) {
      let target = match[1].trim();
      if (target.startsWith('<') && target.includes('>')) target = target.slice(1, target.indexOf('>'));
      else target = target.split(/\s+/)[0];
      if (!target || target.startsWith('#') || /^[a-z][a-z0-9+.-]*:/i.test(target)) continue;
      const pathOnly = decodeURIComponent(target.split('#')[0]);
      if (!pathOnly) continue;
      checked += 1;
      const resolved = resolve(dirname(abs(relPath)), pathOnly);
      if (!existsSync(resolved)) {
        errors.push(`${relPath}: 链接目标不存在：${target}`);
      } else if (statSync(resolved).isDirectory()) {
        errors.push(`${relPath}: 链接指向目录而非文件：${target}`);
      }
    }
  }
  return { checked, errors };
}

function runChecks({ quiet = false } = {}) {
  const errors = [];
  const docs = [...new Set([...walkDocs(abs('docs')), DOCS_INDEX])].sort((a, b) =>
    a.localeCompare(b, 'en'),
  );
  const managed = listManaged();
  for (const relPath of managed) {
    if (!existsSync(abs(relPath))) {
      if (relPath === DOCS_INDEX) errors.push(`${relPath}: 文档总索引尚未生成`);
      else errors.push(`${relPath}: 受管文档不存在`);
      continue;
    }
    const text = readDoc(relPath);
    const status = classify(relPath);
    const marker = text.match(/^<!--\s*doc-status:\s*(current|reference|historical)\s*-->/);
    if (!marker) errors.push(`${relPath}: 首行缺少 <!-- doc-status: ... --> 标记`);
    else if (marker[1] !== status) errors.push(`${relPath}: 标记为 ${marker[1]}，按清单应为 ${status}`);

    const firstLines = text.split(/\r?\n/).slice(0, 18).join('\n');
    if (status === 'historical' && !firstLines.includes(HISTORICAL_BANNER)) {
      errors.push(`${relPath}: 历史快照顶部缺少可见历史提示`);
    }
    if (status === 'reference' && !firstLines.includes(REFERENCE_BANNER)) {
      errors.push(`${relPath}: 技术/运维参考顶部缺少可见参考提示`);
    }
    if (status === 'current' && !/文档状态：现行/.test(firstLines)) {
      errors.push(`${relPath}: 现行文档顶部缺少“文档状态：现行”可见说明`);
    }
  }

  for (const relPath of CURRENT) {
    if (!managed.includes(relPath) && relPath !== DOCS_INDEX) {
      errors.push(`${relPath}: 清单中的现行文档不在受管集合中`);
    }
    if (!existsSync(abs(relPath))) errors.push(`${relPath}: 清单中的现行文档不存在`);
  }
  for (const relPath of REFERENCE) {
    if (!managed.includes(relPath)) errors.push(`${relPath}: 参考清单包含不受管的文件`);
    if (!existsSync(abs(relPath))) errors.push(`${relPath}: 参考清单中的文档不存在`);
  }

  // 1) 索引覆盖所有 docs/**，且现行入口链接存在。
  if (existsSync(abs(DOCS_INDEX))) {
    const indexText = readDoc(DOCS_INDEX);
    for (const relPath of docs) {
      if (relPath === DOCS_INDEX) continue;
      const fromDocs = relPath.slice('docs/'.length);
      if (!indexText.includes(`](${fromDocs})`)) errors.push(`${relPath}: 未出现在文档总索引`);
    }
    if (!indexText.includes('../README.md')) errors.push(`${DOCS_INDEX}: 缺少仓库 README 入口链接`);
  }

  // 2) 现行文档中的本地 Markdown/文件链接必须存在。
  const currentDocs = CURRENT.filter((p) => existsSync(abs(p)));
  const { checked, errors: linkErrors } = checkLinksOfCurrent(currentDocs);
  errors.push(...linkErrors);

  // 3) 术语与关键结论守卫。
  const terminologyPath = 'docs/TERMINOLOGY_AND_CONCEPTS.md';
  const manualPath = 'docs/SHARED_CENTER_USER_MANUAL.md';
  if (!existsSync(abs(terminologyPath))) errors.push(`${terminologyPath}: 缺失`);
  else {
    const t = readDoc(terminologyPath);
    for (const phrase of ['一个自然月', '一个账期', 'YYYY-MM', '月度开期', '月初批量开期', '开启下一个月', '长期账套', '三层']) {
      if (!t.includes(phrase)) errors.push(`${terminologyPath}: 缺少核心口径“${phrase}”`);
    }
  }
  if (!existsSync(abs(manualPath))) errors.push(`${manualPath}: 缺失`);
  else {
    const m = readDoc(manualPath);
    for (const phrase of ['10 分钟上手', '月度开期', '月初批量开期', 'T+', '角色与权限', '账套']) {
      if (!m.includes(phrase)) errors.push(`${manualPath}: 缺少核心章节/术语“${phrase}”`);
    }
  }
  // 带日期的专项证据保留当时的审批结论。
  const guides = currentDocs.filter((path) => !CURRENT_NOTICES[path]);
  errors.push(...checkMigrationDocs(ROOT, guides));
  const statusPath = 'docs/CURRENT_STATUS.md';
  if (existsSync(abs(statusPath))) {
    const s = readDoc(statusPath);
    for (const phrase of ['T24_RECHECK_F_20261219.md', '月度开期']) {
      if (!s.includes(phrase)) errors.push(`${statusPath}: 缺少当前状态关键事实“${phrase}”`);
    }
  }

  const banned = ['选择账期', '账期账套', '期间账套', '按账期分工', '结算周期'];
  for (const relPath of currentDocs) {
    const lines = readDoc(relPath).split(/\r?\n/);
    lines.forEach((line, index) => {
      for (const term of banned) {
        if (!line.includes(term)) continue;
        const explanatory = /不再使用|不是|不存在|不含|禁用|旧称|旧文案|不再出现|不要用|勿用/.test(line);
        if (!explanatory) {
          errors.push(`${relPath}:${index + 1}: 现行文档出现未作否定说明的旧术语“${term}”`);
        }
      }
    });
  }

  const counts = { current: 0, reference: 0, historical: 0 };
  for (const relPath of managed) counts[classify(relPath)] += 1;
  if (!quiet) {
    console.log(`文档总数（受管）：${managed.length}（现行 ${counts.current} / 技术参考 ${counts.reference} / 历史快照 ${counts.historical}）`);
    console.log(`docs 目录 Markdown：${docs.length}；现行文档链接检查：${checked} 个`);
  }
  return { errors, counts, managed, docs, linkCount: checked };
}

function main() {
  const args = new Set(process.argv.slice(2));
  const unknown = [...args].filter((a) => !['--sync-banners', '--write-index', '--quiet'].includes(a));
  if (unknown.length) {
    console.error(`未知参数：${unknown.join(' ')}`);
    process.exit(2);
  }
  let synced = 0;
  if (args.has('--sync-banners')) {
    for (const relPath of listManaged()) {
      if (!existsSync(abs(relPath))) continue;
      const oldText = readDoc(relPath);
      const newText = ensureStatus(relPath, oldText);
      if (newText !== oldText) {
        writeDoc(relPath, newText);
        synced += 1;
      }
    }
    console.log(`已同步文档状态标记/横幅：${synced} 篇`);
  }
  if (args.has('--write-index')) {
    writeDoc(DOCS_INDEX, buildIndex());
    console.log('已生成 docs/DOCUMENTATION_INDEX.md');
  }
  const result = runChecks({ quiet: args.has('--quiet') });
  if (result.errors.length) {
    console.error(`\n文档检查失败（${result.errors.length} 项）：`);
    for (const error of result.errors.slice(0, 80)) console.error(`- ${error}`);
    if (result.errors.length > 80) console.error(`……其余 ${result.errors.length - 80} 项省略`);
    process.exit(1);
  }
  console.log('文档检查通过：状态标记、索引覆盖、现行链接、术语与迁移清单一致。');
}

main();
