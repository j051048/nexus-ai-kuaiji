import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { checkMigrationDocs as check } from './docs_migrations.mjs';

const indexes = ['CURRENT_STATUS', 'CURRENT_ACCEPTANCE'];
const inventory = '> 迁移清单　PostgreSQL 2 份，最高版本 12 · SQLite 1 份，最高版本 7 · 合计 3 份';
const status = '> 迁移审批　`pending_human_review`';
const current = [inventory, status, '', '## 本地验证', '', '尚未发布。'].join('\n');
const history = '\n## 历史记录\n\n当时为 `pending_postgres_apply`，包含未提交工作区改动。';

test('两份现行索引不能标注不同轮次，也不能把待审批写成已放行', (t) => {
  const { root, index } = fixture(t);
  const title = '> 文档状态：现行 · FSC-R39–R42 · 未放行发布\n';
  for (const name of indexes) index(name, title + current);
  assert.deepEqual(check(root), []);
  index(indexes[1], title.replace('R39–R42', 'R01–R10') + current);
  assert.match(check(root).join('\n'), /轮次/);
  for (const name of indexes) index(name, title.replace('未放行发布', '已放行发布') + current);
  assert.match(check(root).join('\n'), /未放行发布/);
});

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'docs-guard-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  function write(path, text) {
    const file = join(root, path);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, text);
  }
  function review(value) {
    write(
      'deploy/release/migration-review.json',
      JSON.stringify({ schema: 'migration-release-review-v1', status: value }),
    );
  }
  function index(name, text) {
    write('docs/' + name + '.md', '# 总览\n\n' + text + history);
  }
  write('nexus_backend/migrations/postgres/9_first.sql', '');
  write('nexus_backend/migrations/postgres/12_next.sql', '');
  write('nexus_backend/migrations/sqlite/007_initial.sql', '');
  review('pending_human_review');
  for (const name of indexes) index(name, current);
  return { root, write, review, index };
}

test('按实际文件计数和数字版本核对，允许缺号、明确标注的历史状态和不同测试总数', (t) => {
  const { root, index } = fixture(t);
  index(indexes[1], current.replaceAll('\n', '\r\n') + '\n本次通过 987 项。');
  assert.deepEqual(check(root), []);
});

for (const name of indexes) {
  test(name + ' 必须独立写对两库份数、版本、总数和审批状态，历史记录不能抵扣', (t) => {
    const { root, index } = fixture(t);
    for (const part of ['2 份', '1 份', '12', '7', '3 份', 'pending_human_review']) {
      index(name, current.replace(part, '错误') + history + '\n' + current);
      assert.match(check(root).join('\n'), new RegExp(name), part);
    }
    for (const stale of ['pending_postgres_apply', '未提交工作区改动', 'verified', inventory]) {
      index(name, current + '\n' + stale);
      assert.match(check(root).join('\n'), new RegExp(name), stale);
    }
    index(name, current + history + '\n## 下一步\n\npending_postgres_apply');
    assert.match(check(root).join('\n'), new RegExp(name));
  });
}

test('审批状态随清单变化，两页都要更新，不能强制保留历史值', (t) => {
  const { root, index, review } = fixture(t);
  review('verified');
  for (const name of indexes) {
    assert.match(check(root).join('\n'), new RegExp(name));
    index(name, current.replace('pending_human_review', 'verified'));
  }
  assert.deepEqual(check(root), []);
});

test('新增迁移会使两份旧总览同时失效', (t) => {
  const { root, write } = fixture(t);
  write('nexus_backend/migrations/sqlite/101_new.sql', '');
  const errors = check(root).join('\n');
  for (const name of indexes) assert.match(errors, new RegExp(name));
  assert.match(errors, /SQLite 2 份，最高版本 101 · 合计 4 份/);
});

test('无法识别的审批状态、损坏清单和重复编号均应拒绝', (t) => {
  const { root, write, review } = fixture(t);
  for (const value of [undefined, null, '', 'approved', ' verified ']) {
    review(value);
    assert.match(check(root).join('\n'), /migration-review/);
  }
  write('deploy/release/migration-review.json', '{');
  assert.match(check(root).join('\n'), /migration-review/);
  review('pending_human_review');
  write('nexus_backend/migrations/postgres/009_duplicate.sql', '');
  assert.match(check(root).join('\n'), /postgres/);
});

test('缺少某一库的迁移文件时不能将其视为零份', (t) => {
  const { root } = fixture(t);
  rmSync(join(root, 'nexus_backend/migrations/sqlite/007_initial.sql'));
  assert.match(check(root).join('\n'), /sqlite/);
});

test('现行说明书也不得沿用旧审批状态，专项证据按原样保留', (t) => {
  const { root, write } = fixture(t);
  write('README.md', '迁移审批仍为 `pending_postgres_apply`');
  write('docs/old.md', '历史专项 `pending_postgres_apply`');
  assert.match(check(root, ['README.md']).join('\n'), /README\.md/);
  write('README.md', '见[状态索引](docs/CURRENT_STATUS.md)。');
  assert.deepEqual(check(root, ['README.md']), []);
});

test('本地证据写错清单数量或与待审迁移指纹不一致应阻断', (t) => {
  const { root, write } = fixture(t);
  const data = {
    schema: 'migration-release-review-v1',
    status: 'pending_human_review',
    candidate_migration_sha256: 'a'.repeat(64),
    local_verification: { inventory_count: 3, migration_sha256: 'a'.repeat(64) },
  };
  const update = () => write('deploy/release/migration-review.json', JSON.stringify(data));
  update();
  assert.deepEqual(check(root), []);
  data.local_verification.inventory_count = 2;
  update();
  assert.match(check(root).join('\n'), /inventory_count/);
  data.local_verification.inventory_count = 3;
  data.local_verification.migration_sha256 = 'b'.repeat(64);
  update();
  assert.match(check(root).join('\n'), /migration_sha256/);
});
