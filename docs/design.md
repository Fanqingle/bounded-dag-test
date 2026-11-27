# 编排设计说明

## 1. 步骤状态与合法转移

六个步骤状态：`PENDING` / `RUNNING` / `SUCCEEDED` / `FAILED` / `SKIPPED` / `CANCELLED`。

| 当前状态 | 触发条件 | 下一状态 | 不这样会怎样 |
| --- | --- | --- | --- |
| `PENDING` | `deps_policy` 判定依赖满足，且 `acquire` 成功 | `RUNNING` | 依赖未满足就执行会破坏 DAG 顺序 |
| `PENDING` | `deps_policy` 判定依赖不满足 | `SKIPPED` | 下游会基于无效依赖继续，污染终态 |
| `PENDING` | 收到取消 | `CANCELLED` | 取消后仍可能启动新步骤 |
| `RUNNING` | 本次 attempt 成功 | `SUCCEEDED` | 无法区分已完成与重试中 |
| `RUNNING` | attempt 失败且 `max_attempts` 已耗尽 | `FAILED` | 失败步骤会无限重试 |
| `RUNNING` | attempt 失败但可重试 | `PENDING` | 重试无法重新进入就绪队列 |
| `RUNNING` | 收到取消 | `CANCELLED` | 协作式取消无法落地 |
| `SKIPPED` | 沿所有后代传递 | `SKIPPED` | 只跳一层会让更远后代误启动 |
| `SUCCEEDED` / `FAILED` / `SKIPPED` / `CANCELLED` | 已为终态 | 无 | 终态被改写会让运行终态不稳定 |

## 2. 并发不变式与唯一占槽点

- 不变量：任意时刻 `RUNNING` 步骤数 ≤ `n`。不这样会怎样：全局并发上限被突破，模拟工具调用失控。
- `n` 默认 2，由 `POST /api/runs` body 的 `n` 覆盖。不这样会怎样：调用方无法按环境调整并发。
- 唯一占槽点：一次 attempt 从 `acquire` 到 `finally` 中 `release` 的临界区，对应 `step_started` 至 `step_succeeded` / `step_failed` 之间。不这样会怎样：多入口持槽会让计数漂移。
- 每次尝试（含重试）必须 `acquire` / `release` 成对，`release` 写在 `finally` 中。不这样会怎样：异常路径会泄漏槽位。
- `step_queued` 与退避等待期间均不持槽。不这样会怎样：退避占槽会浪费并发额度并可能死锁。

## 3. `deps_policy` 与 `required` 的正交语义

`deps_policy` 只决定是否允许本步启动；`required` 只决定本步终态如何影响运行终态。两者互不覆盖。

| `deps_policy` | 允许启动的判定 | `required=true` 时本步 `FAILED` / `SKIPPED` | `required=false` 时本步 `FAILED` / `SKIPPED` | 不这样会怎样 |
| --- | --- | --- | --- | --- |
| `all` | 所有 `depends_on` 均为 `SUCCEEDED` | 运行终态 `FAILED` | 计入 `PARTIAL` 候选 | 必需与非必需被混为一谈 |
| `any` | 至少一个 `depends_on` 为 `SUCCEEDED` | 运行终态 `FAILED` | 计入 `PARTIAL` 候选 | 无法表达择一依赖 |
| `quorum:k` | 至少 k 个 `depends_on` 为 `SUCCEEDED` | 运行终态 `FAILED` | 计入 `PARTIAL` 候选 | 多数派依赖无法表达 |
| 任意策略 | 依赖判定不满足 → `SKIPPED`，并沿所有后代传递 | 被跳过的必需步骤使运行终态 `FAILED` | 被跳过的非必需步骤计入 `PARTIAL` 候选 | 跳过只作用一层会让更远后代误启动 |

k 的合法取值范围未在规格中定义，本版不假设范围。不这样会怎样：静默限定 k 会改变计划含义。

## 4. 运行终态判定

