# bounded-dag-test

## 项目概述

输入是一份 JSON 格式的执行计划：其中列出待办节点、节点之间的先后约束，以及供节点调用的本地替身操作。系统按约束把节点铺开，让互不依赖的分支重叠推进，同时把同时进行的工作压在上限之内；每个节点都有时间预算和有限次数的重跑机会，节点失败后其下游按既定规则继续、降级或跳过。取消请求可从外部发出并传遍整条执行链。输出是一串按时序排列的事件记录，前端用它还原各节点从等待到终态的过程。核心不变式：任意时刻处于 `RUNNING` 的节点数不超过全局上限，且只有前置节点到达 `SUCCEEDED` 后，后继节点才能离开 `PENDING`；终态取 `SUCCEEDED` / `FAILED` / `SKIPPED` / `CANCELLED` 之一。

## 目录结构

当前目录结构如下：

- `src/`：
  - `models.py`：四个 pydantic 模型与请求级约束。
  - `validation.py`：结构化校验与错误码。
  - `events.py`：append-only 事件日志与时钟协议。
  - `tools.py`：三个模拟工具与并发探针。
  - `scheduler.py`：就绪队列、信号量、重试、失败传播与取消。
  - `api.py`：运行提交、快照、取消与 SSE 端点。
- `tests/`：
  - `conftest.py`：注入时钟、确定性随机源与构造辅助。
  - `test_scheduler.py`：并发上限、依赖顺序、重试、取消与跳过传播。
  - `test_validation.py`：环依赖与缺失依赖的拒绝。
- `frontend/`：
  - `index.html`：页面骨架。
  - `src/main.ts`：交互、事件流消费与重连。
  - `src/timeline.ts`：时间线与并发序列纯函数。
  - `package.json`、`tsconfig.json`、`vite.config.ts`：构建配置。
- `docs/`：
  - `design.md`：状态机、并发不变式、失败传播、事件与校验规则。
  - `docs/adr/`：6 条 ADR 与 `INDEX.md`。
- `ai-logs/`：
  - `README.md`：会话记录说明与热力图口径。
  - `workbuddy/session-bb4cc128-fad0-49b9-b8a8-309f06f0db09.jsonl`：完整会话原生 trace。
  - `usage-heatmap/generate_heatmap.py`：用量热力图生成脚本。
  - `usage-heatmap/usage-heatmap.png`：按日会话数热力图。

## 阅读顺序

1. `README.md`：先建立项目边界与启动方式。
2. `docs/design.md`：阅读规格、状态机与并发不变式。
3. `docs/adr/INDEX.md`：阅读 6 条非显然取舍。
4. `src/scheduler.py`：阅读核心执行器如何实现调度与取消。
5. `tests/`：阅读不变式如何被确定性测试锁住。

演示页面见 `frontend/`，AI 记录见 `ai-logs/`。

## 快速开始

前置条件：Python 3.11+、Node.js 20+ 与 npm。

一条命令启动服务：

```bash
python run.py
```

该命令会在前端依赖缺失时自动执行 `npm install --no-audit --no-fund`，随后构建前端，并同时提供 API 与静态页面。测试命令：

```bash
pytest -q
```

## 验证

`pytest -q` 应输出 `14 passed`。启动 `python run.py` 后，API 与静态页面由 `http://127.0.0.1:8000` 提供；SSE 端点为 `/api/runs/{id}/events`。

## 关键决策

决策记录放在 `docs/adr/`。第一条：每个非显然取舍会在链路上留痕。

## AI 工具与假设

本项目使用 AI 辅助。策略、设计与实现记录使用 WorkBuddy；命令执行使用本机 Git CLI。完整会话与工具调用记录放在 `ai-logs/workbuddy/`，用量热力图放在 `ai-logs/usage-heatmap/`，两者均已归档。

已落地的规格要点：

- 输入 JSON 的字段与 schema 已实现为 `StepSpec` / `Plan` / `ToolConfig` / `RunRequest`，未知字段直接拒绝。
- 输出事件流的字段与 8 类事件已实现，前端据此还原执行过程。
- `n` 缺省 2，任意时刻 `RUNNING` 步骤数不超过 `n`。
- 运行终态为 `SUCCEEDED` / `FAILED` / `PARTIAL` / `CANCELLED`；步骤状态为 `PENDING` / `RUNNING` / `SUCCEEDED` / `FAILED` / `SKIPPED` / `CANCELLED`。
- 失败后按 `deps_policy` 与 `required` 判定传播；重试等待期间步骤回到 `PENDING`，不占用并发槽位。
- `python run.py` 与 `pytest -q` 已可用；启动命令会在依赖缺失时安装前端依赖并构建。
