# 会计中台测试数据库保留规则

测试脚本会在仓库所在卷上检查空间。每次测试前后、手动检查时，低于 50 GiB 会向标准错误输出告警。GitHub Actions 会显示 warning。空间不足时不扩大清理范围。

## 验收入口

| 命令 | 分类 |
| --- | --- |
| `python scripts/test_accounting_offline.py <测试路径> -q` | 普通离线测试 |
| `python scripts/test_accounting_offline.py --full-acceptance <测试路径> -q` | 登记为完整离线验收，测试范围仍由传入的路径和参数决定 |
| `python scripts/test_accounting_postgres_isolated.py --config <已批准的本机隔离配置> <测试路径>` | 普通 AK05 隔离测试，可加 `--full-acceptance` |
| `python scripts/local_ci_check.py --tier full` | 完整本地 CI。fast、main 属于普通测试 |
| `python scripts/opt_acceptance.py` | 完整 OPT 验收，原有校验与报告路径保持不变 |

使用项目虚拟环境。各入口分别在 `tmp_test` 的 `offline-pytest`、`ak05-pg-runs`、`local-ci`、`opt-acceptance` 下创建全新 UUID 目录。外部 FR 开发任务可以调用上述入口，以后只管理这些入口生成的私有测试库。已有 FR 目录和历史无标记数据均保留。

## 回收范围

普通测试通过后回收本轮 scratch 和 pytest 中可识别的临时 SQLite 数据库及对应日志。每类完整验收按完成时间分别保留最近 3 次成功环境的数据库。失败测试从结束时起保留满 7 天，再由下次运行或维护命令回收。失败不会挤占 3 个成功名额。清理只对本地临时 SQLite 文件生效，保留目录、测试报告、证据与备份。不会连接、删除或重建 PostgreSQL 实例、正式数据库、开发库和外部配置路径。

结束后以原子方式记录 `.test-db.json`。未完成、强制中断、无标记、已改变、无法读取或链接异常的环境需要人工核对。并发清理使用独占标记。Windows 另检查文件占用。遇到占用时保留数据，后续仍会检查。请勿自行创建、复制或修改标记，也不要复用旧验收目录开展新的测试。

## 手动检查

- `python scripts/test_storage.py` 只检查空间和候选文件数量。
- `python scripts/test_storage.py --apply` 按同一规则处理已到期的测试库。长期空闲时可以将这条命令放到已有的本机定时任务中。
- `python -m pytest -q nexus_backend/tests/test_storage_policy.py` 在临时目录复验。

只有主文件头能识别为 SQLite 时才处理关联日志。零字节、格式不明的同名文件及其旁挂文件保留。中断信号或退出码 2 不登记完成，不能进入到期回收。普通异常仍登记失败，并从结束起保留满 7 天。