- `CANCELLED`：运行被取消后的终态，优先于其他判定。不这样会怎样：取消与成功同时出现时终态无法确定。
- `FAILED`：任一 `required=true` 步骤为 `FAILED` 或 `SKIPPED`；`final_text` 指明未完成的必需步骤。不这样会怎样：关键缺失会被误报为成功。
- `PARTIAL`：所有必需步骤 `SUCCEEDED`，且至少一个非必需步骤 `FAILED` / `SKIPPED`；`final_text` 说明哪些非必需步骤未提供结果。不这样会怎样：部分成功会被当作完全成功。
- `SUCCEEDED`：全部步骤 `SUCCEEDED`。不这样会怎样：完全成功无法被识别。

## 5. 事件字段与类型

字段清单：

- `seq`：单调递增长整数，同时作为 SSE 的 `id`。不这样会怎样：断线重放无法定位起点。
- `ts`：毫秒时间戳。不这样会怎样：时间线无法对齐。
- `type`：取值仅限下方事件类型清单。不这样会怎样：未知事件会破坏前端渲染。
- `run_id`：运行标识。不这样会怎样：多运行事件会混淆。
- `step_id`：可空，仅步骤级事件填写。不这样会怎样：运行级事件会被迫伪造步骤归属。
- `attempt`：可空，仅重试相关事件填写。不这样会怎样：重试事件无法区分次数。
- `payload`：结构化附加信息。不这样会怎样：事件上下文丢失。

事件类型清单：

- `run_started` / `run_finished`：运行边界。不这样会怎样：无法判断运行起止。
- `step_queued` / `step_started`：排队与执行边界。不这样会怎样：并发与排队过程不可观测。
- `step_retry_scheduled`：重试调度。不这样会怎样：重试过程不可见。
- `step_succeeded` / `step_failed` / `step_skipped`：步骤终态。不这样会怎样：步骤结果无法还原。

事件为 append-only。不这样会怎样：重放会因历史被改写而失真。

`GET /api/runs/{id}/events` 提供 SSE，每条带 `id: <seq>`，支持 `Last-Event-ID` 从指定序号重放，响应头带 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。不这样会怎样：代理缓冲会让时间线停更，重连也无法续播。

`GET /api/runs/{id}` 返回快照，供刷新与重连兜底。不这样会怎样：客户端无法在事件缺口后恢复完整状态。

客户端断开不影响运行。不这样会怎样：前端刷新会中断后台执行。

## 6. 校验规则与错误码

`StepSpec` / `Plan` / `ToolConfig` / `RunRequest` 四个模型均设 `extra="forbid"`，未知字段直接拒绝。不这样会怎样：静默丢弃会让计划语义被悄悄改写。

`StepSpec.tool` 在模型层保持 `str`，不使用 `Literal`；`unknown_tool` 由 `validation.py` 产出结构化错误。不这样会怎样：模型层枚举会绕过结构化错误契约。

| 校验项 | 错误码 | 产出 | 不这样会怎样 |
| --- | --- | --- | --- |
| `depends_on` 引用不存在的步骤 id | `missing_dependency` | 列出缺失的 id | 运行到中途才失败，无法提前拦截 |
| 步骤 id 重复 | `duplicate_step_id` | 列出重复的 id | 事件 `step_id` 无法唯一定位 |
| `depends_on` 包含自身 | `self_dependency` | 列出该 id | 自环导致永久等待 |
| 依赖图存在环 | `cycle_detected` | 输出具体路径，例如 `id_a→id_b→id_c→id_a` | 调度无法找到就绪入口 |
| `tool` 不在 `search` / `summarize` / `generate_image` 内 | `unknown_tool` | `validation.py` 结构化错误，含实际 `tool` 值 | 错误落到模拟工具层才暴露，丢失字段上下文 |

未知字段的错误码未在规格中指定，本版不新增错误码。不这样会怎样：自造错误码会改变对外契约。
