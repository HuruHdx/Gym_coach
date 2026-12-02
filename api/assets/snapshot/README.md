# 整库快照（换机 / 公司机联调）

`db_snapshot.json` 是 `api/scripts/export_db_snapshot.py` 从导出时 `DATABASE_URL` 指向的库
读出来的全表数据，用于「公司机只有代码、没有本地数据库」的场景。

## 公司机恢复

```bash
cd api
# 1) 空库整灌（会先清空快照里涉及的每张表）
uv run python scripts/import_db_snapshot.py --replace

# 2) 或者：已有数据的库按主键 upsert，不删旧行
uv run python scripts/import_db_snapshot.py

# 只看计划不写库
uv run python scripts/import_db_snapshot.py --dry-run
```

- 空库也能直接灌：脚本先跑 `init_db()` 建表补列，Postgres / SQLite 都行。
- 导入后 Postgres 的 `id` 序列会自动 `setval` 到 `max(id)`，接着正常新增不会撞主键。
- 账号照旧：`user` 表带密码哈希，用同一手机号密码登录即可。
- `api/static/`（动作图、计划封面、工坊切片）被 gitignore，**不在快照里**；要连素材一起搬，
  单独拷 `api/static/exercises`、`api/static/plans`、`api/static/studio`。

## 更新快照

```bash
cd api
uv run python scripts/export_db_snapshot.py
```

文件按「一行一条记录」写，重新导出后 `git diff` 只看得到改动的行，方便跟着业务数据一起提交。

> 数据是联调测试数据，不是生产备份；`authsession` 里若有登录 token 也会一并带上。
