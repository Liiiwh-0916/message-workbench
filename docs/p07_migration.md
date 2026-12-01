# P07-01 数据库迁移说明

适用：现有 `backend-java` 的 MySQL 8.4 库。  
原则：**先备份，再迁移；迁移可重复执行；不删除旧数据。**

## 1. Forward migration

已集成到 `SchemaMigrator`，应用启动时幂等执行。手工版本如下：

```sql
ALTER TABLE message
  ADD COLUMN delivery_state VARCHAR(20) NULL,
  ADD COLUMN delivery_mode VARCHAR(20) NOT NULL DEFAULT 'DIRECT',
  ADD COLUMN delivery_reason VARCHAR(100) NULL,
  ADD COLUMN delivered_at DATETIME NULL;

-- Legacy rows: old DIRECT/local path. Do not mark EXTERNAL rows CONFIRMED.
UPDATE message
SET delivery_state = 'CONFIRMED',
    delivery_mode = 'DIRECT',
    delivery_reason = 'LEGACY_DIRECT'
WHERE role = 'ASSISTANT' AND delivery_state IS NULL;

CREATE TABLE IF NOT EXISTS integration_identity_binding (...);
CREATE TABLE IF NOT EXISTS integration_thread_binding (...);
CREATE TABLE IF NOT EXISTS integration_request (...);
```

完整 DDL 见 `src/main/resources/schema.sql` 和 `SchemaMigrator.java`。

## 2. 兼容策略

- 原有 DIRECT 调用：assistant 写入 `CONFIRMED`，历史行为保持。
- 新 EXTERNAL 调用：assistant 写入 `GENERATED`，确认接口后才 `CONFIRMED`。
- 旧历史 assistant 若 `delivery_state` 为空：历史查询按 legacy 兼容（视为 DIRECT 历史）。
- `delivery_mode` 对旧数据默认 `DIRECT`。
- 不会把无法证明已发送的 EXTERNAL 历史直接标为 `CONFIRMED`。

## 3. Rollback（需先备份）

回滚会丢失 delivery 状态和集成映射，必须确认无在途/待对账请求。

```sql
-- 1) 先导出三张 integration 表与 message 的 delivery_* 列
-- 2) 删除集成表
DROP TABLE IF EXISTS integration_request;
DROP TABLE IF EXISTS integration_thread_binding;
DROP TABLE IF EXISTS integration_identity_binding;

-- 3) 删除 message 列（MySQL 不支持 IF EXISTS 列时按实际版本调整）
ALTER TABLE message
  DROP COLUMN delivered_at,
  DROP COLUMN delivery_reason,
  DROP COLUMN delivery_mode,
  DROP COLUMN delivery_state;
```

回滚后：

- 旧代码不再识别 delivery 状态；
- 已确认/已取消的交付状态丢失；
- 必须先停止 MI 的交付确认与集成请求；
- 重新升级时重新执行 forward migration。

## 4. 验证

```sql
SELECT role, delivery_mode, delivery_state, COUNT(*)
FROM message
GROUP BY role, delivery_mode, delivery_state;

SELECT COUNT(*) FROM integration_identity_binding;
SELECT COUNT(*) FROM integration_thread_binding;
SELECT COUNT(*) FROM integration_request;
```

建议在测试库执行 `mvn test` 验证：
- 旧 DIRECT 历史仍可见；
- EXTERNAL GENERATED 不在历史/摘要；
- CONFIRMED 后进入历史；
- 重复确认幂等；
- 跨用户确认被拒绝。
