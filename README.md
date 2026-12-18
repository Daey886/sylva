# Sylva 🌲

> **Hermes 长期记忆治理台** —— 为 Hermes Agent 提供可治理、可审核、可回滚的长期记忆层。

Sylva 不是又一个“把聊天记录塞进向量库”的记忆插件。它把长期记忆当作需要治理的数据来管理：自动沉淀先进入待审核、召回必须有相关性证据、核心记忆文件可以预览压缩再应用、所有删除都进回收站。目标是让 Agent 记得住、记得对，而且记得可控。

---

## 为什么需要 Sylva

Hermes 自带的核心记忆（`MEMORY.md` / `USER.md`）容量有限、写满即止；历史会话搜索又无法提炼成稳定的长期事实。Sylva 在 Hermes 之外补上治理层：

- **分层记忆**：Core（核心规则与偏好）、Mental Models（心智模型与红线）、年轮（Tree Rings，事件与事实沉淀）、实体关系、Checkpoint（断点上下文）。
- **治理优先**：记忆可编辑、合并、归档，删除进回收站可恢复；自动沉淀不直接生效，先进待审核由人确认。
- **召回可控**：分预算注入，Mental 按相关性选择；全文检索加词面证据门，纯语义召回有阈值，乱码与弱相关查询不会乱召回。
- **核心记忆治理**：扫描 Hermes 的 `MEMORY.md` / `USER.md` 使用率，生成压缩预览（含 diff 与逐条决策），确认后才应用，应用前自动备份、可回滚，移出项进入待审核而不是丢失。

## 功能一览

### Web 控制台

简体中文控制台，包含七个页面：

| 页面 | 用途 |
|------|------|
| 总览 | 记忆数量、待审核、最近任务与系统健康 |
| 记忆库 | 服务端搜索、筛选、排序、分页、详情、编辑、归档、回收站、批量合并、相似记忆 |
| 核心与规则 | Core、偏好、红线、目标、边界统一管理 |
| 待审核 | 自动沉淀、冲突与重复项先审核再生效 |
| 召回实验室 | 输入查询预览实际会注入 Hermes 的上下文与分数 |
| 实体图谱 | 实体邻居关系图，辅助探索记忆之间的联系 |
| 系统页 | 健康检查、任务与审计记录、备份与导出、Hermes 核心记忆文件治理 |

### 记忆治理

- 记忆可编辑、合并、归档；删除进入回收站，可恢复。
- 睡眠整理（sleep consolidation）定期扫描近期对话碎片，用 LLM 提炼事实与心智模型，**只生成待审核项**，不直接改动生效记忆。
- 审计日志记录关键操作，可追溯。

### 召回（inject）

每轮 LLM 请求前，Sylva 按相关性与字符预算组装上下文：Core + 相关 Mental Models + Checkpoint + 年轮召回 + 实体关系。

- 全文检索：SQLite FTS5 `trigram`，支持中英文子串匹配，并有词面证据门过滤碎片命中。
- 语义检索：可选 FastEmbed 本地向量，与全文检索混合排序；未安装时自动降级为纯全文检索。
- 弱匹配修复：纯语义相似度低于阈值且无词面重叠时不召回，避免无关记忆污染上下文。

### Hermes 核心记忆治理

- 扫描 `MEMORY.md` / `USER.md` 的字符使用率与条目构成。
- 生成压缩预览：原文、压缩版、diff、逐条保留/移出决策一目了然。
- 应用前校验原文未被改动，自动备份，原子写入；移出的条目进入 Sylva 待审核。
- 支持拒绝预览与一键回滚到应用前状态。

### 三大原语

| 原语 | 时机 | 说明 |
|------|------|------|
| `inject` | 请求前 | 按相关性与预算组装上下文并注入 |
| `ingest` | 请求后 | 原子写入年轮，内容哈希幂等防重 |
| `ring` | 闲时 | 年轮整理：去重、合并与遗忘衰减 |

## 快速开始

要求 Python ≥ 3.10。

```bash
git clone https://github.com/Daey886/sylva.git
cd sylva
pip install -e .               # 核心：FTS5 全文召回
pip install -e ".[semantic]"   # 可选：FastEmbed 语义召回（未装自动降级）
```

### 启动服务与控制台

```bash
# 仅监听本机（推荐，见下方安全说明）
SYLVA_AUTH_TOKEN=<自设的访问令牌> \
  uvicorn sylva.api:app --host 127.0.0.1 --port 8420
```

