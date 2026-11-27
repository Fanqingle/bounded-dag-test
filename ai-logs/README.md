# AI 会话与工具调用记录

## 使用的工具与模型

- 对话与实现工具：WorkBuddy（本题全程）。
- 命令执行：本机 Git CLI；构建与校验命令均由 WorkBuddy 的工具调用发起。
- 模型标识（按 trace 中实际字段统计）：
  - `hy4-flash-free`：425 次；同一调用的 `requestModelId` 为 `hy4flash-free`（425 次），`requestModelName` 为 `Hy4 flash`（425 次）。
  - `hy4-flash`：7 次。
- 本题未使用无法导出工具调用的其他 AI 工具；本机无 Claude Code 历史会话。

## 文件与导出方式

- `workbuddy/session-bb4cc128-fad0-49b9-b8a8-309f06f0db09.jsonl`：WorkBuddy 会话的原生 trace，直接复制，未重新序列化。
- 首次归档时：547 行，3,072,278 字节，sha256 `516078d376ac0476f2f95a298ffc1a88b6400e60f6a0178ecafbd5626b311212`。
- 记录类型包括 `session-meta`、`message`、`function_call`、`function_call_result`、`reasoning`、`file-history-snapshot`、`ai-title`、`acp-terminal-state`、`context-usage`。
- 严格密钥模式（`sk-` 后接长字面量、`Bearer ` 后接长字面量、`api_key`/`password`/`token` 的 JSON 赋值）扫描结果为 0 命中，因此未做任何字节替换；说明文字中出现这些词不属于密钥字面量。
- 文件未经格式化、截断、摘要或摘录；唯一允许的例外是真实密钥值替换为 `[REDACTED]`，本次未触发。

## 会话对应的提交

按时间顺序，本题提交与覆盖内容如下：

1. `ca36620 add project overview and run instructions`：README 首提交，确定问题边界、输出形态与不变式。
2. `b256d6b add orchestration design doc`：状态转移、并发占槽点、失败传播、运行终态与事件契约的设计文档。
3. `878e5c5 add architecture decision records`：六条 ADR 与索引，记录调度器形态、事件日志优先等取舍。
4. `d5da3d6 add plan schema and validation`：四个 pydantic 模型与结构化校验错误。
5. `8adec7f add bounded dag scheduler with retry and cancellation`：事件日志、模拟工具、就绪队列与信号量调度器。
6. `b22e209 add orchestration tests`：首批测试底座与确定性时钟。
7. 超时与事件缺口：本仓库无独立提交；相关语义随调度核心与测试轮次落地。
8. API 与 SSE：本仓库此前无 `src/api.py`，相关内容在 `6ef8190` 中随示例规划一并新建。
9. 扩展测试：本仓库无独立提交；追加断言随 `774b2f3` 落地。
10. `774b2f3 make concurrency tests deterministic`：BarrierClock、DeterministicRng 与 12 函数／14 例稳定测试。
11. `6ef8190 fix example plan to match demo script`：五步示例规划、422 校验与 API 端点。
12. `26958e8 add timeline and debug panel ui`：前端时间线、并发折线、调试面板与事件流水。
13. `7a82012 make clean clone runnable`：`run.py` 自动安装并构建前端，README 快速开始，锁定依赖。
14. 补快照：随后生成，仅更新本目录内的 trace 文件与对应数字。

## 无法导出工具调用的工具

- 本题未使用此类工具；Claude Code 本机无历史会话。

## 用量热力图

- 数据源：WorkBuddy 本地 `sessions` 表，只读打开 `~/.workbuddy/workbuddy.db`。
- 生成脚本：`ai-logs/usage-heatmap/generate_heatmap.py`，仅使用 PIL，不依赖 matplotlib。
- 输出图片：`ai-logs/usage-heatmap/usage-heatmap.png`，830×386 像素，39,648 字节。
- 覆盖日期范围：2026-06-06 至 2026-11-27，共 106 个有数据的日期，超过题目要求的 3 个月。
- 每日口径：`sessions.created_at` 按本地日期聚合的会话数；按周排列，格内数字为日期。
