import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const indexes = ['docs/CURRENT_STATUS.md', 'docs/CURRENT_ACCEPTANCE.md'];
const reviewFile = 'deploy/release/migration-review.json';
const states = ['pending_postgres_apply', 'pending_human_review', 'verified'];

function inventory(root, engine) {
  const versions = new Set();
  const dir = join(root, 'nexus_backend/migrations', engine);
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.name.endsWith('.sql')) continue;
    const match = /^(\d+)_.+\.sql$/.exec(entry.name);
    const version = Number(match?.[1]);
    if (!entry.isFile() || !Number.isSafeInteger(version) || versions.has(version)) {
      throw new Error(`${engine}/${entry.name} 迁移文件名无效或版本重复`);
    }
    versions.add(version);
  }
  if (!versions.size) throw new Error(`${engine} 没有可核对的迁移文件`);
  return { count: versions.size, highest: Math.max(...versions) };
}

// 这里只核对文档和仓库事实。正式签批、指纹和有效期仍由发布门禁验证。
export function checkMigrationDocs(root, guides = []) {
  const errors = [];
  try {
    const pg = inventory(root, 'postgres');
    const sqlite = inventory(root, 'sqlite');
    const review = JSON.parse(readFileSync(join(root, reviewFile), 'utf8'));
    if (review?.schema !== 'migration-release-review-v1' || !states.includes(review.status)) {
      return [`${reviewFile} 缺少有效的迁移审批状态或格式不支持`];
    }

    const evidence = review.local_verification;
    if (evidence !== undefined) {
      if (evidence?.inventory_count !== pg.count + sqlite.count)
        errors.push(`${reviewFile} 本地证据 inventory_count 与迁移清单不一致`);
      if (
        !/^[0-9a-f]{64}$/.test(review.candidate_migration_sha256 ?? '') ||
        evidence?.migration_sha256 !== review.candidate_migration_sha256
      )
        errors.push(`${reviewFile} 本地证据 migration_sha256 与待审迁移指纹不一致`);
    }
    const expected = [
      `> 迁移清单　PostgreSQL ${pg.count} 份，最高版本 ${pg.highest} · SQLite ${sqlite.count} 份，最高版本 ${sqlite.highest} · 合计 ${pg.count + sqlite.count} 份`,
      `> 迁移审批　\`${review.status}\``,
    ];
    const staleState = new RegExp(
      '\\b(?:' + states.filter((s) => s !== review.status).join('|') + ')\\b',
    );
    const rounds = new Set();
    for (const path of new Set([...indexes, ...guides])) {
      const lines = readFileSync(join(root, path), 'utf8').split(/\r?\n/);
      if (indexes.includes(path)) {
        const header = lines.slice(0, 12);
        const firstSection = header.findIndex((line) => /^##\s/.test(line));
        const summary = firstSection < 0 ? header : header.slice(0, firstSection);
        const title = summary.find((line) => line.startsWith('> 文档状态：现行'));
        rounds.add(title);
        if (title && review.status !== 'verified' && !title.endsWith('· 未放行发布'))
          errors.push(`${path} 迁移未审批，顶部须注明未放行发布`);
        for (const line of expected) {
          if (!summary.includes(line)) errors.push(`${path} 顶部应写入 ${line}`);
        }
      }

      let historical = false;
      lines.forEach((line, i) => {
        if (/^#{1,2}\s/.test(line)) historical = /^##\s+(?:\d+\.\s*)?历史/.test(line);
        if (historical) return;
        if (
          /^> 迁移(?:清单|审批)/.test(line) &&
          (!expected.includes(line) || lines.indexOf(line) !== i)
        ) {
          errors.push(`${path}:${i + 1} 迁移摘要过期或重复`);
        }
        if (line.includes('未提交工作区改动') || staleState.test(line)) {
          errors.push(
            `${path}:${i + 1} 现行内容与审批记录不一致或含旧工作区说明，请核对或移至历史小节`,
          );
        }
      });
    }
    if (rounds.size > 1) errors.push('当前状态与验收索引的轮次、日期或放行结论不同');
  } catch (error) {
    errors.push(`无法核对迁移清单及 ${reviewFile}，${error.message}`);
  }
  return errors;
}