浏览器打开 `http://127.0.0.1:8420`，用访问令牌登录控制台。数据库默认位于 `~/.sylva/sylva.db`（SQLite WAL 模式），可用环境变量 `SYLVA_HOME` 覆盖目录。

### CLI

```bash
sylva ingest "用户偏好使用 SQLite WAL 模式" --type fact   # 写入一条记忆
sylva inject "数据库方案"                                  # 请求前召回上下文
sylva core set developer "<名字>"                          # 核心记忆管理
sylva core list
sylva checkpoint set sess_main "上次任务停在第四阶段"      # 断点上下文
sylva checkpoint get
sylva ring --ttl-days 30                                  # 年轮整理
```

### 接入 Hermes

`integrations/` 下提供 Hermes 钩子脚本：

```bash
cp integrations/hermes-hook.sh ~/.hermes/agent-hooks/sylva-hook.sh
chmod +x ~/.hermes/agent-hooks/sylva-hook.sh
~/.hermes/agent-hooks/sylva-hook.sh --selftest   # 自检
```

在 `~/.hermes/config.yaml` 注册 `hooks.pre_llm_call` 后，Sylva 会在每轮请求前召回相关记忆注入上下文；回复后的沉淀与每日睡眠整理可分别用 `hermes-ingest.sh` 与 `sylva-sleep.sh` 接入（按需启用）。

## 配置

| 环境变量 | 说明 | 默认 |
|----------|------|------|
| `SYLVA_HOME` | 数据目录（数据库所在处） | `~/.sylva` |
| `SYLVA_AUTH_TOKEN` | 控制台/API 访问令牌，强烈建议设置 | 空（不鉴权，仅限本机调试） |
| `SYLVA_LLM_BASE_URL` | 睡眠整理等 LLM 调用的接口地址 | 内置默认 |
| `SYLVA_LLM_API_KEY` | LLM 接口密钥 | 空 |
| `SYLVA_LLM_MODEL` | LLM 模型名 | 内置默认 |
| `SYLVA_LLM_API_MODE` | 接口模式（如 Responses 流式） | 自动 |
| `SYLVA_LLM_TIMEOUT` | LLM 调用超时秒数 | `90` |

LLM 配置也可在控制台的设置页写入（settings 表优先于环境变量）。密钥只应放在环境变量或本机设置中，**不要提交到仓库**。

## 安全说明

- **默认只应在局域网或本机部署。** 记忆库包含个人长期信息，不要把控制台直接暴露到公网；如需远程访问，请走 VPN / 内网穿透并保留鉴权。
- 务必设置 `SYLVA_AUTH_TOKEN`；登录使用 HttpOnly cookie，令牌不出现在 URL 中。
- 备份数据库文件（`sylva.db`）即备份全部记忆，建议定期异地备份并做恢复测试。
- 自动沉淀先进待审核是刻意设计：不要为了省事绕过审核直接生效。

## 开发与测试

```bash
pip install -e ".[dev]"
ruff check .     # 代码检查（CI 门禁同款）
pytest -v        # 测试
```

CI（GitHub Actions）在每次 push / PR 到 `main` 时运行 Ruff 与全部测试。

## 项目结构

```
sylva/
├── core.py          # 存储微内核：SQLite WAL + FTS5 trigram
├── search.py        # 双轨检索：全文 + 语义，相关性门控
├── primitives.py    # 三大原语：inject / ingest / ring
├── governance.py    # 治理：编辑/合并/归档/回收站/待审核
├── core_memory.py   # Hermes 核心记忆扫描/压缩预览/应用/回滚
├── consolidate.py   # 睡眠整理与沉淀
├── relations.py     # 实体关系与邻居图谱
├── reflexion.py     # 反思提炼
├── llm.py           # LLM 调用（支持 Responses 流式）
├── dashboard.py     # Web 控制台入口
├── web/             # 控制台前端（HTML/CSS/JS）
├── cli.py           # Typer 命令行入口
└── api.py           # FastAPI HTTP 服务与鉴权
integrations/        # Hermes 钩子脚本
tests/               # 测试
docs/                # 设计文档与 ADR
```

## 设计理念

- **年轮哲学**：记忆如树木年轮般致密沉淀，拒绝浮肿与上下文噪声污染。
- **治理优先于自动化**：宁可多一步审核，也不让错误记忆悄悄生效。
- **单库极简**：一个 SQLite 文件（WAL + FTS5）承载全部记忆，易备份、易迁移、易审计。

架构决策见 [ADR-001](docs/adr/ADR-001-microkernel-architecture.md)，控制台重构记录见 [docs/redesign-20261218.md](docs/redesign-20261218.md)。

## License

MIT
