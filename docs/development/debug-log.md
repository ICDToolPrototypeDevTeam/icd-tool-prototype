# 问题排查记录

本文档用于记录 **ICD工具原型** 开发和验证过程中出现的问题、原因分析、修复方式和验证结果。

## 1. 记录原则

1. 每个明确问题单独记录；
2. 问题应尽量包含复现方式、原因分析、修复内容和验证结果；
3. 不记录与问题无关的开发过程；
4. 不记录大段无关日志；
5. 不在问题排查过程中顺手扩大修改范围；
6. 如果问题尚未定位，应明确标记为“未定位”；
7. 如果问题尚未验证，应明确标记为“尚未验证”。

## 2. 问题状态

建议问题状态包括：

| 状态              | 含义         |
| --------------- | ---------- |
| `open`          | 问题已发现，尚未解决 |
| `investigating` | 问题正在定位     |
| `fixed`         | 已完成修复      |
| `verified`      | 已验证修复有效    |
| `wontfix`       | 确认暂不修复     |
| `duplicate`     | 与已有问题重复    |

## 3. 问题编号规则

建议问题编号格式如下：

```text
BUG-YYYYMMDD-序号
```

示例：

```text
BUG-20260610-001
BUG-20260610-002
```

## 4. 记录模板

```text
## BUG-YYYYMMDD-001：问题标题

### 状态

open / investigating / fixed / verified / wontfix / duplicate

### 发现日期

YYYY-MM-DD

### 关联 Issue / PR

- Issue #编号
- PR #编号

### 问题现象

简要说明问题表现。

### 复现方式

1. 
2. 
3. 

### 影响范围

说明影响的功能、模块或文件。

### 原因分析

说明定位到的原因。  
如尚未定位，应写“尚未定位”。

### 修复方案

说明采用的最小修复方案。

### 修改文件

1. 
2. 

### 验证方式

1. 

### 验证结果

说明验证是否通过。  
如尚未验证，应写“尚未验证”。

### 遗留问题

1. 
```

## 5. 问题记录

### BUG-20260611-001：后端模块导入路径错误导致 uvicorn 启动失败

#### 状态

verified

#### 发现日期

2026-06-11

#### 关联 Issue / PR

- Issue #3

#### 问题现象

执行 `uvicorn app.main:app --reload --port 8000` 时报错：

```
ModuleNotFoundError: No module named 'models'
```

#### 复现方式

1. 进入 `backend/` 目录
2. 执行 `uvicorn app.main:app --host 127.0.0.1 --port 8000`
3. 访问 `/api/health` 报错

#### 影响范围

后端无法启动，所有 API 接口不可用。

#### 原因分析

`main.py`、`job_manager.py`、`pipeline.py` 中使用了 `from models import ...`、`from job_manager import ...`、`from pipeline import ...` 等导入路径。

当 uvicorn 从 `backend/` 目录启动时，Python 模块搜索路径为 `backend/` 目录本身，而非 `backend/app/`。因此 `models.py`（实际位于 `backend/app/models.py`）无法通过 `from models` 找到，必须使用 `from app.models` 路径。

#### 修复方案

统一修改所有后端模块内的导入路径，使用 `app.` 前缀：

- `from models import ...` → `from app.models import ...`
- `from job_manager import ...` → `from app.job_manager import ...`
- `from pipeline import ...` → `from app.pipeline import ...`

#### 修改文件

1. `backend/app/main.py`
2. `backend/app/job_manager.py`
3. `backend/app/pipeline.py`

#### 验证方式

1. `curl http://127.0.0.1:8000/api/health` 返回 `{"status":"ok"}`

#### 验证结果

已验证通过。后端正常启动，health 接口返回正常。

---

### BUG-20260611-002：pipeline.py 内部占位模块导入路径错误

#### 状态

verified

#### 发现日期

2026-06-11

#### 关联 Issue / PR

- Issue #3

#### 问题现象

通过 `POST /api/eoicd/analyze` 创建任务后，任务状态立即变为 `failed`，错误信息为：

```
任务处理失败: No module named 'parsers'
```

#### 复现方式

1. 启动后端 `uvicorn app.main:app --host 127.0.0.1 --port 8000`
2. 执行 `curl -X POST /api/eoicd/analyze` 上传 mock 文件
3. 查询任务状态 `GET /api/jobs/{job_id}` 返回 `failed`

#### 影响范围

端到端流程无法完成，pipeline 执行失败。

#### 原因分析

`pipeline.py` 中使用 `from parsers.placeholder import ...`、`from crew.placeholder import ...` 等导入路径，但 uvicorn 从 `backend/` 目录运行，`parsers/` 等目录实际位于 `backend/app/parsers/`。因此必须使用 `from app.parsers.placeholder import ...` 路径。

#### 修复方案

修改 `pipeline.py` 中所有模块占位导入路径：

- `from parsers.placeholder import ...` → `from app.parsers.placeholder import ...`
- `from crew.placeholder import ...` → `from app.crew.placeholder import ...`
- `from scoring.placeholder import ...` → `from app.scoring.placeholder import ...`
- `from docx.placeholder import ...` → `from app.docx.placeholder import ...`

#### 修改文件

1. `backend/app/pipeline.py`

#### 验证方式

1. `POST /api/eoicd/analyze` 创建任务
2. `GET /api/jobs/{job_id}` 查询状态，确认任务从 `pending` → `running` → `completed`
3. `GET /api/jobs/{job_id}/outputs/requirements` 下载文档返回 200

#### 验证结果

已验证通过。任务正常完成，下载接口返回 200，输出文件已生成。

---

### BUG-20260612-001：Docker Compose 环境下前端 Vite proxy 404

#### 状态

verified

#### 发现日期

2026-06-12

#### 关联 Issue / PR

- Issue #4

#### 问题现象

使用 Docker Compose 启动前后端服务后，前端点击"提交分析"按钮，浏览器返回 `404 Not Found`。Chrome F12 Network 显示：
- 请求网址：`http://localhost:3000/api/eoicd/analyze`
- 状态代码：404

#### 复现方式

1. `docker-compose up --build`
2. 浏览器访问 `http://localhost:3000`
3. 上传文件并点击"提交分析"
4. 浏览器返回 404

#### 影响范围

Docker Compose 环境下前端无法调用后端 API，端到端流程中断。

#### 原因分析

端口 3000 被**两个进程**同时监听：

| 进程 | PID | 地址 | 说明 |
|---|---|---|---|
| Docker 容器（Vite） | 29672 | `0.0.0.0:3000` | 正常 |
| 本地 Node 进程（旧的 Vite dev server） | 25996 | `[::1]:3000` | 未关闭 |

浏览器优先走 IPv6 `[::1]:3000`，连接到本地旧进程（PID 25996），该进程不是 Vite 开发服务器，返回 404。而 Docker 容器监听在 `0.0.0.0:3000`，浏览器 IPv4 连接正常，但 IPv6 被旧进程截获。

#### 修复方案

1. 杀掉占用 `[::1]:3000` 的本地 Node 进程：`taskkill /PID 25996 /F`
2. 以后每次启动 Docker Compose 前，确认没有其他 Node 进程占用 3000 端口
3. vite.config.ts 的 proxy 配置本身正确（`target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000'`），Docker 中设置为 `http://host.docker.internal:8000`

#### 修改文件

1. `frontend/vite.config.ts`（proxy target 配置）
2. `docker-compose.yml`（VITE_PROXY_TARGET 环境变量）
3. `frontend/Dockerfile`（简化，仅保留基础镜像）

#### 验证方式

1. `docker-compose down`
2. 确认无本地 node 进程占用 3000 端口：`netstat -ano | grep ":3000"`
3. `docker-compose up --build`
4. `curl http://localhost:3000/api/health` 返回 HTML（Vite 页面，非 404）
5. 前端上传文件，任务状态变为 `completed`，下载链接可用

#### 验证结果

已验证通过。杀掉 PID 25996 后，端到端流程正常：任务 `pending` → `running` → `completed`，结果摘要显示需求条目数 3、差异条目数 2，两个 docx 下载链接可用。

### BUG-20260617-001：Docker Compose 启动时 `.env` 文件缺失导致启动失败

#### 状态

verified

#### 发现日期

2026-06-17

#### 关联 Issue / PR

- Issue #5

#### 问题现象

执行 `docker compose up --build` 时报错：

```
env file C:\Users\wdtjx\Desktop\icd-tool-prototype\backend\.env not found:
GetFileAttributesEx ...: The system cannot find the file specified.
```

#### 复现方式

1. 在项目根目录执行 `docker compose up --build`
2. 启动过程中抛出 `.env not found` 错误，容器未启动

#### 影响范围

Docker Compose 启动流程；Issue #5 提交前的阻塞性 bug。

#### 原因分析

`docker-compose.yml` 中 `env_file: ./backend/.env` 强制要求 `.env` 文件存在；但项目规则规定 `.env` 不入 Git，由用户本地创建（仅 `backend/.env.example` 作为占位）。本 Issue 引入 24 个真实 Provider 环境变量（MINIMAX_*/DEEPSEEK_*），用户可能还没填本地 `.env`，必须让 `.env` 可选。

#### 修复方案

把 `env_file: ./backend/.env` 改为 Docker Compose v2.24+ 支持的 optional 形式：

```yaml
env_file:
  - path: ./backend/.env
    required: false
```

`environment` 段已用 `${VAR:-default}` 形式给所有变量留好兜底，因此缺 `.env` 不会导致任何变量未定义。

#### 修改文件

1. `docker-compose.yml`

#### 验证方式

1. 故意不创建 `backend/.env`，执行 `docker compose up --build`
2. 容器应正常启动，`backend-1` 日志显示 `Uvicorn running on http://0.0.0.0:8000`
3. `GET /api/health` 返回 `{"status":"ok"}`
4. `USE_MOCK_LLM=1` 环境下端到端可 completed，4 个下载接口 200

#### 验证结果

已验证通过。删除 `backend/.env`（如果存在）后 `docker compose up --build` 直接成功；当前 Docker Compose 版本 v5.1.4 支持 `required: false` 语法。

#### 遗留问题

如未来 Docker Compose 降级到 < v2.24，需回退为 `env_file: ./backend/.env` 并要求用户本地创建 `.env`，或全部使用 `environment` 占位。

---

### BUG-20260617-002：Docker Compose 构建失败：uvicorn 版本与 crewai 间接依赖 mcp 冲突

#### 状态

verified

#### 发现日期

2026-06-17

#### 关联 Issue / PR

- Issue #5

#### 问题现象

`docker compose up --build` 后端镜像构建阶段失败：

```
ERROR: Cannot install crewai, uvicorn==0.27.1 and uvicorn[standard]==0.27.1
because these package versions have conflicting dependencies.

The conflict is caused by:
  - The user requested uvicorn==0.27.1
  - uvicorn[standard] 0.27.1 depends on uvicorn 0.27.1
  - chromadb 1.1.0 depends on uvicorn>=0.18.3
  - mcp 1.16.0+ depends on uvicorn>=0.31.1; sys_platform != "emscripten"

ERROR: ResolutionImpossible
```

#### 复现方式

1. 还原 `backend/requirements.txt` 中 `uvicorn[standard]==0.27.1`
2. `docker compose up --build`（全新环境，无 cache）
3. 后端镜像构建在 `pip install` 阶段失败，容器未启动

#### 影响范围

Docker Compose 启动；Issue #5 端到端 Docker 验证阻塞性 bug。本地 `uvicorn app.main:app` 不受影响（本地 mcp 旧版与 uvicorn 0.27.1 共存绕开了冲突）。

#### 原因分析

- `backend/requirements.txt` Issue #3 锁定 `uvicorn[standard]==0.27.1`；
- Issue #5 引入 `crewai>=1.0`，其间接依赖 `mcp>=1.16.0` 强制要求 `uvicorn>=0.31.1`；
- pip 解析器无法调和，抛出 `ResolutionImpossible`；
- 本地 `uvicorn` 直接启动能跑通，是因为本地已经装过 `mcp` 旧版 + `uvicorn 0.27.1` 形成的"既成"环境绕开了冲突；Docker 是全新环境，必须解决所有传递依赖。

#### 修复方案

按最小修改原则，**仅**把 `uvicorn` 范围放宽为 `>=0.31.1,<0.37`（与 `starlette<0.37,>=0.36.3` 兼容）：

```diff
- uvicorn[standard]==0.27.1
+ uvicorn[standard]>=0.31.1,<0.37
```

不修改 FastAPI / Starlette / CrewAI 任何版本。

#### 修改文件

1. `backend/requirements.txt`

#### 验证方式

1. `docker compose up --build` 重新构建
2. 后端镜像构建成功（pip 解析出 uvicorn 0.36.1）
3. 容器启动，`Uvicorn running on http://0.0.0.0:8000`
4. 端到端 4 个下载接口 200

#### 验证结果

已验证通过。`docker compose up --build` 构建成功，镜像缓存后 `docker compose up` 启动 2 秒内完成；端到端 5 个 API 全部 200，4 份 docx 在主机端可见。

#### 遗留问题

- 未来若 crewai 升级到 2.x，uvicorn / starlette 范围可能需要再次调整；
- sse-starlette 3.4.4 仍要 starlette>=0.49.1，与 fastapi 0.109.2 软冲突；当前通过锁定 starlette 0.36.3 绕过，未见运行期影响。

---

### BUG-20260617-003：Docker volume 路径不匹配，容器内输出文件不持久化到主机

#### 状态

verified

#### 发现日期

2026-06-17

#### 关联 Issue / PR

- Issue #5

#### 问题现象

`docker compose up --build` 启动后，后端容器内 `POST /api/eoicd/analyze` 创建任务并生成 4 份 docx，下载接口全部 HTTP 200；但主机端 `backend/app/output/{job_id}/` 下**看不到**任何文件。`docker exec` 进容器发现 docx 实际写到 `/app/app/output/{job_id}/`，而非 docker-compose.yml 中 volume 挂载的 `/app/output`。

#### 复现方式

1. `docker compose up --build`
2. `POST /api/eoicd/analyze` 上传样例文件
3. `GET /api/jobs/{id}/outputs/requirements` 返回 200 + 正确 docx
4. 检查主机端 `backend/app/output/{job_id}/` → 不存在该 job 目录
5. `docker exec icd-tool-prototype-backend-1 ls /app/output` → 没有该 job 目录
6. `docker exec icd-tool-prototype-backend-1 ls /app/app/output` → 该 job 目录存在

#### 影响范围

- Docker 部署下，所有任务生成的 docx / 上传的输入文件**仅存在于容器内**，容器重启即丢失；
- 端到端演示体验受损（用户找不到产物文件）；
- 实际功能正常（API + 下载都 200），所以**未**阻塞前两次 Issue #5 验证，但属于显著缺陷。

#### 原因分析

- `backend/app/main.py` 通过 `TASK_DIR = Path(__file__).parent / 'output'` 计算输出目录。在容器内 `__file__ = /app/app/main.py`，因此 `TASK_DIR = /app/app/output`；
- `docker-compose.yml` 原 volume 挂载 `./backend/app/output:/app/output`，把主机目录挂到了容器内**错误的位置** `/app/output`；
- 容器内 `main.py` 写到 `/app/app/output/...`（容器层），volume 不会拦截，导致文件不持久化到主机；
- 此 bug 早在 Issue #4 引入 docker-compose.yml 时就存在，Issue #5 之前没暴露是因为本地 uvicorn 测试时 `Path(__file__).parent = backend/app`，`backend/app/output` 与代码计算路径一致，未出现差异。

#### 修复方案

按最小修改原则，**仅**把 volume 挂载目标改为 `/app/app/output`：

```diff
volumes:
- - ./backend/app/output:/app/output
+ - ./backend/app/output:/app/app/output
```

不修改 `main.py` 路径计算逻辑（保持与 Issue #4 一致，避免扩大修改面）。

#### 修改文件

1. `docker-compose.yml`

#### 验证方式

1. `docker compose up --build` 重新启动
2. `POST /api/eoicd/analyze` 创建任务
3. `GET /api/jobs/{id}/outputs/{requirements,minimax-requirements,deepseek-requirements,difference-report}` 4 个接口全部 200
4. 检查主机端 `backend/app/output/{job_id}/` → **应能看到** 4 份 docx + 上传文件
5. `docker compose down` 销毁容器，再次 `docker compose up`
6. 重新创建新任务 → 新 docx 仍出现在主机 `backend/app/output/{新job_id}/`

#### 验证结果

已验证通过。任务 `642da9c0-b656-4af1-b748-be693e07f800` 生成的 4 份 docx 在主机端 `backend/app/output/642da9c0-.../` 可见，文件大小与 API content-length 一致（37632 / 37696 / 37806 / 38146 字节）。`docker compose down` 销毁容器后主机文件仍保留（volume 不会随容器销毁而删除）。

#### 遗留问题

- `main.py` 仍使用 `Path(__file__).parent / 'output'` 这种"隐式相对路径"约定，对打包/部署路径敏感；后续如做正式镜像（PyInstaller / wheel）需考虑改为显式配置项；本 Issue 不处理。
- 容器销毁**不会**删除主机端 output 目录（这是预期行为，但若希望"任务完成即清理"需另外加 cleanup 逻辑）。

---

### BUG-20260622-001：CrewAI Process.sequential 上下文污染导致双模型 scoring 输出完全一致

#### 状态

verified

#### 发现日期

2026-06-22

#### 关联 Issue / PR

- Issue #16

#### 问题现象

真实 MiniMax / DeepSeek 跑 scoring 阶段时，两个模型对同一 chunk 的 2 份候选的评分结果（score 值、recommended_is_best 标记、评语）完全一致，看不出任何区分度。无论在 Agent 定义中如何调整角色描述和 temperature，输出始终相同。

#### 复现方式

1. `USE_MOCK_LLM=0` 启动后端
2. 上传样例文件创建任务
3. 查看 scoring 输出：MiniMax 和 DeepSeek 的 `ChunkAgentScoreResult` 完全一致

#### 影响范围

Scoring 阶段失去多模型交叉验证意义；评分择优结果不可信。

#### 原因分析

CrewAI 的 `Process.sequential` 模式下，前序 Task 的 raw output 会被自动注入到后续 Task 的上下文中（即使未显式设置 `context` 参数）。scoring crew 中 4 个 scoring Task 顺序执行，第一个 Task 的输出（含完整评分 JSON）被注入第二个 Task，第二个被注入第三个……导致后续模型直接复读前序输出。

#### 修复方案

在所有 generation 和 scoring Task builder 中显式设置 `context=None`，阻止 CrewAI 自动将前序 Task 的 raw output 注入后续 Task 上下文。

#### 修改文件

1. `backend/app/crew/tasks.py`

#### 验证方式

1. 重新运行 scoring 流程，检查双模型评分结果是否有明显区分度
2. 确认不同模型的 score 值和 recommended_is_best 不再完全相同

#### 验证结果

已验证通过。`context=None` 后双模型 scoring 输出有明显区分度。

---

### BUG-20260622-002：多模型共用 OPENAI_API_KEY 导致凭证冲突

#### 状态

verified

#### 发现日期

2026-06-22

#### 关联 Issue / PR

- Issue #16

#### 问题现象

同时配置 MiniMax 和 DeepSeek 后，其中一个模型的 API 调用返回认证错误或路由到错误的 Base URL。

#### 复现方式

1. 在 `.env` 中同时配置 `MINIMAX_API_KEY`、`MINIMAX_BASE_URL`、`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`
2. 由于 litellm 默认读取 `OPENAI_API_KEY` 和 `OPENAI_BASE_URL` 环境变量，两个模型共用同一组凭证导致冲突

#### 影响范围

真实 LLM 模式下，MiniMax 和 DeepSeek 无法同时正常工作。

#### 原因分析

LiteLLM 默认从 `OPENAI_API_KEY` / `OPENAI_BASE_URL` 环境变量读取凭证。两个模型配置不同的 API Key 和 Base URL 时，无法通过单一环境变量区分。

#### 修复方案

实现 `_provider_creds` 字典 + `_litellm_with_fallback` 函数：按模型名动态匹配凭证，在每次 API 调用时注入正确的 api_key 和 api_base，不依赖全局 `OPENAI_API_KEY` 环境变量。

#### 修改文件

1. `backend/app/llm/factory.py`

#### 验证结果

已验证通过。双模型各自使用正确的 API Key 和 Base URL，不再冲突。

---

### BUG-20260627-002：DeepSeek TOOLS mode 禁用 thinking 导致 scoring 质量下降

#### 状态

verified

#### 发现日期

2026-06-27

#### 关联 Issue / PR

- Issue #17-18-19

#### 问题现象

DeepSeek 在 TOOLS mode 下 `thinking=disabled`（CrewAI/Instructor 强制要求），导致 scoring 等复杂推理任务质量下降，评分结果缺乏区分度和合理理由。

#### 复现方式

1. DeepSeek TOOLS mode 下运行 scoring
2. 观察评分结果：分数分布集中、评语泛泛、缺乏横向对比理由

#### 影响范围

DeepSeek scoring 质量和可信度。

#### 原因分析

CrewAI 的 TOOLS mode 规范要求 `thinking=disabled`（否则 tool_calls 可能被 `<think>` 标签干扰）。但 DeepSeek V4 的 scoring 等复杂推理任务需要 thinking 能力才能产出有区分度的评分。

#### 修复方案

将 DeepSeek 路径从 `Mode.TOOLS` + `thinking=disabled` 切换为 `Mode.MD_JSON` + thinking 保留。新增 `extract_json_from_codeblock()` 函数，从 DeepSeek 的 markdown 代码块输出中自动跳过 `<think>` 标签提取 JSON，恢复 thinking 能力的同时确保结构化输出正确。

#### 修改文件

1. `backend/app/llm/factory.py`

#### 验证方式

1. DeepSeek MD_JSON 模式下运行 scoring
2. 检查评分结果是否有明显区分度
3. 确认 JSON 解析正确（markdown 代码块 → Pydantic 对象）

#### 验证结果

已验证通过。DeepSeek MD_JSON + thinking 模式下 scoring 质量明显恢复，JSON 解析正确。

---

### BUG-20260629-001：Excel 数据在 chunk → task → prompt 链路中字段错位

#### 状态

verified

#### 发现日期

2026-06-29

#### 关联 Issue / PR

- Issue #17-18-19 后续清理

#### 问题现象

`tasks.py` 中 generation task 构建时传入 `excel_data=chunk.tables`，但 `chunk.tables` 的语义是 Word 内嵌表格。Word+Excel 路径下 LLM 收到的是 Word 表格而非 Excel 数据；Excel-only 路径下碰巧正确（因为 `tables` 被误填了 `build_nested_sheets()` 的输出）。

同时 `chunk.excel_data`（类型为 `ParsedEoICDExcel`）虽然被 parser 赋值，但 tasks.py 从未读取，属于死字段。

#### 原因分析

`_excel_to_chunk()` 中把 `build_nested_sheets()` 结果放入 `tables` 字段（`list[dict]`），原始 `ParsedEoICDExcel` 放入 `excel_data`。tasks.py 读取 `chunk.tables` 当 Excel 数据传，恰好绕过了 `excel_data` 字段。两个字段语义和赋值都错位了。

#### 修复方案

1. `EoICDChunk.excel_data` 类型从 `Optional[ParsedEoICDExcel]` 改为 `list[dict]`，直接存 `build_nested_sheets()` 输出
2. `_excel_to_chunk()`: `tables=[]`，`excel_data=build_nested_sheets(parsed_excel)`
3. `parse_inputs()` Word+Excel 路径: `build_nested_sheets(eoicd_excel)` 替代原始 `ParsedEoICDExcel`
4. `tasks.py`: `excel_data=chunk.tables` → `excel_data=chunk.excel_data`

#### 修改文件

1. `backend/app/models.py`
2. `backend/app/parsers/__init__.py`
3. `backend/app/crew/tasks.py`

#### 验证方式

1. 容器内验证 `EoICDChunk.excel_data` 类型为 `list[dict]`
2. Excel-only 路径下 generation prompt 收到的 excel_data 为三层嵌套结构

#### 验证结果

代码验证已通过。实际 Excel 上传测试待进行。

---

### BUG-20260730-001：追溯表预筛选因数据覆盖不全导致可匹配 HLR 被误判为"无匹配"

#### 状态

verified

#### 发现日期

2026-07-30

#### 关联 Issue / PR

- Issue #43：追溯表预筛选兜底机制与协议开销字段过滤

#### 问题现象

上传包含追溯表的 V4 任务后，部分 HLR 在追溯表预筛选阶段被标记为"无匹配"，但经全量 EoICD 匹配验证后这些 HLR 实际存在可匹配的 EoICD Block。追溯表数据覆盖不全时，预筛选反而缩小了搜索范围导致漏判。

同时，A429 协议开销字段（如 `xxx/SDI`、`xxx/LABEL` 等）出现在追溯索引的有效候选列表中，这些 block_key 本身不应参与匹配却占用了索引空间。

#### 原因分析

1. 追溯 Excel 中标注的 ICD 映射关系（ERD → ICD Label）可能不完整，部分 HLR 的 label 在追溯表中没有对应映射条目，导致 `hlr_to_blocks` 索引中无该 HLR 的候选 block。
2. 旧流程中预筛选结果直接作为最终匹配结果，无兜底机制，导致预筛选失败的 HLR 直接判为"无匹配"。
3. `trace_parser.py` 在构建 block_key 映射时未过滤协议开销后缀（`/SDI`、`/LABEL`、`/PARITY`、`/SSM`、`/OCTLBL`），导致无意义的协议开销 block 混入候选列表。

#### 修复方案

1. `trace_parser.py`：新增 `_PROTOCOL_BLOCKKEY_SUFFIXES` 常量，在 `build_trace_index()` 的 block_key 映射阶段过滤以协议开销后缀结尾的条目。
2. `pipeline.py`：`_match_reverse_with_trace()` 中，Group A 预筛选完成后收集"无匹配"HLR，对它们触发全量 EoICD 匹配作为兜底；新增 `_count_match_types()` 辅助函数统计兜底前后匹配分布。

#### 修改文件

1. `backend/app/v4/matching/traceability/trace_parser.py`
2. `backend/app/v4/pipeline.py`

#### 验证方式

1. 上传包含追溯表的 V4 任务，检查后端日志确认兜底触发情况
2. 检查反向匹配结果中无匹配 HLR 数量是否合理减少
3. 验证协议开销 block_key 不出现在追溯索引中

#### 验证结果

已验证通过。兜底机制确保追溯表预筛选只缩小搜索范围而不引入误判。

---

## BUG-20260812-001：LLM 输出截断导致 JSON 解析失败

### 状态

fixed

### 发现日期

2026-08-12

### 问题现象

1. Multi-Judge 阶段偶发 `JSON parse error after retries: Expecting value: line 1 column 1 (char 0)`
2. DeepSeek 输出 `finish_reason=length, completion_tokens=1024` WARNING
3. HLR Labeler 阶段出现截断 WARNING，但无重试机制，直接进入 fallback 空标签

### 影响范围

- `semantic_judge.py`：`_call_judge_api` / `_call_reverse_judge_api`
- `review_agent.py`：`_call_review_api`
- `hlr_labeler.py`：`_call_label_api`（最严重，无任何重试兜底）

### 原因分析

1. **开启思考模式后 think 与 output 共享 `max_tokens`**：DeepSeek/ MiniMax / Qwen 默认开启思考模式，think block 消耗 1500-3000 tokens，留给 JSON 输出的空间不足，触发 `finish_reason=length`。
2. **初始方案只在业务层点状修补**：`_chat_with_truncation_retry` 仅覆盖 `semantic_judge.py` 和 `review_agent.py` 的 3 个调用点，`hlr_labeler.py`（`max_tokens=1024`）被遗漏。
3. **client 层未暴露截断状态**：最初尝试通过 `ChatResponse.truncated` 字段透传截断标记，但调用方需显式检查，容易遗漏。

### 修复方案

将截断自适应重试**下沉到三个 LLM client 的 `chat()` 方法内部**：

1. API 返回后检测 `finish_reason == "length"`
2. 截断时自动翻倍 `max_tokens` 重新 POST（4096→8192→16384，上限 16384）
3. 此重试独立于网络层 `max_retries`，不计入外层 retry 次数
4. 截断已在 client 内部消化，删除 `ChatResponse.truncated` 字段和 `_chat_with_truncation_retry` helper

### 修改文件

1. `backend/app/v4/llm/deepseek_client.py`
2. `backend/app/v4/llm/minimax_client.py`
3. `backend/app/v4/llm/qwen_client.py`
4. `backend/app/v4/llm/factory.py`
5. `backend/app/v4/llm/mock_llm.py`
6. `backend/app/v4/comparison/semantic_judge.py`
7. `backend/app/v4/comparison/review_agent.py`

### 验证方式

1. `python -c` import 全链路验证通过
2. 截断自适应重试效果待真实 LLM 端到端测试确认

### 验证结果

代码结构验证通过。真实 LLM 场景待后续端到端测试。

### 经验总结

1. **通用能力应放在最底层**：截断重试本质是 API 调用保障，与网络超时重试同级，应放在 client 层而非业务层。
2. **点状修补会制造盲区**：`_chat_with_truncation_retry` 覆盖了 judge/review 但漏了 labeler，导致 labeler 成为唯一无截断保护的调用方。
3. **开启思考模式后 `max_tokens` 预算需要更宽裕**：think block 消耗不可预测，初始 `max_tokens` 建议 ≥ 4096。

---

## BUG-20260828-001：minimax re-review 返回 markdown 分析 + ```json fence 时 JSON 解析失败

### 状态

verified

### 发现日期

2026-08-28

### 关联 Issue / PR

- 无（用户口头反馈）

### 问题现象

跑 `故障注入-test-minimax_api_error.docx` 时，Step 5.5 re-review 阶段 minimax 的 judgment 在 `re_review_results.json` 中始终为 `coverage_status="error"`、`analysis="API error after retries: Expecting value: line 1 column 1 (char 0)"`。deepseek / qwen 在同 case 上正常返回有效 JSON，只有 minimax 报错。导致最终 consensus 的 minimax 维度缺失，少数意见复核的可靠性下降。

### 复现方式

1. `docker compose up backend`
2. `curl -X POST /api/v4/coverage-analysis` 上传 `故障注入-test-minimax_api_error.docx` + EoICD Pub/Sub Excel，`judge_providers=minimax/deepseek/qwen`
3. 等 Step 5 完成 → Step 5.5 re-review 触发
4. 查看 `backend/output/v4/{job_id}/output/re_review_results.json`，minimax 的 re_review_judgments 为 error

### 影响范围

- `backend/app/v4/comparison/semantic_judge.py::_extract_json`：仅 re-review 路径（`_call_re_review_api` 调用）触发
- 不影响 multi-judge（`_call_judge_api`）和 review agent（`_call_review_api`），因为这两种调用 minimax 的 content 始终以 ```json fence 开头

### 原因分析

定位经过多轮：

1. **第一轮假设（错误）**：minimax 返回 HTTP 200 + empty body。验证后排除——通过 `minimax_client.py` 临时 debug print 抓到 raw response 是有 content 的（`[minimax raw] content='<think>...'`，10KB+）。
2. **第二轮定位**：raw content 形如 `<long <think> block>...</think>\n\n<markdown 分析段>\n\n```json\n{...JSON...}\n````。`_extract_json` 的 fence 检查逻辑只处理 `text.startswith("```")` 的情况；当 text 以 `<think>` 或 markdown 段落开头时直接跳到「找首个 `{`」，由于分析段中常出现零散花括号（中文括号、表格分隔），截取的不是 JSON 起点，导致 `json.loads` 失败。
3. **真实根因**：minimax re-review 调用 system prompt 较短 + 用户 prompt 中带反思规则，minimax 倾向于先输出大段 markdown 分析再附加 JSON，与 multi-judge（system prompt 强制 JSON 输出）行为不同。`_extract_json` 没有处理「先分析后 fence」这种 markdown 排版。

### 修复方案

按最小修改原则，**仅**给 `_extract_json` 增加 else 分支——text 不以 ``` 开头时，先在 text 内部用非贪婪正则搜索 ```json fence 并提取其中的 `{...}`：

```python
else:
    # text 不以 ``` 开头（minimax re-review 场景）：```json fence 前可能有
    # 大段 markdown 分析。先在 text 内部搜索 ```json fence，提取其中的 {...}；
    # 若没有 fence，再退到找首个 { 的位置。
    fence_match = re.search(
        r'```(?:json)?\s*\n?(\{.*?\})\s*\n?```',
        text, flags=re.DOTALL,
    )
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        brace_idx = text.find("{")
        if brace_idx > 0:
            text = text[brace_idx:]
```

think 块剥离、markdown fence 移除（以 ``` 开头场景）、JSON 截断修复均保留不动。

### 修改文件

1. `backend/app/v4/comparison/semantic_judge.py`

### 验证方式

1. `docker compose build backend` 重新构建
2. 跑两次 `故障注入-test-minimax_api_error.docx`（job `a57a5e68` 和 `0416ddf6`），均应正常完成 Step 5.5/5.6/6
3. 检查两次的 `re_review_results.json` 中 minimax 不再为 `error`，而是返回完整 judgment（`coverage_status` / `difference_type` / `missing_points` / `inconsistent_points` / `analysis` / `confidence` / `suggested_action` 全字段非空）

### 验证结果

已验证通过。job `a57a5e68` 和 `0416ddf6` 均正常完成，minimax re-review 返回 `coverage_status="inconsistent"` / `difference_type="不一致"` / `confidence=0.85`，与 qwen / deepseek 的判断进入共识计算。

修复完成后清理：
- `backend/app/v4/llm/minimax_client.py` 临时 debug print（成功路径 + 异常路径）全部移除
- `backend/debug_minimax_rereview.py`（独立调试脚本，201 行）删除

### 经验总结

1. **不同 prompt 模板下同一 provider 行为可能差异显著**：minimax 在 multi-judge（system prompt 强制 JSON）下返回纯 fence JSON，在 re-review（system prompt 短、prompt 鼓励反思）下返回「先 markdown 分析 + 后 fence JSON」。任何 JSON 解析逻辑都应假设 provider 不按预期排版。
2. **LLM 临时 debug print 必须覆盖 try/except 两路径**：本次修复前最初只成功路径 print，异常路径无 raw body，导致 `requests.RequestException` 抛出时无法定位是 empty body 还是其他问题。修复后两个路径都 print，才确认是 HTTP 200 + 有 content + JSON 解析失败。
3. **非贪婪正则 + `re.DOTALL` 是 fence 提取的最低成本方案**：re-review 的 markdown 分析段可能含有零散 `{`（表格、数学公式），`re.findall` 非贪婪 + DOTALL 即可正确锚定 ```json fence 内 JSON 起点。

---

### BUG-20260903-001：RPDU refine 整合后 FastAPI 入口未透传 `refine` 形参导致真实 E2E 走原 pipeline

#### 状态

verified

#### 发现日期

2026-09-03

#### 关联 Issue / PR

- Issue RPDU 适配续
- job `10c3d635`

#### 问题现象

整合同事 RPDU 优化代码到 V4 主线、`pipeline.run_reverse_pipeline` 已正确支持 `refine=True` 精化分支后，跑真实 E2E（job `10c3d635`，上传 RPDU HLR + EoICD Pub/Sub Excel）：

- `output/reverse_matches.json` 中每条 HLR 反向匹配数仍为 top_k=50 全量候选（未做无关 block 过滤、未做精确/同义词补采）；
- 与同事代码 reference case04 对照，11 条 HLR 匹配数差距大（应为 `8/11/1/5/7/9/4/4/4/6/7`，实测仍是全量 50/50/50/...）；
- `output/consensus_results.json` 5 星分布与参考结果差距大（参考 9×5★ + 1×3★ + 1×1★，实测分布偏移）。

但跑 CLI `python -m app.v4.cli reverse-analyze ...`（CLI 子命令路径）时，`pipeline.run_reverse_pipeline(refine=True)` 正确触发，与 case04 一致。证明问题出在 HTTP API 入口链路，而非 `refine` 子包或 pipeline 本身。

#### 复现方式

1. 后端启动（`uvicorn app.main:app --reload --port 8000` 或 `docker compose up`）
2. 通过 `POST /api/v4/coverage-analysis` 上传 RPDU HLR + EoICD Pub/Sub Excel，`controller_profile=rpdu`，不传 `no_refine`
3. 任务完成后检查 `backend/output/v4/{job_id}/output/reverse_matches.json`：matched_blocks 应已被 refine 过滤 + 补采（与 case04 对齐），但实测未被处理
4. 同时跑 CLI `python -m app.v4.cli reverse-analyze --controller-profile rpdu ...` 对照，CLI 输出与 case04 一致

#### 影响范围

仅影响通过 HTTP API 入口创建的 RPDU 任务；CLI 入口不受影响。所有其他 profile（AMS / FGMC / HSCU / FSECU）不受影响（`refine=False` 路径不被触发）。

#### 原因分析

Pipeline CLI 入口路径：`cli._cmd_reverse_analyze` → `profile.profile_id == "rpdu" and not args.no_refine` 判定 → `run_reverse_pipeline(refine=refine)`：CLI 链路完整传 `refine`。

Pipeline FastAPI 入口路径：`api/v4/coverage.py::coverage_analysis` → `launch_v4_pipeline(...)` → `api/v4/runner.py::run_v4_pipeline_thread(...)` → `run_reverse_pipeline(...)`：调用点漏补 `refine=...` 形参。

具体定位：`backend/app/api/v4/runner.py:241` 调用 `run_reverse_pipeline(...)` 时未传 `refine`，导致 pipeline 默认走 `refine=False` 分支，与同事代码 reference 行为差异。

代码追溯：`pipeline.run_reverse_pipeline(refine: bool = False)` 形参定义在 `backend/app/v4/pipeline.py:738`（新增），调用形参链路为：

```text
cli._cmd_reverse_analyze      → run_reverse_pipeline(refine=refine)    [CLI ✅]
api/v4/coverage.coverage_analysis → launch_v4_pipeline                [HTTP ❌ 缺 no_refine 形参]
launch_v4_pipeline           → run_v4_pipeline_thread(args=...)        [HTTP ❌ args 元组缺 no_refine]
run_v4_pipeline_thread       → run_reverse_pipeline(...)                [HTTP ❌ refine=refine 缺]
```

整条 HTTP 入口链路上 `no_refine` 形参缺失，导致 `refine` 判定逻辑无法运行。

#### 修复方案

按 debug-rules §5 最小修改原则，仅补透传链路，不顺手重构：

1. `backend/app/api/v4/coverage.py::coverage_analysis` 形参新增 `no_refine: bool = Form(False)`；
2. `launch_v4_pipeline(...)` 调用点追加 `no_refine=no_refine`；
3. `launch_v4_pipeline(...)` 函数签名新增 `no_refine: bool = False`；
4. `launch_v4_pipeline(...)` 内 `args=(job, ..., controller_profile, no_refine)` 元组追加 `no_refine`；
5. `run_v4_pipeline_thread(...)` 函数签名新增 `no_refine: bool = False`；
6. `run_v4_pipeline_thread(...)` 内计算 `refine = (profile.profile_id == "rpdu") and (not no_refine)`；
7. `run_v4_pipeline_thread(...)` 调用 `run_reverse_pipeline(...)` 时追加 `refine=refine`。

修改后 HTTP 路径与 CLI 路径行为对齐：

- `cli._cmd_reverse_analyze`：`refine = (profile.profile_id == "rpdu") and (not getattr(args, "no_refine", False))`
- `api/v4/runner.run_v4_pipeline_thread`：`refine = (profile.profile_id == "rpdu") and (not no_refine)`

两处判定表达式结构一致。

#### 修改文件

1. `backend/app/api/v4/coverage.py`（新增 `no_refine` form 字段 + 透传）
2. `backend/app/api/v4/runner.py`（`launch_v4_pipeline` 与 `run_v4_pipeline_thread` 双函数补 `no_refine` 形参与透传 + `refine` 判定）

#### 验证方式

1. `docker compose build backend` 重新构建
2. 真实 E2E：`POST /api/v4/coverage-analysis` 上传 RPDU HLR + EoICD Pub/Sub Excel（job `8e6498ab`）
3. 检查 `output/reverse_matches.json`：11 条 HLR 反向匹配数与 case04 完全一致（8/11/1/5/7/9/4/4/4/6/7）
4. 检查 `output/consensus_results.json`：5 星分布平均 4.45（9×5★ + 1×3★ + 1×1★）
5. 检查 `output/re_review_results.json`：REV-0008 触发 split → 待确认
6. AMS / FGMC / HSCU 回归：HTTP API 上传不传 `no_refine`（默认 false），行为与 RPDU 整合前字节一致

#### 验证结果

已验证通过。job `8e6498ab` 全部数据与同事代码 reference case04 完全对齐；AMS / FGMC / HSCU 回归测试不变。

#### 经验总结

1. **新增 pipeline 形参必须穿透整条调用链**：本次 `refine: bool` 形参从 `pipeline.run_reverse_pipeline` 入口补到 CLI 入口，但 HTTP API 入口的 4 层调用（`coverage_analysis` → `launch_v4_pipeline` → `run_v4_pipeline_thread` → `run_reverse_pipeline`）漏补；正确做法是改造 `pipeline.run_reverse_pipeline` 形参时同步审计所有调用点（CLI + API + 测试）。
2. **多入口架构的形参审计清单**：本期 V4 后端有 3 个 pipeline 入口（CLI `cli.py` / HTTP API `api/v4/runner.py` / 单元测试 `tests/`）。新增/修改 pipeline 形参时必须同步审计这 3 个入口，否则会出现「CLI 行为正确、HTTP 行为错」的隐蔽问题。
3. **真实 E2E + reference 对照是发现此类问题的最低成本手段**：单元测试覆盖率未覆盖 HTTP API → CLI 入口一致性，本次问题只在「同事代码 reference 对照」时才暴露。下次类似集成建议加 E2E 用例做入口一致性 diff。

---

### BUG-20260911-001：HTTP 入口 Form 默认值覆盖 .env，导致 USE_MOCK_LLM=1 时反向/正向分析不走 Mock

#### 状态

fixed（exe 端到端验证待用户提供样例文件后进行）

#### 发现日期

2026-09-11

#### 问题现象

exe（及一切走 HTTP API 的场景）中，`.env` 设置 `USE_MOCK_LLM=1` 不生效：反向分析任务实际走真实 LLM——无 API Key 时任务直接 failed（`DEEPSEEK_API_KEY not set...`），有 Key 时真实调用 API。正向完整性分析同款问题。

#### 复现方式

1. exe 同级 `.env` 设置 `USE_MOCK_LLM=1`
2. 前端上传文件发起反向分析（前端不发送 `use_mock_llm` 字段）
3. 任务不走 Mock，报缺 API Key 或真实调用 API

#### 影响范围

- `backend/app/api/v4/coverage.py`（反向入口）
- `backend/app/api/v4/completeness.py`（正向入口）
- `backend/app/api/v4/runner.py`（env 写入链路）
- CLI / MockLLMClient / factory 均不受影响

#### 原因分析

Mock 的设计意图是**只由 `.env` 的 `USE_MOCK_LLM` 控制**（前端无 mock 开关）。但 HTTP 入口的 `use_mock_llm` Form 字段定义为 `bool = Form(False)` 且前端从不发送该字段 → 恒为 `False`（永不为 `None`）→ `run_v4_pipeline_thread` 中 `if use_mock_llm is not None:` 判断恒真 → 线程启动时把 `.env` 加载好的 `USE_MOCK_LLM=1` 强制覆盖为 `"0"`。

runner 里 `is not None` 判断原本就是为「未显式提供则不动 env」设计的，但 `bool = Form(False)` 的默认值使其形同虚设。`run_forward_pipeline_thread` 同款问题。

#### 修复方案

按最小修改原则，仅把两个端点的 Form 字段改为 `Optional[bool] = Form(None)`，runner 四处形参类型注解同步改为 `Optional[bool]`。`runner.py` 的 `is not None` 判断逻辑无需改动：

- 未显式传 → 不动 env（`.env` 权威，Mock 生效）；
- 显式传 true/false（curl 调试）→ 仍按显式值覆盖 env。

#### 修改文件

1. `backend/app/api/v4/coverage.py`（Form 字段类型/默认值）
2. `backend/app/api/v4/completeness.py`（Form 字段类型/默认值）
3. `backend/app/api/v4/runner.py`（4 处形参类型注解）
4. `backend/tests/test_api_mock_env_default.py`（新增回归测试）
5. `docs/architecture/api.md`（字段契约说明）

#### 验证方式

1. `cd backend && python -m pytest tests/test_api_mock_env_default.py -v`
2. 修复前该测试 2 个用例 RED（端点默认捕获到 `False`），修复后 5/5 GREEN
3. `USE_MOCK_LLM=1` 下 `get_llm('deepseek')` 返回 `MockLLMClient`（工厂链路 sanity）

#### 验证结果

已验证通过。回归测试 5/5 通过；工厂链路 sanity 通过。exe 端到端（上传样例文件跑完整反向任务）待用户用真实样例验证。

#### 遗留问题

1. `backend/tests/` 中 10 个测试文件收集失败（2026-09-24 复核；本条原记为 9 个，且未写明缺失模块）：它们导入的是 `app.v4.reverse.*`（`base` / `ctx` / `pipeline` / `judging.multi_judge` / `controllers.*`）与 `app.v4.shared.parsing.hlr_parser_config`，而这些模块在当前工作区已不存在——`app/v4/reverse/` 下 0 个 `.py`，目录里只剩 `__pycache__`（`controller.cpython-310.pyc` 的时间戳为 2026-09-16）；`git log --all -- app/v4/reverse` 与 `app/v4/shared` 均为 0 条，即从未进入版本库；`backend/tests/` 自身也在 `.gitignore:50`，24 个测试文件同样未纳管。为既有状态，与本次修复无关。
2. `config.JUDGE_PROVIDERS` 为 import-time 常量，runner 线程内 `os.environ["JUDGE_PROVIDERS"]` 覆盖对 `pipeline.py` 引用的模块级常量不生效（provider 白名单实际由 `.env` 决定）；与 Mock 无关，本次不动。

---

### BUG-20260922-001：长时运行后任务失败但界面无法判断根因（失败原因取值链路缺失）

#### 状态

fixed（前端运行时行为尚未验证：无浏览器环境，仅经代码审查 + `tsc` / `build` 通过）

#### 发现日期

2026-09-22

#### 问题现象

服务器部署形态下（不能 SSH 看容器日志、也不能在前端看日志），任务跑久后进入错误页，但页面只有一个笼统的「处理失败」，看不出根因：分不清是输入文件缺失、模型 Key 失效、模型返回格式异常，还是**前端自己**等待超时；同时没有任何后端日志可看。

#### 复现方式

1. 在服务器形态下提交一次必然失败的任务（把一个纯文本文件改名为 `publisher.xlsx`，与一个正常的 HLR 文件一起提交）；
2. 任务失败后观察错误页：只有兜底文案「请检查文件格式是否正确，或稍后重试」，无分类、无建议；
3. 另可断开网络让前端持续取不到状态（或让任务长时间不返回）：进入的是**同一个**错误页、同样没有有效文案。

#### 影响范围

- `backend/app/api/v4/jobs.py`（`/result` 非 `completed` 即 409，失败任务的 `errors` 前端拿不到）
- `backend/app/job_manager.py`（失败原因此前只写入一句 `message`，前端无从消费）
- `frontend/src/hooks/useAnalysisJob.ts`（`failed` 分支不写 `errorMessage`；轮询超时与后端失败同形）
- `frontend/src/pages/CorrectnessPage.tsx` / `frontend/src/pages/CompletenessPage.tsx`（错误页永远渲染兜底文案）

#### 原因分析

1. **失败原因没有可读通道**：后端**有**失败信息，但 `GET /jobs/{id}/result` 仅在 `status == completed` 时返回 200、其余一律 409，失败任务的 `result["errors"]` 前端根本读不到；`job.message` 只有一句 `V4 pipeline failed: <类型>: <信息>`，不稳定也没有面向用户的建议。
2. **前端没有消费失败原因**：`useAnalysisJob` 的 `status === 'failed'` 分支只 `setPageState('error')`，**不写 `errorMessage`**，错误页因此永远渲染兜底文案。
3. **两条完全不同的路径在 UI 上同形**：前端轮询原实现为 `MAX_RETRIES=120 × 10s = 20 分钟`，超时后同样进错误页且 `errorMessage` 为空 ——「后端真的失败」与「前端放弃轮询」在界面上完全一样。
4. **关联（不是本次新增的缺陷）**：MOCK 开关此前无法从界面双向切换，即「前端**要能**发送 `use_mock_llm` 字段」这一环缺失。这是 `BUG-20260911-001` 的**下游**：09-11 修的是「前端不发送该字段时 `.env` 被 Form 默认值（`bool = Form(False)`）覆盖为 `"0"`」，本次修的是「前端**显式**发送该字段（`Optional[bool] = Form(None)` 的契约因而真正生效），从而能在容器 `.env` 已配 MOCK 的环境下双向切换」。两者是同一条链路的上下游，不是两个独立缺陷。

#### 修复方案

后端新增结构化失败信息并下发给前端，前端把两类原因分开呈现：

1. 新增 `backend/app/v4/errors.py`：把管线异常映射为 12 类 category + title + 可执行 hint；LLM 层细分复用 `degradation.fallback.classify_exception`，并按异常类型把关，避免与模型无关的失败（网络盘写盘 `OSError`、文档解析 `KeyError`）被贴成模型故障。
2. `Job` 新增 `error` 字段（连同 `mock`、`cancel_requested`），`GET /api/v4/jobs/{job_id}` 新增 `error: {category, title, stage, stage_index, error_type, message, detail, traceback_tail, hint, at} | null`；`/result` 的 409 契约**不变**，失败原因改从状态接口读取。
3. `useAnalysisJob` 的 `failed` / `canceled` 分支写入结构化错误；前端等待超时改按**时间上限**（6 小时）并在文案里明确「任务可能仍在服务器上运行」，与后端失败彻底分开。
4. 前端错误页展示分类 + 建议，并提供「一键复制诊断信息」（含任务 ID、失败分类、堆栈尾部与日志尾部）。

#### 修改文件

1. `backend/app/v4/errors.py`（新增）
2. `backend/app/job_manager.py`（`Job.error` / `mock` / `cancel_requested` 与取消检查点）
3. `backend/app/api/v4/schemas.py`（`V4JobError` + 状态响应新字段）
4. `backend/app/api/v4/jobs.py`（状态接口回填新字段）
5. `backend/app/api/v4/runner.py`（失败 / 取消时写入分类结果）
6. `frontend/src/hooks/useAnalysisJob.ts`、`frontend/src/components/ErrorDiagnostics.tsx`（新增）、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/pages/CompletenessPage.tsx`、`frontend/src/types.ts`
7. `docs/architecture/api.md`（字段契约同步）

#### 验证方式

1. `cd backend && python -m pytest tests/ -q --continue-on-collection-errors`
2. `cd frontend && npx tsc --noEmit && npm run build`
3. 浏览器端人工核对：失败任务显示分类与建议、「复制诊断信息」粘贴出的文本完整（本条**未执行**）

#### 验证结果

1. 后端回归 **80 passed, 10 errors**（10 个 collection error 为既有、与本次无关，同 BUG-20260911-001 遗留问题第 1 条）—— **已验证**。
2. 前端类型检查与构建通过 —— **已验证**（仅静态层面）。
3. 浏览器端行为（错误页分类渲染、明文 HTTP 下复制走 `execCommand` 兜底）**尚未验证**：无浏览器环境、未新增前端测试运行器；需按 `docs/testing/服务器部署验收清单.md` 第 6 / 7 行手工验收。

#### 遗留问题

1. 取消后错误页标题为「任务已终止」（前端按 `jobStatus === 'canceled'` 判定），而结构化错误的 `error.title` 为「任务已取消」（后端 `CATEGORY_TITLES['CANCELLED']`）。两者用词不同但语义各自正确（前者说这次运行终止了，后者说这次失败的性质是取消），**不是不一致**，无需统一、也不要为此改代码。
2. 错误页与「一键复制诊断信息」的运行时行为未在浏览器中实测（见验证结果 3）。
3. 本条目涉及的服务端到端验收未执行，清单见 `docs/testing/服务器部署验收清单.md`。

#### 经验总结

1. **「有数据」不等于「可诊断」**：后端一直持有失败信息，但取值通道（`/result` 409 + 前端不写 `errorMessage`）断在两端，UI 上就等价于「没有」。定位时应顺着「这条信息从产生到渲染，中间有哪几跳」逐跳核对，而不是只看末端页面的表现。
2. **不同原因必须有不同的呈现**：「后端失败」与「前端等待超时」是两类事件，混用同一个兜底文案会把用户的判断引向错误方向（本轮实测中曾因此误判为模型故障）。
3. **跨会话缺陷要写清上下游**：本次的开关能力是 09-11 修复的下游，若把它写成两个独立缺陷，后续会话会重复排查同一条链路。

### BUG-20260922-002：错误页「失败步骤」在反向 Step 1–3 失败时为空，Step 4 之后显示未翻译 token

#### 状态

fixed

#### 发现日期

2026-09-22

#### 关联 Issue / PR

本次「服务器可观测与任务控制」Issue（5 个问题合并；纪要见 development-log 同名条目）

#### 问题现象

正确性分析在反向 Step 1–3（解析 / HLR 标注 / 反向匹配）失败时，错误页**不显示**「失败步骤」行，「复制诊断信息」的文本里写成 `失败步骤: (未知)`；Step 4 之后失败时该行虽有值，显示的却是 `multi_judge` 这类未翻译 token（同屏处理页显示的是中文标签）。失败分类本身是正确的。

#### 复现方式

把 `.txt` 改名成 `publisher.xlsx` 与正常 HLR 一起提交一次正确性分析（失败发生在 Step 1 解析）：错误页有「失败分类：文件无法解析」，但不显示「失败步骤」行，复制出的诊断文本里是 `失败步骤: (未知)`。

#### 影响范围

错误页与「一键复制诊断信息」的文本（`frontend/src/components/ErrorDiagnostics.tsx`）；`GET /api/v4/jobs/{job_id}` 的 `error.stage` / `error.stage_index` 取值。

#### 原因分析

同一个逻辑字段（失败发生在第几步）有**两个不同来源**：状态查询（`backend/app/api/v4/jobs.py`）先取结构化 `job.progress`、再回落到 `_parse_progress(job.message)` 的正则解析；而 `_fail_job`（`backend/app/api/v4/runner.py`）**只**取结构化进度。结构化 `stage` 只在反向 Step 4 与正向 Step 7 才被写入，因此反向 Step 1–3 失败时 `error.stage` 为空 —— 不是「没有数据」，而是「两个来源不一致」。

#### 修复方案

抽出 `_merged_progress(job)`（`runner.py`）作为 stage 的唯一推导入口，`_fail_job` 与 `jobs.get_v4_job_status` 共用；前端 `ErrorDiagnostics` 改用 `ProcessingView` 导出的 `STAGE_LABELS` 翻译 token（未知值保留原文），复制文本写成「中文（token）」两种形式都给。

#### 修改文件

`backend/app/api/v4/runner.py`、`backend/app/api/v4/jobs.py`、`frontend/src/components/ProcessingView.tsx`、`frontend/src/components/ErrorDiagnostics.tsx`、`backend/tests/test_job_api_ext.py`

#### 验证方式

`cd backend && python -m pytest tests/test_job_api_ext.py -v` —— 新增用例 `test_fail_job_stage_shared_with_status_response`（修复前 `error.stage` 为空，必红；修复后为 `multi_judge`）。

#### 验证结果

**已验证（单元层面）**：该文件 11 passed；本计划 8 个测试文件 76 passed（`test_job_log` / `test_pipeline_errors` / `test_job_cancel` / `test_job_api_ext` / `test_job_log_pool` / `test_runner_cancel` / `test_pipeline_checkpoints` / `test_hlr_labeler_throttle`）；全量套件 81 passed / 10 errors（修复轮前为 80 passed，+1 为本轮新增用例；10 个 error 与本轮无关）；`npx tsc --noEmit` exit=0。**尚未验证**：错误页在浏览器中的实际渲染（本仓库无浏览器环境，未新增前端测试运行器）。

#### 遗留问题

1. `_fail_job` 先算 stage、再用失败文案覆盖 `job.message`，故失败后状态查询的顶层 `stage` 为空、而同响应 `error.stage` 有值 —— 这是本次修复**引入**的、方向相反的不一致；前端两个状态互斥渲染，用户不可见。列为跟进项（修法：改 message 写法，或让查询侧读 `progress['message']`）。
2. 同轮最终审查另发现 `I-2`（MOCK 开关是进程级环境变量、无单飞保护）与 `M-1` / `M-3` / `M-4` / `M-5(c)` / `M-6` 代码半，均为跟进 Issue 候选，详见 development-log 同名条目的「最终定审与修复轮」。

### BUG-20260922-003：续跑已终止的任务时 Step 1 文件解析整段重跑（约 38s）

#### 状态

fixed（2026-09-22 用户改判「现在做」，按下方方案 1+2 实施）

#### 发现日期

2026-09-22

#### 关联 Issue / PR

本次「服务器可观测与任务控制」Issue 的后续（终止任务可续跑能力上线后的用户反馈）

#### 问题现象

正确性分析任务在反向 Step 1（`Parsing input files`）跑完后被终止，点「继续执行」续跑时，Step 1 整段重跑：两次日志给出完全相同的 `Generated (before any dedup): 634794` → `After global dedup: 122674`，`[timing] Step 1/6: Parsing input files` 两次都是 38.2s / 35s 量级。从用户视角就是「终止之后还是从第一步重新执行」。

#### 复现方式

提交一次正确性分析 → 等日志出现 `[timing] Step 1/6: Parsing input files: 38.2s` → 终止 → 点「继续执行」→ 日志再次出现完整 Step 1 解析。

#### 影响范围

仅影响**续跑的耗时**（每条续跑多花 Step 1 的时间，本次实测约 38s：EoICD 解析约 26s + HLR 解析与《EoICD条目化清单.xlsx》生成合计约 12s）。不影响结果正确性：解析产物与首跑逐字节一致。

#### 原因分析

1. 「继续执行」的语义是**重跑整条管线 + 复用 LLM 结果**，不是「从第 N 步接着跑」。管线内具备复用能力的只有 LLM 调用层：`output_dir/llm_cache.jsonl`（内容寻址）与 `output_dir/hlr_labels.json`。
2. Step 1 的文件解析**本来也有复用路径**，但 API 侧从不使用它：`run_reverse_pipeline` 支持 `eoicd_json`（命中则打印 `[skip] Using cached EoICD JSON`）与 `hlr.suffix == ".json"`（命中则 `[skip] Using cached HLR JSON`）（`backend/app/v4/pipeline.py:923-942`），而 `backend/app/api/v4/runner.py:381-391` 硬传 `eoicd_json=None`（注释：缓存路径不在 API 暴露）并把原始 `.docx` / `.xlsx` 传给 `hlr` / `publisher` / `subscriber`，因此每次都落到重解析分支；正向管线 `runner.py:647-651` 同理。
3. 本次案例中「没有任何东西可复用」被放大成「看起来从零开始」：取消是在 Step 1 的计时标记之后、Step 2 的第一个检查点（`pipeline.py:959` 的 `raise_if_cancelled()`）抛出的，此时一条 LLM 调用都还没发生 —— 日志里 `[cache] llm_cache.jsonl not found, starting empty` 与「Step 2/6 横幅已打印、stage 仍显示 `parse`」的组合（`job.update` 在检查点之后，故 stage 未推进）都是这个落点的证据。

#### 修复方案（已实施）

1. `runner.py` 反向与正向两处：新增 `_reuse_parse_inputs(job, output_dir, hlr_path)` —— 只有 `job.resumed` 为真**且** `output/` 下 `eoicd_requirements.json` 与 `hlr_requirements.json` 同时存在时，才改传这两份 JSON（走管线**已有的** `[skip]` 分支）；其余情况一律 `(hlr_path, None)`，与改动前逐字一致。两份 JSON 就是 `EoICDOutput` / `HLROutput` 的 `model_dump_json(indent=2)` 原样回读，判定逻辑不变；`hlr` 路径在 Step 1 之后无任何下游使用（已核对 `pipeline.py:880-1250`），输入文件名不会流进输出文档。首跑不复用是刻意的：首跑时同名文件可能是上一轮残留，当成解析结果用会让新上传的输入文件完全不生效。
2. 前置安全项：`pipeline.py` 新增 `_write_text_atomic(path, text)`（写 `<name>.tmp` + `Path.replace` 原子改名），`_parse_eoicd` / `_parse_hlr` 的落盘改走它。复用之后，「JSON 半截（容器在写盘窗口内被重启）」的后果会从「白跑 38s」升级为「该任务永远续跑失败、只能放弃重传」，故先堵住。
3. 预期效果（**推算，非本轮实测**）：Step 1 从约 38s 降到约 11s 量级 —— 剩下的只有 `EoICD条目化清单.xlsx` 的生成（交付物，仍须重新生成，原「影响范围」段测得约 11s）。两次解析（EoICD 约 26s、HLR 若干秒）都被跳过，其中 26s 可明确归因；HLR 解析与 xlsx 生成在原记录里合并计为 12s，未单独拆分，故只报「下降量级」不报精确秒数。

#### 修改文件

- `backend/app/v4/pipeline.py`（新增 `_write_text_atomic`；`_parse_eoicd`、`_parse_hlr` 落盘改原子写）
- `backend/app/api/v4/runner.py`（新增 `_reuse_parse_inputs`；`run_v4_pipeline_thread`、`run_forward_pipeline_thread` 两处调用点接线）
- `backend/tests/test_parse_artifact_reuse.py`（新增 6 个测试）
- `backend/tests/test_api_mock_env_default.py`（`_StubJob` 补 `resumed = False`，见下方验证结果）

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/ --continue-on-collection-errors -q
```

端到端（未执行，需服务器环境）：提交正确性分析 → Step 1 跑完后终止 → 「继续执行」→ 日志应打印 `[skip] Using cached EoICD JSON` / `[skip] Using cached HLR JSON`，`[timing] Step 1/6` 应降到约 11s。

#### 验证结果

单元测试通过：`94 passed, 10 errors`（10 项为既有的 `app.v4.reverse.*` / `app.v4.shared.parsing.*` collection error，数量与本次修改前一致；新增 6 个测试，全量通过数 88 → 94）。红/绿证据：

- `test_reverse_launcher_reuses_parsed_json_on_resume`：把 `git show HEAD:backend/app/api/v4/runner.py` 载入为独立模块、只替换 profile 注册表（临时路径下旧模块以自身 `__file__` 定位 profiles 目录）后跑同一入参，记录到 `hlr = <原始 hlr.docx>`、`eoicd_json = None` —— 断言在旧代码上不成立；当前代码为 `hlr = output/hlr_requirements.json`、`eoicd_json = output/eoicd_requirements.json`。
- `test_pipeline_skips_parsing_when_given_json`：钉住管线侧契约（`eoicd_json` 存在 + `hlr` 为 `.json` ⇒ 必须走 `[skip]`，`_parse_eoicd`/`_parse_hlr` 被替换为「一调用就 AssertionError」的桩）。选择这条契约是因为复用若静默失效只会「变慢、不报错」，没有任何其它测试能发现。
- `_write_text_atomic` 两条：写盘中途抛错时旧文件逐字节不变；成功路径不留 `.tmp`。

回归发现与处理：`test_api_mock_env_default.py::test_runner_thread_env_authoritative_when_none` 因新增的 `job.resumed` 读取而失败（`_StubJob` 只实现了 `result` / `update`，缺该属性时 `_fail_job` 又因缺 `progress` 二次抛错，报错点落在 `runner.py:238`）。`Job.__init__` 必设 `resumed = False`（`job_manager.py:87`），故真实 Job 不受影响，判定为测试替身与真实接口不同构，仅补 `_StubJob.resumed = False`；未在生产代码加 `getattr` 兜底（那会把「Job 接口残缺」静默当成「非续跑」，正是本 Bug 的失效模式）。

端到端 `[skip]` 实跑尚未验证，原因是：需在服务器/Docker 环境提交真实输入并触发一次「终止 → 继续执行」。

#### 遗留问题

「从第 N 步断点续跑」是另一件事：即便按上述方案复用解析产物，Step 2 之后仍会在每个 `raise_if_cancelled()` 处重跑非 LLM 的确定性计算（匹配、构例、聚合），只是 LLM 判定不会重复调用。

### BUG-20260922-004：HLR 标注的取消检查点按「每 20 条」落位，十几条的批次内没有检查点

#### 状态

fixed

#### 发现日期

2026-09-22

#### 关联 Issue / PR

本次「服务器可观测与任务控制」Issue 的后续（用户提问：「只打了 10/14 个标签，不能立刻终止吗？」）

#### 问题现象

Step 2（HLR AI 标注）点「终止」后不立刻生效：HLR 只有十几条时，界面会一直停在「正在终止…」，直到整批标注跑完、走到 Step 2 之后的检查点才转「已终止」。

#### 复现方式

`backend/tests/test_pipeline_checkpoints.py::test_label_hlrs_stops_on_cancel_between_items`（修复前必红）：第 1 条标完后 `request_cancel()`，观察是否还会继续标第 2、3 条 —— 修复前仍会标注完（用例捕获的 stdout 为 `1/3 H1` / `2/3 H2` / `3/3 H3`）。

#### 影响范围

终止任务的响应粒度（反向 Step 2 / 正向 Step 4 共用 `label_hrls`）。只影响「多久停下」，不影响结果与已标注条目的复用（每条标完即追加进 `llm_cache.jsonl`，续跑逐条命中）。

#### 原因分析

检查点写成步长式：`if idx % 20 == 0: raise_if_cancelled()`。索引 0 已含在批次内，因此**少于 20 条的批次在整个批次内只有这一次检查**，之后要等 Step 2 结束（`pipeline.py` 中 Step 2 之后的检查点）才消费取消事件。逐条标注本身是秒级调用，用步长省下的检查成本（一次 Event 读取）远小于「终止不生效」的代价。

#### 修复方案

改为**每条**一个检查点（`hlr_labeler.py` 循环内无条件 `raise_if_cancelled()`）。语义：终止在下一条开始前生效，正在跑的那一条跑完并把结果写入缓存（不浪费）。不做「掐断正在飞的那次模型调用」—— 需要 LLM 客户端支持中止，是另一件事。

#### 修改文件

`backend/app/v4/matching/hlr_labeler.py`、`backend/tests/test_pipeline_checkpoints.py`

#### 验证方式

`cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/test_pipeline_checkpoints.py tests/test_hlr_labeler_throttle.py -v`

#### 验证结果

**已通过（单元层面）**：新增用例修复前 `Failed: DID NOT RAISE JobCancelled`（且 stdout 显示 3 条全被标注），修复后 7 passed；本计划 8 个测试文件 83 passed（修复前 82，+1 为本轮新增用例）；全量套件 88 passed / 10 errors（10 个 error 为 `app.v4.reverse.*` 采集错误，与本轮无关）。**尚未验证**：容器内在真实模型调用下点终止的实际观感。

#### 遗留问题

同类「步长式检查点」若在别处出现，需一并核对：`coverage_reviewer`（每个 block 边界）与 `pipeline.py` 各步边界已是较细粒度。**2026-09-24 复核：本条原写「HLR 标注是唯一一处按索引取模的」，现已不成立**——此后按同一手法在多处补了点：EoICD Excel 解析器（`eoicd_excel_parser.py` 的物料化循环与解析循环，`_CANCEL_CHECK_ROWS = 5000`）与四个报告生成器（`word_generator.py:229`、`consensus_word_generator.py:457`、`forward_word_generator.py:145`、`excel_generator.py:67`）。

### BUG-20260923-001：WPS 重存的 Word/Excel 在 Linux 上必然解析失败（zip 条目名用反斜杠）

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈问题的第 1 项：Word 无法解析。

#### 问题现象

同一份 .docx 在不同机器上表现不同：用户本机、本机 Docker、云服务器都能解析；另一台云服务器上**所有** Word 都报「文件无法解析」；内网服务器上只有 AMSC 那一份失败。失败机器上传回来的那份问题件（`空气管理系统控制器控制通道控制软件高层需求规范_故障注入.docx`，23,858 字节）在用户本机上同样解析失败。

#### 复现方式

```python
import os
os.sep = "/"                       # 模拟 Linux（容器/服务器）
from app.v4.parsers.hlr_parser_factory import create_hlr_parser
create_hlr_parser(path, profile=ams).parse()   # KeyError → 任务报「文件无法解析」
```

同一份文件保持 `os.sep = "\\"`（Windows 默认）则解析出 16 条需求。回归用例见 `backend/tests/test_zip_entry_normalize.py`。

#### 影响范围

所有走 OOXML 包（.docx / .xlsx）的解析入口：HLR Word 解析、EoICD Excel 解析。表现为任务在 Step 1 直接失败。**与服务器配置、镜像构建路径、机器资源均无关** —— 同一份文件在任何 Linux 环境（含用户自己的容器）都会失败。

#### 原因分析

.docx / .xlsx 本身就是 zip 包，内部部件名按 OOXML 规范必须用正斜杠（`word/document.xml`）。WPS 等第三方 Office 存盘时会把条目名写成反斜杠（`word\document.xml`），实测该问题件 15 个条目中 14 个是反斜杠。

CPython 的 `zipfile` 对这类包有一个 Windows 专属兼容：`ZipInfo.__init__` 与 `_RealGetContents` 中都有 `if os.sep != "/" and os.sep in filename: filename = filename.replace(os.sep, "/")`。**只有 Windows 会替换**，Linux 原样保留 —— python-docx 按 `word/document.xml` 查关系部件时抛 `KeyError: no relationship of type '.../officeDocument'`，上层归类为「文件无法解析」。

由此：同一份文件 Windows 上解析正常、任何 Linux 上必挂。三台机器的差异因此不在系统、不在镜像，而在**文件是否经 WPS 这类工具重存过**：说「所有 Word 都失败」的那台，文件都过了一遍 WPS；「只有 AMSC 失败」的那台，只有那一份过过。

佐证：该问题件与用户原始的 Word 版本（27,235 字节）`word/document.xml` **逐字节相同**（解压后 166,329 字节、压缩后 9,275 字节），需求数同为 16、术语表同为 2 条；3,377 字节的体积差全部来自 zip 头与额外字段（WPS 不写 Word 的那些 extra field）。

#### 修复方案

新增 `backend/app/v4/parsers/zip_entry_normalize.py`：解析前按**中央目录的原始字节**检查条目名是否含反斜杠（不依赖 `os.sep` —— 依赖它会使检测本身随平台漂移，正是本 bug 的成因）；不规范就用标准库重写成一份规范包，落在 `<原目录>/_normalized/` 下并**保持同名**（解析结果里 `source_file` 用的是文件名，改名会让报告中的「来源文件」跟着变）。规范包原路径直通、零额外行为；读不出中央目录的（空文件、非 zip、截断）一律直通，把报错留给原本的解析路径。

`pipeline._parse_hlr` 与 `_parse_eoicd` 在调用解析器前接入该归一化。`_parse_hlr` 中同一路径也交给 profile hook（HSCU 的 hook 会重开源 Word），两者用的是同一份文件。发生归一化时日志打一行 `[fix] Non-standard package entry names normalized: <路径>`，前端日志面板可见。

未做：不把 `KeyError` 加入 `errors.py` 的格式异常集合（否则任意位置抛出的 `KeyError` 都会被误报成「文件无法解析」）；不改 `.doc`；不加依赖；不动判定逻辑。

#### 修改文件

`backend/app/v4/parsers/zip_entry_normalize.py`（新增）、`backend/app/v4/pipeline.py`、`backend/tests/test_zip_entry_normalize.py`（新增）

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/test_zip_entry_normalize.py -v
```

另有真实问题件回归：把它复制到临时目录，在 `os.sep="/"` 下走真实 `_parse_hlr` 入口解析，并与 Word 原件的结果对比需求数。

#### 验证结果

**已通过（本机）**：新增用例 10 passed，其中核心契约用例在 `os.sep="/"` 下断言「原件读 `word/document.xml` 抛 `KeyError`、归一化副本读得出且内容逐字节相同」；检测用例在 `os.sep` 取 `"/"` 与 `"\\"` 两种值时结论一致。真实问题件走 `_parse_hlr` 在 `os.sep="/"` 下解析出 **16 条需求 / 2 条术语**（与 Word 原件一致）、耗时 0.21s、`source_file` 仍为原始文件名；Word 原件走同一入口不生成 `_normalized/` 目录（直通路径，耗时 0.13s）。**尚未验证**：容器内实际解析（本机未执行 Docker 构建/运行）；`.xlsx` 侧只有单元层面覆盖，没有真实的第三方重存 Excel 样例。

#### 遗留问题

1. 本模块只处理条目名分隔符；若将来出现其他形态的非规范包（绝对路径、`..` 等）需另行处理；
2. `.doc`（OLE 复合文档，不是 zip）仍不支持；按用户 2026-09-23 指示，`.doc` 适配不再做，本条不再是待办；
3. MOCK 中途报错尚未定位；正向 Step 8 卡死已定位并修复（见 BUG-20260923-009），与本问题无关。

### BUG-20260923-002：上传页「文件预览」对同一类包显示「无法解析 Word 文件」（浏览器端，与系统无关）

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈问题的第 1 项。与 BUG-20260923-001 **同根因、不同组件**：001 是后端管线在 Linux 上的失败，本条是纯浏览器端预览的失败。

#### 问题现象

上传 `空气管理系统控制器控制通道控制软件高层需求规范_故障注入.docx` 后，右侧「文件预览」面板显示「无法解析 Word 文件」。用户据此认为「重新构建镜像后这份文件还是无法解析」。

#### 复现方式

用前端预览所用的同一套库（mammoth 的 browser 构建 + JSZip）直接解析该文件：

```js
mammoth.convertToHtml({ arrayBuffer })   // FAIL: Could not find main document part. Are you sure this is a valid .docx file?
```

同一入口下 Word 原件正常（10034 字符 HTML）。

#### 影响范围

仅前端上传页的文件预览面板（Word 分支）。**不影响任务执行**，也不影响生成的需求文档。与 BUG-20260923-001 不同，本条**在任何平台的任何浏览器上都会复现**（包括 Windows）—— 浏览器的 zip 实现（JSZip）不做反斜杠归一化。

#### 原因分析

预览是纯浏览器端解析：`FilePreview.tsx` 用 `FileReader` 读本地 `File` 对象，交给 mammoth（内部用 JSZip）转 HTML，**全程不经过后端**。因此：

1. 重建后端镜像对这条报错零影响；
2. 后端也没有预览接口（`backend/app/api/` 下无 `preview`）。

报错本身的原因与 BUG-20260923-001 相同：该文件 15 个 zip 条目名中 14 个用反斜杠（JSZip 原样看到、不做归一化），mammoth 按 `word/document.xml` 查不到主文档部件。

补充一个容易误判的点：前端源码是**打进 frontend 镜像**的（`frontend/Dockerfile` 为 `COPY . .` + `npm run dev`，`docker-compose.yml` 的 frontend 服务没有源码卷），所以这条改动要生效必须**重建前端镜像**，与后端镜像无关。

#### 修复方案

新增 `frontend/src/utils/zipEntryNames.ts`，把后端那个做法搬到浏览器：只扫中央目录与局部头，把条目名里的反斜杠就地换成正斜杠。反斜杠与正斜杠都是单字节，等长替换后偏移、CRC、压缩数据全部原样保持 —— 不需要重新压缩，也不需要引入任何依赖。规范包返回同一个缓冲区（零开销直通）；读不出结构时原样返回，把报错留给原本的解析路径。

`FilePreview.tsx` 的 Word 与 Excel 两个分支在交给 `mammoth` / `XLSX.read` 之前各调用一次。

#### 修改文件

`frontend/src/utils/zipEntryNames.ts`（新增）、`frontend/src/components/FilePreview.tsx`

#### 验证方式

```bash
cd frontend && npx tsc --noEmit
```

外加临时 node 探针：以 `{ arrayBuffer }` 调用 mammoth 的 browser 构建（与 Vite 打包时的解析一致），对比归一化前后。

#### 验证结果

**已通过（本机）**：`tsc --noEmit` 退出码 0。探针结果 —— 问题件未归一化：FAIL `Could not find main document part...`；经 `normalizeZipEntryNames` 后：**OK，10034 字符**，与 Word 原件的预览内容**逐字符相同**；规范文件返回同一个缓冲区（`result === input`，确认零开销）；非 zip 缓冲区不抛异常。**尚未验证**：浏览器/容器内实际上传预览（需重建前端镜像后人工复测）。

#### 遗留问题

1. Excel 分支的归一化是**预防性**的：实测 SheetJS 对条目名反斜杠的包照读（人为造的 WPS 风格 xlsx，20/21 个条目名带反斜杠，`XLSX.read` 仍出 5 个 sheet），目前没有已知的 Excel 预览失败样例；
2. 探针是临时文件，验证后已删除，未留在仓库。

### BUG-20260923-003：提交后立即报 Internal Server Error，任务未创建（接口层自动识别）

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈问题第 1 项的**第三个表现**。与 BUG-20260923-001 同根因，是该问题的第三个调用点：001 修的是管线入口，002 修的是浏览器预览，本条在接口的处理请求阶段。

#### 问题现象

前端预览恢复正常后重新提交同一份文件，点提交立即得到「处理失败 / Internal Server Error / 任务未创建：提交失败，后端没有开始执行。」，且「执行日志」为空。

#### 复现方式

模拟容器（`os.sep="/"`）直接调用接口层的识别函数：

```python
from app.api.v4.coverage import _detect_system_type, _load_hlr_tables
_load_hlr_tables(BAD_DOCX)      # Linux 下 KeyError
_detect_system_type(BAD_DOCX)   # 同上；Windows 下返回 'ams'
```

#### 影响范围

系统类型选择「自动识别」时**无法创建任务**——不是任务失败，而是任务从未创建，所以没有任务日志可看，前端只能显示一条「任务未创建」。手动指定系统类型可绕过（该分支不读文件）。

#### 原因分析

`POST /api/v4/coverage-analysis` 在 `controller_profile is None` 时**在请求内同步**调用 `_detect_system_type` → `_load_hlr_tables` → `python-docx` 打开上传文件，用来比对各 profile 的 `auto_detect` 规则。这条路径：

1. 没有 `try/except` 兜底 —— `KeyError: no relationship of type '.../officeDocument...'`（反斜杠条目名的直接后果，同 001）冒泡成裸 HTTP 500；
2. 也不在后台线程里 —— 因而没有任务日志，用户看到的只有一句「任务未创建」。

BUG-20260923-001 的修复只包住了**管线解析入口**（`_parse_hlr` / `_parse_eoicd`），接口这条「为了自动识别而提前开一次文件」的路径当时没覆盖到。同类「直接开上传文件、读失败就是硬错误」的调用点还有追溯表侧：`traceability/trace_parser.py` 的 5 处 `openpyxl.load_workbook`、`traceability/forward_scope.py` 的表校验。

#### 修复方案

在 `zip_entry_normalize` 增加轻量包装 `ensure_standard_path(path) -> Path`（只要路径、不打 `[fix]` 日志；管线入口继续用 `ensure_standard_zip` 以保留日志），并在上述调用点各加一次归一化。接口侧 1 行、追溯表侧 6 处各 1 行，判定逻辑与解析结果格式均不变。

#### 修改文件

`backend/app/v4/parsers/zip_entry_normalize.py`（新增 `ensure_standard_path`）、`backend/app/api/v4/coverage.py`、`backend/app/v4/traceability/trace_parser.py`（5 处）、`backend/app/v4/traceability/forward_scope.py`

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/test_zip_entry_normalize.py -v
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/ -q --continue-on-collection-errors
```

外加识别探针（模拟 Linux 直接调用 `_detect_system_type`）。

#### 验证结果

**已通过（本机）**：识别探针在 `os.sep="/"` 下对问题件的 `_load_hlr_tables` 返回 17 张表、`_detect_system_type` 返回 `'ams'`（修复前同一调用抛 `KeyError`），与 Windows 行为一致；归一化副本识别结果同样为 `'ams'`。新增 3 个用例（`_load_hlr_tables` 读 .docx、`trace_parser._read_table2_erd_to_hlr` 读 .xlsx、`forward_scope._validate_trace_table` 读 .xlsx），xlsx 夹具是真的 openpyxl 工作簿再改条目名，其中校验用例含反证：把归一化换成直通后同一份文件只能落进 `trace_open_error` 分支。测试文件 13 passed；全量 107 passed / 10 errors（10 errors 与本问题无关，见遗留问题）。**尚未验证**：容器内用「自动识别」实际提交该文件（需重建**后端**镜像，本机未执行 Docker 构建/运行）。

#### 遗留问题

1. 全量测试的 10 个 collection error 是历史问题（`tests/test_*_controller.py` 等仍 import 已不存在的 `app.v4.shared.parsing.hlr_parser_config`），不是本次改动引入，也不受本次影响；
2. 追溯表侧 6 处同样只做了本机单元验证，没有真实的第三方重存追溯表样例；
3. MOCK 中途报错尚未定位；正向 Step 8 卡死已定位并修复（见 BUG-20260923-009），与本问题无关。

---

### BUG-20260923-004：上传失败留下永远停在「等待开始」的幽灵任务，且无法丢弃

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈：任务列表里有两条「等待开始」的记录，没有任何办法去掉。用户要求「这个等待开始的任务也需要可以丢弃」。本条与 BUG-20260923-003 是同一批反馈的两面：003 修的是「点提交就 500」，本条修的是「那两次 500 留下的残骸」。

#### 问题现象

工具入口页「未完成的任务」列表里躺着两条「等待开始」：点进去没有进度、没有日志，也没有「继续」和「放弃」——**没有任何前端操作能把它从列表里去掉**。

#### 复现方式

两条记录的时间戳与 BUG-20260923-003 的两次 500 提交完全吻合，即它们正是那两次失败请求留下的。也可直接构造：调用上传接口时让「自动识别」抛错（或让 `_save_upload` 抛 413、追溯表校验抛 422），随后 `GET /api/v4/jobs` 就能看到多出来的这条记录。

#### 影响范围

一切「任务已创建、线程还没启动」的失败请求：文件过大 413、追溯表格式错 422、识别不出系统类型 500、保存上传失败。每失败一次就在列表里多一条无人认领、也无法处理的记录。

#### 原因分析

1. 上传接口先 `create_job` 把任务登记进任务表，**再**保存上传文件、自动识别系统类型；后两步任一抛错，请求就结束了，管线线程从未启动。
2. 这条记录同时不满足两个出口：`cancel` 只置一个标志，需要有线程在检查点读取它——没有线程，终止无效；`abandon` 的门槛是 `interrupted` / `canceled`，`pending` 不在其中。
3. 它也等不到重启清理：内存任务表随进程消失，而它没有 `job_dir`、没写过 `job.json`，启动扫描（只扫已落盘的 manifest）找不到它。于是用户看到的是一份「重启才会消失、重启前一直挂着」的记录。

#### 修复方案

把「登记」与「承诺运行」绑定：

1. `JobManager.new_job()` 只构造、**不登记**；`launch_v4_pipeline` / `launch_forward_pipeline` 在 `set_dir()` 之后、`t.start()` 之前调用 `job_manager.register(job)`——登记点即「已承诺运行」点。
2. `abandon` 的门槛从「状态是 interrupted/canceled」改为「**没有任何线程在跑**」：放行 `pending` 且 `job_dir is None`（从未启动）的记录；`job_dir` 非空的 `pending` 落在启动窗口内，仍属运行中的任务，只能先终止。
3. 前端「未完成的任务」列表对 `pending` 也给出「放弃」按钮（`ABANDONABLE` 集合）；「继续」仍只对 `interrupted` / `canceled` 显示——`pending` 没有参数快照，也没有进度可续。

#### 修改文件

`backend/app/job_manager.py`（新增 `new_job` / `register`）、`backend/app/api/v4/runner.py`（两个 launch 函数各 1 行登记）、`backend/app/api/v4/coverage.py` 与 `backend/app/api/v4/completeness.py`（`create_job` → `new_job`）、`backend/app/api/v4/jobs.py`（abandon 门槛与说明）、`frontend/src/components/InterruptedTasks.tsx`（`ABANDONABLE`）

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/test_job_orphan.py -v
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/ -q --continue-on-collection-errors
cd frontend && npx tsc --noEmit
```

#### 验证结果

**已通过（本机）**：新增 5 个用例全通过——识别失败时任务表前后一致（修复前会多一条 pending）、成功路径照旧登记、`new_job` 构造的任务在 `launch` 之前查不到、未启动的 `pending` 可放弃成 `abandoned`、已 `set_dir` 的 `pending` 仍返回 409（守住「门槛是无线程、不是状态名」这条判据本身）。全量 112 passed / 10 errors（10 个 error 同 BUG-20260923-003 遗留问题第 1 条）。`tsc --noEmit` 退出码 0。**尚未验证**：容器内实际上传一个触发 413/422 的请求、确认列表不再新增记录（需重建镜像，本机未跑 Docker）。

#### 遗留问题

1. 服务器上那两条历史幽灵记录不在任何持久化文件里（无 `job.json`），重启容器即消失，无需手工清理；
2. 顺带核实并**排除**了一个此前怀疑的隐患：`profiles/fsecu/` 存在但不在系统类型白名单内，曾担心「自动识别会选中它」。实测（`init_registry` + `list_ids()`）fsecu 虽在注册表里，但 `auto_detect=False`，而 `_detect_system_type` 对未配置 `auto_detect` 的 profile 直接 `continue`，因此不可能被自动识别选中——白名单只管手动选择，两套口径不冲突，无需改动。
3. MOCK 中途报错尚未定位；正向 Step 8 卡死已定位并修复（见 BUG-20260923-009），与本问题无关。

---

### BUG-20260923-005：交付包部署脚本在部署成功之后仍以退出码 1 结束，且不打印结果汇总

#### 状态

fixed（交付前拦截，未随任何交付包发出）

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「打包交付物」任务的实测环节：把构建出来的交付包整包拷到临时目录、按运维的方式执行 `bash deploy.sh`。

#### 问题现象

日志停在「前端首页：HTTP 200」，**没有打印「部署完成」汇总，脚本退出码 1**。而此前四步（sha256 校验、架构复核、镜像导入、容器启动与健康检查）全部正常——部署其实已经成功，运维看到的却是失败。

#### 复现方式

在 `hostname -I` 不可用的环境执行即可（BusyBox、Alpine 等精简发行版；本机 Git Bash 同样不支持该选项）：

```bash
cd <交付包目录> && bash deploy.sh; echo "exit=$?"
```

#### 影响范围

仅汇总段：容器已正常起来、自检也已通过，但脚本报错退出，运维容易误判为部署失败而重复执行或回滚。`hostname -I` 是 iproute2 的扩展，并非 POSIX 或 BusyBox 的标准选项。

#### 原因分析

脚本开头是 `set -euo pipefail`，而汇总前取本机 IP 的写法是命令替换赋值：

```bash
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
```

`hostname` 报「无效选项」→ 管道退出码经 `pipefail` 变成非 0 → **赋值语句的退出码即命令替换的退出码** → `set -e` 立即终止脚本。注意判据的边界：命令替换失败本身不触发 `set -e`（如 `info "$(false)"` 不会中断），只有「赋值 = 命令替换」这种形状才会。按此判据逐行排查，同类隐患还有两处：openssl 分支的 `GET_SHA`、以及 wget-only 环境下返回 127 的 `CODE`。

#### 修复方案

1. `IP` 改三级回退：`hostname -I` → `hostname -f` → `hostname`，每级都带 `|| true`；全空则汇总里打印占位 `<服务器IP>`；
2. `GET_SHA`（openssl 分支）加 `|| true`，并显式判空后 `die`，避免静默中止；
3. `CODE`（首页状态码）加 `|| true`，改用 `case` 区分 200 / 127（本机无 curl）/ 其他，不再把「没有 curl」误报成「首页异常」；
4. `docker load` 的 `gunzip` 兜底路径补 `die`，让失败有明确结论而不是静默退出。

自此 `deploy.sh` 中每一处命令替换赋值都有兜底或明确判空。

#### 修改文件

`scripts/deploy.sh`

#### 验证方式

```bash
bash -n scripts/deploy.sh
# 再按交付方式整包实测（临时目录内改端口，避免与开发容器抢 8000）：
#   sed -i "s/8000:8000/18000:8000/" docker-compose.server.yml
#   bash deploy.sh; echo "exit=$?"
```

#### 验证结果

**已通过（本机 Git Bash + Docker Desktop）**：`bash -n` 通过；用**重新构建出来的交付包**（`dist/icd-deploy-20260923/`，BUILD_INFO 中 sha256 = `864a6fc9…`）整包实测，退出码 **0**，四步全绿并打印「部署完成」汇总（IP 回退到 `hostname -f` 的结果）；返回的 `index-D3u_PtZc.js` / `index-DlK8Roxx.css` 与交付包内 `frontend/dist/assets/` 完全一致，且线上 JS 内含 27 处 lucide 图标特征，确认新图标已随包交付。测试容器、网络与临时目录均已清理。**尚未验证**：在真实 Linux 服务器上执行（本机只有 Git Bash + Docker Desktop）。

#### 遗留问题

1. 脚本要求 `bash`；纯 `sh`（dash）下 `BASH_SOURCE`、数组等不可用，属既定前提，已在「环境要求」表中说明。
2. MOCK 中途报错尚未定位；正向 Step 8 卡死已定位并修复（见 BUG-20260923-009），与本问题无关。

---

### BUG-20260923-006：点「终止」要等第一步（解析）跑完才生效

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈：「容器中第一步执行也超级慢，但终止只能等第一步执行完」。用户确认修复范围为**只修终止响应**，不动解析性能。

#### 问题现象

容器里跑分析，在 `Step 1/8: Parsing input files`（正向）或 `Step 1/6: Parsing input files`（反向）横幅出现后点「终止」：任务状态不变、日志停住，直到 Step 1 把 `Parsing EoICD…` / `Parsing HLR…` / `Output: …` 全部打印完，才跳到已终止。

#### 复现方式

上传一份十万行级的 EoICD 表，Step 1 期间点终止；或在 `tests/test_pipeline_checkpoints.py` 看新增的两个用例 —— 未修时解析器根本不引用 `raise_if_cancelled`，用例直接失败。

#### 影响范围

两个管线的 Step 1：反向（正确性）Step 1/6、正向（完整性）Step 1/8。第一步是本工具最长的非模型阶段（本机实测 AMSC 14.5MB→21s / 122,674 条，RPDU 24.1MB→36s / 225,825 条；服务器 CPU 更弱则成倍放大），用户在此期间**没有任何办法停下**，只能等。

#### 原因分析

1. 取消是协作式的：`request_cancel()` 只置 `cancel_event`，必须由管线在检查点调用 `raise_if_cancelled()` 才真正抛 `JobCancelled`。
2. 检查点策略（`pipeline.py` 顶部注释）原本只有「每个 Step 开头 + Step 4 / Step 5.5 的每个 case 边界」——**Step 1 内部零检查点**，其后的第一个检查点在 Step 1 结束处（反向约 987 行、正向约 1304 行）。于是 Step 1 期间置位的标志没人读。
3. 同类问题其实已修过一次：Step 2 的 HLR 标注曾按「每 20 条」检查、后改成「每条」（见 2026-09-22 的 Fixed 记录）——「按批量边界埋点」在长批量上必然表现为「终止迟迟不生效」。

#### 修复方案

1. `eoicd_excel_parser` 引入模块级检查点（与 `coverage_reviewer`、`hlr_labeler` 同一套机制，未绑定任务时静默 no-op）：**整表物化**循环与**逐行解析**循环各按 `_CANCEL_CHECK_ROWS = 5000` 行检查一次，另在每张表开头补一次（多张小表的文件里行间隔永远数不到，靠它兜底）。
2. 两个管线的 Step 1 子步骤边界各补检查点：解析发布方 → 解析订阅方 → 解析 HLR →（反向）生成条目化清单。
3. 尾部三处 O(n) 合并 / 去重循环（纯内存、秒级）不加点，避免为可忽略的收益增加噪音。

#### 修改文件

`app/v4/parsers/eoicd_excel_parser.py`（+1 import、+1 常量、+3 处检查点）、`app/v4/pipeline.py`（两个 Step 1 共 +5 处检查点，顶部策略注释同步）、`tests/test_pipeline_checkpoints.py`（+2 用例）

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/test_pipeline_checkpoints.py -v
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests/ -q --continue-on-collection-errors
# 容器内实测：Step 1 横幅出现后点「终止」，期望数秒内变为已终止
```

#### 验证结果

**已通过（本机）**：新增 2 个用例通过——一个证明取消在**整表物化**途中即抛出，一个证明在**逐行解析**循环内即抛出（断言中断落在第几次检查点，不依赖线程时序）。全量 114 passed / 10 errors（10 个 error 同 BUG-20260923-003 遗留问题第 1 条，非本次引入）。**尚未验证**：容器 / 服务器上点终止的实际响应时间，以及「第一步本身仍然慢」的现状（需重建镜像，本机未跑 Docker）。

#### 遗留问题

1. 「第一步慢」未处理（用户明确只修终止响应）：解析已是 `read_only + values_only` 快路径，不引入新依赖则无数量级优化空间；若后续仍要提速，方向是换更快的 xlsx 读取器（新依赖，需单独决策）或把第一步改为可续的分片。**终止响应已解决**（本条检查点 + 未提交的 `/force-cancel`）。
2. **第一步在低内存机器上会「卡死」——实为进程被杀 + 容器自动重启**（2026-09-24 补充）：交付用的 `docker-compose.server.yml` 是 `restart: unless-stopped` 且未设内存限制、无 healthcheck；容器一旦被宿主 OOM 杀掉就会自动起来，启动扫描随即把仍为 `running` 的任务标成 `interrupted`（`job_manager.load_interrupted`），前台表现为「未完成的任务」里一条「已中断」——用户读作「程序被重启过」。任务恰好停在第一步时，观感就是「第一步卡死」。成因与 BUG-20260923-008 同源（第一步峰值 621MB、其中落盘那一步独占 +252MB）：该条目的分块落盘已把第一步峰值降到 391MB、落盘增量降到 0，但**解析期 387MB 对象图是地板**，更大输入（RPDU 22.5 万条）仍可能被杀。
   **现场确认手段（尚未在对方服务器执行）**：`dmesg -T | grep -iE "oom|killed process"`、`docker inspect -f '{{.RestartCount}} {{.State.OOMKilled}}' <容器>`，再比对 manifest 里 `updated_at`（中断前最后进度）与容器启动时刻。
3. HLR（Word）解析内部未埋点，只靠其后的边界检查点兜底：本轮无证据表明 Word 解析是瓶颈；若服务器日志显示 Step 1 停在 `Parsing HLR…`，再按同一手法补点。
4. MOCK 中途报错尚未定位；正向 Step 8 卡死已定位并修复（见 BUG-20260923-009），与本问题无关。若那条报错其实是任务变成了 `interrupted` / 提示「程序被重启过」，则属第 2 条（进程被杀），两者要分开看。

### BUG-20260923-008：大输入序列化与收尾反读把峰值推到服务器可用内存之上（整机假死 / 被 OOM 击杀）

#### 状态

fixed

#### 发现日期

2026-09-23

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈：反向任务跑完后服务器整机无响应，只能重启。与 BUG-20260923-006 同属这一批。代码注释里此前引用的 `BUG-20260923-007`（Excel 生成改为复用已解析对象、省掉一次 410MB 重读）属同一类问题的另一处修复，本文档未单列条目。

#### 问题现象

1. 2026-09-23 17:46 服务器：反向任务（AMSC，122,674 条 EoICD + 16 条 HLR，MOCK）在 `17:46:41.954` 流水线完成、四份报告落盘之后**整机失去响应**。最后一次被服务的请求是 `17:46:40.636`，此后约 7 分钟零请求、零日志、零写盘；用户点的「终止」「强制终止」从未被处理，8082 也访问不了，只能重启服务器。
2. 2026-09-22 同一天：内核 OOM 击杀一次 —— `Out of memory: Killed process … (uvicorn) … anon-rss:732404kB`。
3. 两次是同一根因的两种结局：内存压力先表现为 OOM 击杀，后表现为换页假死（本次无 OOM 记录、容器 `restarts=0`、全程仅两次 uvicorn 启动）。

#### 复现方式

本机 Docker，同镜像 `41d819deacc9`、同输入、同 MOCK 路径（脚本在 `build/measure-scratch/`，未进 git）：

```bash
# Step 1 两法对照（旧：整份序列化；新：分块流式），各跑一次独立进程
docker run --rm --memory 3g --memory-swap 3g \
  -v …/data:/data:ro -v …/measure-step1-both.py:/mnt/m.py:ro \
  icd-tool-backend-v4.0:latest python -u /mnt/m.py old    # 再跑一次 new
# 收尾与全局峰值
docker run --rm --memory 3g --memory-swap 3g -e USE_MOCK_LLM=1 … python -u /mnt/measure-rev-tail-new.py
```

#### 影响范围

反向（正确性）与正向（完整性）两个管线的 Step 1 与收尾阶段。**峰值与 EoICD 条数成正比**：AMSC 122,674 条时 Step 1 峰值 630MB；按 BUG-20260923-006 记录的 RPDU 225,825 条（1.8 倍）推算，同样任务在 896MB 机器上必死。服务器自报可用内存仅 476MB。

#### 原因分析

1. **Step 1 落盘**：`_parse_eoicd` 原走 `model_dump_json(indent=2)` → `Path.write_text`。12 万条时先在堆上造 171MB 的 str（含中文时 CPython 按 UCS-2 存，2 字节/字符），再编出 88MB 的 bytes。实测构成：解析 387MB → 序列化 +170MB → 写盘 +84MB = 621~630MB。
2. **收尾反读**：`runner` 收尾调 `derive_eoicd_hlr_counts(output_dir)`，只为取 `total_after_dedup` 与 HLR 条数两个整数，把同一份 87.9MB JSON 整份 `read_text` + `json.loads`。实测该步 Δ +163/+247/+199MB（三次），峰值落到 421~498MB。这两个数在流水线里本来就在手上（`eoicd_out` / `hlr_out`），只是没往上传。
3. **缺口**：服务器 `available` 476MB，对需求 630MB（Step 1）/ 421~498MB（收尾），缺口约 150MB —— 由慢速云盘 swap 抖动（假死）或全局 OOM（击杀）消化。本机在 646m（≈896MB 宿主减系统与页缓存占用）下跑同样的任务**零 swap 通过**，说明这是**全局宿主内存**现象，不是容器限额本身触发的。

#### 修复方案

1. 新增 `_write_json_streaming(path, model, big_field)`：标量头部照常 `json.dumps`，超大列表按 `_JSON_CHUNK_ROWS = 2000` 分块序列化写入 `TextIOWrapper`（增量编码，不再整份编 bytes），仍走「写 `.tmp` 再 `replace`」保证原子性。**输出与旧写法逐字节一致**，对下游 `json.loads` / `model_validate_json` 完全透明。
2. `PipelineResult` 增 `eoicd_count` / `hlr_count`（均带默认值，向后兼容）；两个管线在 return 处用已在作用域的 `eoicd_out.total_after_dedup` / `len(hlr_out.requirements)` 填值。不复用现成的 `parsed_count`：反向管线里它是 HLR 条数、正向管线里是 `blocks.total_blocks`，含义不同。
3. 两处 runner 收尾改用回传值；`derive_eoicd_hlr_counts` 保留给旧任务兜底，并把正向结果接口里对它的**无条件调用**改成惰性（原写法每打开一次正向结果页就整份读一遍 87.9MB）。
4. `_parse_hlr` 保持原样（HLR JSON 只有 16 条，收益为零）；续跑分支（`pipeline.py` 中 `eoicd_data = json.loads(...)` 那处）的 410MB 峰值与新鲜解析同级，本次不动。

#### 修改文件

`app/v4/models.py`（`PipelineResult` +2 字段）、`app/v4/pipeline.py`（+`textwrap` import、+`_write_json_streaming`、`_parse_eoicd` 改用它、两处 `return PipelineResult(` 填值）、`app/api/v4/runner.py`（两处收尾改用回传值，`getattr` 容忍测试桩返回 `None`）、`app/api/v4/jobs.py`（正向结果接口兜底改惰性）

#### 验证方式

```bash
cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests -q --continue-on-collection-errors
python build/measure-scratch/check-streaming-write.py       # 新旧写法等价（含造的小样本七组用例）
python build/measure-scratch/check-forward-result-lazy.py   # 结果接口兜底是否真的变惰性
# 容器内：measure-step1-both.py（Step 1 两法对照）、verify-step1-bytes.py（87.9MB 全尺寸比对）、
#         measure-rev-tail-new.py（收尾 + 全局峰值）、verify-pipelines-e2e.py（两条管线端到端）
```

#### 验证结果

**已通过（本机，同镜像 `41d819deacc9`、同输入、同 MOCK）**：

| 测点 | 改前 | 改后 |
| --- | --- | --- |
| Step 1 落盘那一步的 Δ | +252MB | **+0MB** |
| Step 1 进程 VmHWM | 621MB | **391MB** |
| 反向全局峰值 RSS | 630MB | **519MB** |
| 收尾 `derive_eoicd_hlr_counts` Δ | +216MB | **+0MB**（runner 已不调用） |
| 落盘 `eoicd_requirements.json` | 87,904,677B | 87,904,677B，**sha256 相同** |
| 与事故现场那份产物比对 | — | 摘掉 `generated_at` 后**完全一致** |
| 端到端（3g，两条管线） | — | 反向 5 类产物 + 正向 2 类产物齐全，`status=completed`，无 `.tmp` 残留 |
| 646m 且**禁用 swap** | 通过 | 通过 |
| 计数两条路径 | — | 回传 `(122674, 16)` == 反读落盘 `(122674, 16)` |
| 全量测试 | 114 passed / 10 errors | 114 passed / 10 errors（10 个 error 同 BUG-20260923-003 遗留，非本次引入） |

代价：Step 1 落盘墙钟 0.8s → 3.6s（+2.8s，约占 Step 1 总时长 6%）。

**尚未验证**：服务器上反向任务完整跑完且全程服务可响应（需部署新包后实测）。

#### 遗留问题

1. **升内存仍是主解**：改后峰值 519MB 仍高于服务器可用 476MB。本机 646m/646m 下新旧代码**都能跑通**，说明本机无法复现服务器那种「宿主级」饥饿（服务器还有宿主系统占用、88MB 写盘的页缓存、慢速云盘 swap）。本改动是必要的风险削减，不替代扩容；且分块后峰值不再随文件大小放大。
   **2026-09-24 补充（他人服务器的「第一步卡死」）**：对方服务器上 AMSC 任务在第一步「卡死」并提示程序被重启过，与本次内存尖峰同源 —— 交付 compose 是 `restart: unless-stopped`，容器被宿主 OOM 杀掉后自动重启，启动扫描把仍为 `running` 的任务标成 `interrupted`（详见 BUG-20260923-006 遗留问题第 2 条）。本条改动把第一步峰值从 621MB 降到 391MB（落盘那一步的增量由 +252MB 降到 0），**直接削弱**这一路径；但解析期 387MB 对象图未动，低内存机器与更大输入（RPDU 22.5 万条）仍可能被杀，仍需现场 `dmesg` / `OOMKilled` 证据与升内存。
2. 结构性成本未动：解析期对象图 387MB、Excel 生成 +131MB。要再降需流式解析 / 流式 Excel，另开 Issue。
3. 续跑分支（`pipeline.py` 中 `eoicd_data = json.loads(...)` 那处）读 87.9MB JSON 的 410MB 峰值与新鲜解析同级，本次未处理。
4. 收尾的 `derive_eoicd_hlr_counts` 对**旧任务**仍会整份反读（结果接口惰性兜底），属可接受的兼容代价。
5. 编号说明：`BUG-20260923-007`（Excel 生成改为复用已解析对象、省掉一次 410MB 重读）在代码里有两处引用（`excel_generator.py`、`pipeline.py`）但本日志**仍无对应条目**；`docx_cells.py` 原先误用 `008` 标注 docx 卡死，2026-09-24 已归位为 `BUG-20260923-009`。
6. **同一批工作区改动尚未提交**：`/force-cancel`（`Job.bind_thread` / `hard_killed` / `_inject_cancel`）、前端「强制终止」按钮、`docx_cells.py` + 四个报告生成器。其中**强制终止那一层目前既无 debug-log 条目、也无 CHANGELOG 行**（本条与 009 的条目描述的只是其中的削峰与 docx 两部分）。

### BUG-20260923-009：正向 Step 8 的 Word 报告生成为 O(行数²)，表现为「卡死」

#### 状态

fixed

#### 发现日期

2026-09-23（定位与修复当日完成）；2026-09-24 补做同 N 对照实测并补齐本条记录

#### 关联 Issue / PR

本次「Docker 服务器部署」反馈：正向（完整性）任务停在 Step 8/8 长时间不出结果。与 BUG-20260923-008 同批。
编号说明：`docx_cells.py` 原先把这个缺陷标为 `BUG-20260923-008`，与内存峰值那条撞号，2026-09-24 归位为 009（代码注释已同步）。

#### 问题现象

1. 正向任务跑到 `Step 8/8: Consolidating coverage + generating reports` 后长时间无产出，CPU 单核跑满（服务器上观测「十余分钟仍在跑」）。
2. 行数越多越慢，呈平方级：2026-09-23 观测到 1618 行的正向报告卡住 5.8 分钟仍不产出文件，遂中止，未跑完。
3. 2026-09-24 在本机用同一份 1618 行数据复测：旧的取单元格方式 800 行 19.57s（按 O(n²) 外推 1618 行约 80s），新的方式 1618 行 2.73s。两者与第 2 条的差异属环境差异（当时在容器 / 服务器路径上，CPU 更慢），本条以 2026-09-24 可复现的数字为准。

#### 复现方式

```bash
cd build/measure-scratch
python -u verify-step8.py equiv        # 等价性：多规模 + 带横向合并的表
python -u verify-step8.py old 800      # 旧路径（把生成器模块里的 row_cells 换回 row.cells）
python -u verify-step8.py subset 800   # 新路径，同 N 对照
python -u verify-step8.py new          # 全量 1618 行
```

**注意 `old` 模式的实现前提**：生成器用的是 `from ... import row_cells`（直接绑定），因此必须替换**生成器模块里**的那个名字 —— 2026-09-24 修正前该脚本只改 `docx_cells.row_cells`，两条分支实际跑的都是新路径，故早先那对 `fwd-old-sub.docx` / `fwd-new-sub.docx` **不构成对照证据**（本轮实测已推翻等价性结论所依赖的这一步，正确对照见下方数字）。

#### 影响范围

Word 报告生成的逐行填表：`word_generator`（反向一致性报告）、`forward_word_generator`（正向完整性报告）、`consensus_word_generator`（共识报告）。行数越多越严重；Excel 生成走 openpyxl，不受影响。反向报告行数少、症状不明显，正向 1618 行是本次暴露点。

#### 原因分析

python-docx 的 `_Row.cells` 并不是「取本行单元格」：它转到 `Table.row_cells(idx)` → `Table._cells`，**每次调用都用 `iter_tcs()` 把整张表的单元格网格重建一遍**（含 vMerge / gridSpan 回溯）。逐行填表时每行取 6 次单元格、共 1618 行 —— 约 9,708 次全表重建，整体退化为 O(行数²)。所以「卡死」的真身是平方级重算，不是死锁：进程一直在算，只是产出时间被平方项支配。

#### 修复方案

1. 新增 `docx_cells.row_cells(row)`：直接读本行 `tr.tc_lst`，逐行开销 O(列数)，整表回到 O(行数·列数)。前提不满足（`tc` 个数 ≠ 网格列数，或任一 `grid_span != 1`，即存在横向合并）就回落 `list(row.cells)`，保证结果不因快路径而不同。
2. 三个 Word 生成器的逐行填表热循环改用它，共 11 处；表头行与小汇总表（状态 / 星级分布、汇总行）保持原样。
3. 顺带：四个生成器（含 Excel）埋协作式取消检查点（Word 200 行、Excel 5000 行）并在开头打印行数 —— Step 8 由此既能秒级响应终止，也能从日志看出停在哪个报告、多少行。

#### 修改文件

`app/v4/doc_generators/docx_cells.py`（新增）、`word_generator.py`、`forward_word_generator.py`、`consensus_word_generator.py`（改用 row_cells + 检查点 + 行数打印）、`excel_generator.py`（检查点 + 行数打印；其对象复用见 BUG-20260923-007）

#### 验证方式

见上方「复现方式」四条命令；另加 `cd backend && PYTHONIOENCODING=utf-8 python -m pytest tests -q --continue-on-collection-errors`。

#### 验证结果

**已通过（本机，2026-09-24）**：

| 测点 | 旧取单元格方式 | 新方式 |
| --- | --- | --- |
| 800 行同 N 对照（同进程、同数据） | 19.57s | **1.13s**（17.3×） |
| 800 行 `word/document.xml` | sha1 `68086896…`，604,172B | **与旧方式逐字节相同**（同 sha1、同字节数） |
| 1618 行全量（正向报告） | 本轮未跑完（见问题现象第 2 条） | **2.73s**，59,965B，sha1 `127ede6a…` |
| 可复现性 | — | 与 4 小时前同脚本产出的 `fwd-new-full.docx` sha1 一致 |
| 等价性 16 组（列 2/3/6/8 × 行 1/2/5/50，各含带横向合并的表） | — | 返回值与 `row.cells` 的 `tc` 身份序列完全一致；有合并时回落原路径且一致 |
| 全量测试 | — | 114 passed / 10 errors（10 个 error 为既有遗留，非本次引入） |

#### 遗留问题

1. 仍有少量 `.cells` 用在小表上（状态 / 星级分布表、汇总行、表头行）——行数是个位数，不构成热点，本次不动。
2. 「MOCK 中途报错」仍未定位（本批其它条目同样记为待定位），与本条无关。若那条报错其实是任务变成 `interrupted` / 提示「程序被重启过」，则属 BUG-20260923-008 的内存被杀路径（见其遗留问题第 1 条），两条要分开查。
3. 本批改动（`docx_cells.py` + 四个生成器）**尚未提交**，与 `/force-cancel`、强制终止前端按钮等同在工作区；后者目前无 debug-log 条目、无 CHANGELOG 行（见 BUG-20260923-008 遗留问题第 6 条）。

### BUG-20261010-001：非规范 OOXML 上传包（zip 条目名含反斜杠）使正向各 judge 全挂，最终报误导性「交付物缺失」

#### 状态

fixed（代码已改、测试与真实文件验证通过；**镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-10（服务器任务 `53f2e670` 反馈报错当日定位与修复）

#### 关联 Issue / PR

正向集成收尾期间用户反馈：正向任务失败，末行报 `ForwardRunError: 正向交付物缺失：['word_report', 'excel_report']`（任务 `53f2e670-da82-424b-9fdc-6620a399fa6f`）。根因与反向 BUG-20260923-001 **同源同文件类**（第三方 Office / 故障注入工具保存的 .docx 条目名用了反斜杠），该问题反向已修、正向链路首次命中；本次修复复用反向现成组件。

#### 问题现象

1. 正向任务失败，任务日志末行为 `ForwardRunError: 正向交付物缺失：['word_report', 'excel_report']`。
2. 往上翻任务日志：三个 judge **全部失败**，报错为 `KeyError: no item named word/document.xml in the archive`（各 judge 读 HLR docx 部件即死）。
3. 聚合行为 `✅ 多 judge 聚合完成：0/3 judge 正常，3 失败`，其后 `[报告] 跳过：无聚合结果（0 个信号）`；runner 此时仍 **exit 0**（Word/Excel 优雅跳过、manifest 只写占位路径），流程继续走到产物收集，才报出与真实原因无关的「交付物缺失」。

#### 复现方式

1. 用任务 `53f2e670` 的输入重跑：HLR `.docx` 为故障注入工具产物，15 个 zip 条目中 14 个条目名是 `word\document.xml` 式反斜杠写法；上传后跑正向完整性分析（真实或 MOCK 模式均可）。
2. 本机直接对输入副本跑 `adapter._normalize_upload_inputs` 验证：修复前 `needs_normalization=True`，修复后 `False`，且 `word/document.xml` 逐字节一致。
3. `cd backend && python -m pytest tests/test_forward_adapter.py tests/test_forward_execution.py tests/test_zip_entry_normalize.py -q`（新增 4 条用例：就地归一化、管线前归一化、judge 全挂清晰失败、0 信号清晰失败）。

#### 原因分析

1. **直接原因**：ZIP/OPC 规范要求条目名用 `/` 分隔，第三方工具产物写成 `\`。CPython `zipfile.ZipInfo.__init__` 只在 `os.sep != "/"` 时把反斜杠归一为斜杠（3.10/3.11 代码相同）——**Windows（os.sep='\'）上被静默归一、一切正常；Linux 容器（os.sep='/'）不归一**，按 `word/document.xml` 查部件直接 KeyError。同一文件（字节完全一致）在 Windows 上「碰巧能读」、进容器必炸；本机已在 `os.sep='/'` 模拟下复现，确认**不是 Python 版本差异**。
2. **误导性报错的成因**：runner 在 judge 全挂 / 0 信号时设计为「优雅跳过」报告并 exit 0；适配层放行后到产物收集阶段才失败，报「交付物缺失」——用户看不到真实原因（输入解析失败）。
3. 反向链路已就同一类文件做过归一化（`app/v4/parsers/zip_entry_normalize.py`，纯 I/O 工具、零业务算法），正向链路此前未接入。

#### 修复方案

分两层，均不触碰 `backend/forward/` 原样代码树：

1. **B｜上传包入口就地归一化**（`app/forward/adapter.py`）：新增 `_normalize_upload_inputs()`，`run_forward_job` 开头对 HLR / Publisher / Subscriber / 追溯表全部输入**复用反向组件** `ensure_standard_zip` 检测并重写非规范包。与反向用法的差异：反向把规范副本留在 `<目录>/_normalized/` 由调用方改指，但正向 runner 按「输入所在目录」扫描追溯表等配套文件（`run_integration.py` 的 src_dirs = pub/sub 父目录），改指子目录会**漏配配套文件**——故这里把规范副本**压回原位**（`os.replace` 同名同目录替换、清空后删 `_normalized/`）。任务输入目录是每题一份的 scratch 副本，就地替换不影响用户本机原件；已规范的包原样直通，重复调用幂等。命中时任务日志打 `[fix]` 行。另：覆盖已存在的原文件在 Windows 上偶发 `WinError 5`（目标刚被读过时，杀软/索引短暂持有句柄；实测「读后立即 replace 必失败、隔 1s 通过」，Linux 为原子 rename 无此问题），已加小步重试覆盖该窗口。
2. **C｜judge 全挂 / 0 信号提前清晰失败**（`app/forward/execution.py`）：解析 runner 的 `✅ 多 judge 聚合完成：n/N` 与 `跳过：无聚合结果（0 个信号）` 两行；退出码检查后、产物收集前，命中 `0/N` 或 0 信号即抛 `ForwardRunError`，消息写明真实原因与常见排查方向（输入文件解析失败 / 模型服务不可用），不再让用户看到「交付物缺失」。

#### 修改文件

- `backend/app/forward/adapter.py`（新增 `_normalize_upload_inputs` / import / 调用点 / 重试）
- `backend/app/forward/execution.py`（新增两行解析 + 清晰失败分支）
- `backend/tests/test_forward_adapter.py`、`backend/tests/test_forward_execution.py`（新增 4 条用例）
- `docs/architecture/current-architecture.md`（适配层 import 约束加唯一例外措辞）

未改：`backend/forward/` 原样代码树；`app/v4/parsers/zip_entry_normalize.py` 原样复用。

#### 验证方式

```bash
cd backend
python -m pytest tests/test_forward_adapter.py tests/test_forward_execution.py \
  tests/test_zip_entry_normalize.py -q
python -m pytest tests/test_forward_adapter.py tests/test_forward_artifacts.py \
  tests/test_forward_config_builder.py tests/test_forward_execution.py \
  tests/test_forward_mock_server.py tests/test_forward_projects.py \
  tests/test_forward_tree.py tests/test_api_forward_trace_params.py \
  tests/test_api_mock_env_default.py tests/test_zip_entry_normalize.py -q
```

真实文件验证（本机，任务 `53f2e670` 输入副本）：修复前 15 条目 / 14 个反斜杠、`needs_normalization=True`；`_normalize_upload_inputs` 后 0 个反斜杠、`False`；位置与文件数不变、`_normalized/` 无残留；`word/document.xml` 修复前后逐字节一致（166329B）；同批 4 个 xlsx 输入均正常直通。

#### 验证结果

**已通过（本机，2026-10-10）**：上述两个测试选择全绿（26 passed；58 passed, 1 skipped——skip 为正向树守卫测试，源目录已移至仓库外自动跳过）；真实文件验证如上全绿；`python -m compileall` 变更模块通过。

全量套件现状（`pytest tests/ -q --continue-on-collection-errors`）：172 passed / 5 failed / 1 skipped / 10 collection errors。**5 failed 与 10 errors 均为工作区既有状态、与本次改动无关**：5 failed 在 job 启动/取消语义与 `job_scheduler.py:155 except BaseException`，10 errors 为反向模块 `app.v4.reverse.*` 在本分支工作区缺失（仅剩 `__pycache__`）；以上失败测试均不 import forward（已逐一核实）。

#### 遗留问题

1. **需重建后端镜像** B/C 才在容器生效；验证时需**新建任务**（重新上传）——建议直接改用已生成的 `空气管理系统控制器控制通道控制软件高层需求规范_故障注入_fixed.docx`（容器内已验：0 个反斜杠条目、`document.xml` 166329B、python-docx 读出 17 表 / 38 段），失败任务 `53f2e670` 不要续跑（其输入目录里的坏文件仍在）。
2. **故障注入工具源头未修**：生成该 docx 的工具用 `os.path.join` 拼 arcname，在 Windows 上产出反斜杠条目名。建议反馈改为显式 `"/".join`（或 `zipfile.write` 的 `arcname` 用正斜杠）。仓库外临时脚本 `V4/_fix_docx_backslash_names.py` 可批量修已有产物（Windows/Linux 检测与修复行为一致）。
3. mock 全流程 E2E（B/C 端到端）本机未跑（用户叫停，脚本 `V4/_e2e_forward_v2.py` 备好），可并入下次 E2E 覆盖。

### BUG-20261014-001：AMS 需求 Word 行标签「需求正文」未命中别名，致正文（含嵌套表）整体静默丢失

#### 状态

fixed（代码已改、隔离回归与 mock E2E 通过；**镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-13（任务 `9153b86b` 产出异常被用户复查发现），2026-10-14 定位与修复

#### 关联 Issue / PR

用户复查任务 `9153b86b-0f32-4625-a10e-c8f87f39eb88`（输入 `环控需求2-含表.docx` + AMS EoICD 两张表，mock 模式）反馈「嵌套表内容未识别」。定位后确认实为**整行正文丢失**，嵌套表拍平逻辑本身无缺陷。

#### 问题现象

1. `hlr_requirements.json` 中 5 条需求 `content` 全为空字符串；其余字段（需求ID / 对象类型 / 是否衍生 / 基本原理 / 安全相关 / 验证方法 / 实现方法）均正确提取。
2. 连带降级：`hlr_labels.json` 5 条标注全空（content 为空、mock 标注无信号可循）、任务日志报 `hlr_无匹配: 5`。
3. 源 docx 中正文单元格的嵌套表**物理存在且完好**（python-docx 读出 `tcPr/p/tbl/p`，如 HLR_4720 嵌套 105 行、HLR_548 双嵌套表）。

#### 复现方式

```bash
cd backend
python -X utf8 tests/verify_ams_content_alias.py   # A 段：旧配置（仅「需求中文」）解析 == job 存储输出，复现缺陷
```

或直接用真实 `HLRWordParser` + AMS profile 解析 `output/v4/9153b86b-.../input/环控需求2-含表.docx`。

#### 原因分析

1. **直接原因**：该文档需求表的正文行标签为「需求正文」（与 HSCU 风格一致），而 AMS profile `field_map.content` 仅配置 `["需求中文"]`；`_build_field_map_index` 为精确匹配（lower + strip），`field_index.get("需求正文") → None` → `_extract_requirement` 命中 `if std_field is None: continue` 跳过整行，`rows_data.get("content", "")` 落空。
2. **嵌套表逻辑无缺陷**（本次误判点）：2026-09-29 修复的 `_cell_text` 对存在嵌套表的单元格按文档序拍平（单元格 `" | "`、行间换行）——用真实函数直接读该内容格即得到 1832 字符完整文本；因行从未命中，拍平从未被调用。
3. 其余 7 个字段标签与配置同名，故症状呈「只缺正文」的定向模式；同族 job `31d52e70`（「需求中文」版文档）解析正常，佐证非代码路径问题。

#### 修复方案

`backend/app/v4/profiles/ams/config.yaml`：`content: ["需求中文"]` → `["需求中文", "需求正文"]`（与 HSCU 双别名对齐）；`profiles/ams/README.md` 行标签说明同步。纯配置、加法式改动，不改任何代码。

#### 修改文件

- `backend/app/v4/profiles/ams/config.yaml`（content 别名）
- `backend/app/v4/profiles/ams/README.md`（行标签说明）
- `CHANGELOG.md`、本文档

#### 验证方式

```bash
cd backend
python -X utf8 tests/verify_ams_content_alias.py                # A 修复验证 + B 隔离回归
USE_MOCK_LLM=1 python -X utf8 tests/verify_terminology_e2e.py   # 全管线 mock 回归（26 项）
```

#### 验证结果

**已通过（本机，2026-10-14）**：

1. `verify_ams_content_alias.py` 8 项全过 VERIFY_OK：修复后 5 条正文非空（1832/258/549/85/281 字符，含嵌套表拍平标记「序号 | LABEL | 周期」与 548 双嵌套表 CRC 内容）；旧配置解析结果与 job `9153b86b` 存储输出逐条一致（**复现原始缺陷**，确认定位准确）。
2. 隔离回归：同一代码上旧/新别名对既有「需求中文」文档（`92ce5d88` 4 条、`31d52e70` 13 条）解析输出逐条一致，零扰动。
3. `verify_terminology_e2e.py` 26 项全过 VERIFY_OK（双跑 18.6s / 18.5s、缓存 21→21），全管线无回归。

#### 遗留问题

1. **需重建后端镜像**该修复才在容器生效；出包时在 `更新说明.md` 注明（无部署层 / 权限变化）。
2. 其他系统可能存在的行标签变体（如「需求内容」等）本次未做泛化容错，出现后再按同一模式补别名。

### BUG-20261014-001：HSCU 别名注入对「裸信号名」漏补——信号名列登记不去通道后缀，与 LBL 名称腿口径不一致

#### 状态

fixed（代码已改；单测 / 金样 / 真实链路三模型复跑验证通过；**镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-14（用户反馈 `FSF29005501_HLR_023882` 类需求"只补充一部分信号别名"当日定位与修复）

#### 关联 Issue / PR

分支 `issue-x-hscu-full-word-fix`（Issue 编号待用户回填）。问题样例 `test-input/HSCU裁剪需求/HSCU裁剪2.docx`：需求 023882 正文 a)~z) 以裸信号名列举 26 个信号。

#### 问题现象

1. 023882 的 `（亦称：…）` 只注入 6 条别名（EMP1B/2B/3A/3B_TEMP_RDCU、L_ENG_N2_EEC1、R_ENG_N2_EEC2），其余 20 个信号无别名。
2. 真实链路（job `ca9383a2-…`，本地 8001 真实三模型）：`A429显式`、已匹配、匹配 24 块——**全部**落在那 6 个别名对应的 5 个 Label（L074/75/76/77/133）；其余 20 个信号在 EoICD 侧均有对应块（L272/273/051/150/126/127/301/302/303），但全部落在未匹配列表。
3. 无别名对照（目录表清空的同文档，job `8fd932fe-…`）：`逻辑/非通信`、0 候选、无匹配，LLM 打标 labels 亦为空——**信号名本身不构成匹配入口，L 号（别名）是唯一路由键**。

#### 复现方式

1. 词典现场对照（只读）：`_extract_label_meta(HSCU裁剪2.docx, hscu.label_catalog)` → `meta.get("EDP1A_SW_ICCP")` 为 `None`、`meta.get("EDP1A_SW_ICCP_R1")` 为 `{"octal": "272", ...}`。
2. 真实链路：本地后端 8001 提交样例，对比 `backend/output/v4/<job_id>/output/reverse_matches.json` 的 `matched_profile_keys` 与 `eoicd_unmatched_profile_keys`。

#### 影响范围

HSCU 反向链路别名注入（`profiles/hscu/hooks.py`，仅 HSCU 配置启用）；影响凡正文以裸信号名引用信号的需求。AMS/FGMC/RPDU 无此代码路径，零影响（金样 diff 实证 0 行）。

#### 原因分析

目录表解析（`_extract_label_meta`）登记两条腿、口径不一致：

1. **LBL 名称腿**：登记「原样 + 去通道后缀（`_R\d+$`）」两个键。当 LBL 名恰为"信号名+后缀"（如 `LBL_EMP1B_TEMP_RDCU_R1`）时，去后缀键恰等于正文裸名 → 命中（那 6 个"幸运儿"即此机制）。
2. **信号名称腿**：只登记原样（`EDP1A_SW_ICCP_R1`），不去后缀。当 LBL 名是**组名**（`LBL_OVHD_5_ICCP_R1`、`LBL_PTU_RPDU_R1`、`LBL_UTC_TIME_OHMS_R1`、`LBL_FLT_LEG_OHMS_R1`、`LBL_AIRCRAFT_REG_OHMS_*_R1`…）时，信号名只从信号列进来、永远带 `_R1/_R2` 后缀，正文裸名查不到 → 漏补。

故 26 个信号中只有"裸名 == 某 LBL 去后缀名"的 6 个命中。

#### 修复方案

信号名称腿与 LBL 名称腿同口径：每个信号名登记「原样 + 去通道后缀」两个键（复用既有 `suffix_re`），继承本行 octal/SDI/SSM；合并口径不变（后登记覆盖，与现状一致）。不新增配置、不写死信号名；不动注入逻辑（`preprocess_hlr_requirements`）、匹配器与 pipeline。

#### 修改文件

- `backend/app/v4/profiles/hscu/hooks.py`（`_extract_label_meta` 信号名登记块 5 行 + docstring 一句；`git diff --stat`：13 insertions / 8 deletions）
- `backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T17，本地文件不入库）
- 金样刷新（gitignored）：`backend/output/plan_goldens/hscu/hlr_requirements.json`

未改：`preprocess_hlr_requirements`、匹配器/分类器/pipeline、其他三个 profile、`extra_mappings` 配置路径。

#### 验证方式

```bash
cd backend
python -m pytest tests/test_hlr_word_parser_adaptivity.py -q          # T1–T17
python -m pytest tests/ -q --ignore=<10 个引用已删 app.v4.reverse 的过时文件>
cd .. && for p in ams fgmc hscu rpdu; do python backend/output/gen_parse_golden.py --profile $p; done   # 金样重生成 + diff
# 真实链路（本地 8001，验证后已停）：python backend/output/userchange_recheck/run_real.py "test-input/HSCU裁剪需求/HSCU裁剪2.docx" A2_fixed
```

#### 验证结果

**已通过（本机，2026-10-14）**：

1. T1–T17 **17 passed**；全量回归 **189 passed / 5 failed / 1 skipped**——5 项失败（test_job_api_ext / test_job_cancel / test_job_orphan ×2 / test_runner_cancel）与 10-13 留档基线同集，非本次引入。
2. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / rpdu **0 行差异**；hscu 恰 3 处——`total_count 10→11`（用户编辑样例新增 022608 的既有漂移，T13 期望条数同步 10→11）、023194 +1 条同 L 号别名（`L051_ABV1_LOAD_VOLT_AVAIL_RPDU`，路由不变）、新增 022608 需求块（首获别名 `L051_ABV2_LOAD_VOLT_AVAIL_RPDU`）。
3. 真实链路复跑（job `2665ca93-…`，真实 DeepSeek/MiniMax/Qwen 判重）：别名 **6→26**；hlr_labels = 14 个 Label；匹配块 **24→104**；**26/26 个信号全部匹配**（各 4 个通道变体块）。
4. 留档：`backend/output/userchange_recheck/`（README、三组 job 结果 JSON、金样 diff、before 金样备份；gitignored）。

#### 遗留问题

1. 需重建后端镜像才在服务器生效。
2. 022608 系同一通用规则的自然覆盖（计划阶段已向用户明示影响，用户确认走 A 路线）——其别名由 0 条变为 1 条。
3. 目录表信号名单元格末尾带句号（`。`）会丢该行最后一个信号名（既有小观察，未在本次范围；见 `_extract_signal_names`，当前样例未受影响）。
4. Issue 编号待用户回填。

### BUG-20261015-001：HSCU 目录表一位数 LABEL号（去前导零写法）在严格列模式下被丢弃，相关需求别名缺失

#### 状态

fixed（代码已改；单测 / 金样离线复跑验证通过；**改动未提交、镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-15（用户反馈样例 `HSCU裁剪2.docx` 新增需求 023588 / 022812「没有别名补充」当日定位与修复）

#### 关联 Issue / PR

HSCU 整篇适配线（PR #138 已合并）后续补丁；改动当前在工作区未提交（分支 `issue-139-history-add-log`）。Issue 编号待用户回填。样例：`test-input/HSCU裁剪需求/HSCU裁剪2.docx` 表 4（38 行 × 4 列，表头 `LABEL名称|LABEL号|SDI号|AB通道发送内容是否一致`），用户新加表内前 3 行为一位数 LABEL号。

#### 问题现象

1. 需求 023588（`控制软件（A通道）应将LBL_PWR_ABV1_HSCU_SSM置为SSM_DIS_NO。`）与 022812（同 LBL 的刷新率构造类需求）**没有任何 `（亦称：…）` 别名**；写法完全一致的 023071 正常带别名 `（亦称：L146_DIS_01_SYS2（SDI=2））`。
2. 离线诊断（`debug_23588.py`，只读）：文档共 8 表，`_identify_label_tables` 判目录表 `[0, 1, 2, 4]`（表 4 角色 3/5，未命中 ssm / signal——该表头本就没有这两列，属预期）；表 4 前 3 行 `LBL_PWR_ABV1_HSCU | 1`、`LBL_PWR_ABV2_HSCU | 2`、`LBL_PWR_ABV3_HSCU | 3` 均未进字典（`bare='PWR_ABV1_HSCU' in_catalog=False`），同表多位行 `DIS_01_SYS2`（octal 146）在字典中——差异即「一位数 octal 行被整行丢弃」。

#### 复现方式

1. 只读诊断脚本（gitignored）：仓库根目录执行 `PYTHONIOENCODING=utf-8 python backend/output/userchange_recheck/debug_23588.py` —— 打印文档表结构、目录表识别结果、生产 `_parse_hlr` 产物中三条目标需求的 content 全文、以及正文 token 在目录字典中的命中情况。
2. 最小重放：对同表一位数行（`LBL_PWR_ABV1_HSCU | 1 | 1`）检查 `_extract_label_meta` 返回的 meta 是否含 `PWR_ABV1_HSCU`（修复前不含）。
3. 单测重放：`tests/test_hlr_word_parser_adaptivity.py` 的 T18（严格列一位数）对本次修复敏感（对照模拟修复前行为 → 失败）。

#### 影响范围

HSCU 反向链路目录表解析（`profiles/hscu/hooks.py`，仅 HSCU 配置启用此路径）。影响凡目录表 `LABEL号` 列为一位数（去前导零）的行：该行 LABEL 名称腿与信号名腿**均**进不了字典，正文引用这些 LBL / 信号的需求拿不到别名（L 号是唯一匹配路由键），匹配阶段落入「逻辑/非通信」0 候选。AMS / FGMC / RPDU 无此代码路径（金样 diff 实证 0 行）。既有 HSCU 全篇样例（`HSCU软件高层需求-裁剪.docx`）目录表无一位数行，解析产物逐字节不变（用户明确约束，已实测）。

#### 原因分析

`_looks_like_octal_cell` 的「≥2 位」地板被严格列模式误用：

1. **地板本意**（行内扫描兜底路径 `_extract_row_mapping`）：在同一行里同时找 LBL 单元格与 octal 单元格，一位数字（`0`~`3`）更可能是 SDI 值列的值，若接受一位数会出现「SDI 列劫持 octal」。故该路径需要 ≥2 位。
2. **误用点**（严格列模式）：10-13 引入的表头关键字语义定位（`name`+`octal` 命中即按列取值，杜绝串列）复用了同一校验函数。此时列角色已由表头语义确定，一位值是合法的去前导零写法（`1` = 八进制 `001`），不应受行内扫描的防混淆地板约束。被弃的整行无任何告警——表 4 前 3 行静默消失。

（旁证：同为一位数写法差异的对照——023071 的 LBL 行 `LBL_DIS_01_SYS2 | 146` 是多位值，正常入典、正常注别名；023588 / 022812 的 LBL 行 `| 1` / `| 2` 一位数，被丢。唯一差异就是 octal 位数。）

#### 修复方案

位数地板参数化，按扫描路径区分：

- `_looks_like_octal_cell(text, min_digits=2)`：默认 2，行内扫描兜底路径行为**逐字不变**；
- 严格列模式调用点传 `min_digits=1`（列按表头定义就是 LABEL号 列，一位合法）。

一位值沿用既有 `_format_alias_octal` 零点填充到 3 位输出（`1` → `L001_…（SDI=1）`），与 EoICD 块键口径一致。**不改**：`_identify_label_tables` 表级判据（保持默认地板）、注入逻辑 `preprocess_hlr_requirements`、匹配器与 pipeline、其他三个 profile。

#### 修改文件

- `backend/app/v4/profiles/hscu/hooks.py`（`_looks_like_octal_cell` 签名 + docstring、位数比较、严格列调用点；`git diff --stat`：19 insertions / 12 deletions）——**当前未提交**
- `backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T18 / T18b；本地文件不入库）
- 金样对照（gitignored）：`backend/output/plan_goldens_after2/`（与 `plan_goldens/` 剔 `generated_at` 后逐条比对）
- 真实文档修复前 / 后输出留档（gitignored）：`backend/output/userchange_recheck/debug_23588_out.txt` / `debug_23588_after.txt`

未改：`_identify_label_tables`、`_extract_row_mapping`、`preprocess_hlr_requirements`、匹配器/分类器/pipeline、其他三个 profile 及其 config.yaml。

#### 验证方式

```bash
cd backend
python -m pytest tests/test_hlr_word_parser_adaptivity.py -q      # T1–T18b
python -m pytest tests/ -q \
  --ignore=tests/test_ams_controller.py --ignore=tests/test_fgmc_controller.py \
  --ignore=tests/test_hscu_controller.py --ignore=tests/test_judge_prompt_dispatch.py \
  --ignore=tests/test_reverse_base_stages.py --ignore=tests/test_reverse_controller_attrs.py \
  --ignore=tests/test_reverse_controllers_registry.py --ignore=tests/test_reverse_ctx.py \
  --ignore=tests/test_reverse_pipeline_entry.py --ignore=tests/test_rpdu_controller.py
cd ..
for p in ams fgmc hscu rpdu; do python backend/output/gen_parse_golden.py --profile $p --out-root plan_goldens_after2; done   # 与 plan_goldens 剔 generated_at 逐条 diff
PYTHONIOENCODING=utf-8 python backend/output/userchange_recheck/debug_23588.py    # 真实文档离线复跑
```

#### 验证结果

**已通过（本机，2026-10-15）**：

1. 适配性单测 T1–T18b **19 passed**；对照模拟修复前行为（monkeypatch 回 ≥2 位地板）：T18 **失败**、T18b 通过——T18 对本次修复敏感、T18b 守护行内扫描路径不被放松。
2. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / hscu / rpdu **全部 0 行差异**——含用户约束的 P0 样例 `HSCU软件高层需求-裁剪.docx` 解析产物逐字节不变。
3. 真实文档离线复跑（`debug_23588.py`，生产路径）：023588 别名 **无 → 有**（`亦称：L001_PWR_ABV1_HSCU（SDI=1）`）、022812 同 L 号别名补齐、023071 不变（`亦称：L146_DIS_01_SYS2（SDI=2）`）。
4. 全量回归 **197 passed / 6 failed / 1 skipped**（20.32s）——6 项失败为留档既有漂移（5 项 job/runner + `test_parse_artifact_reuse` 10-13 术语规范化陈旧断言），与 10-13 / 10-14 基线同集，非本次引入；197 = 195 基线 + 本次新增 T18 / T18b。

#### 遗留问题

1. **改动未提交**（工作区 `hooks.py` 脏；当前分支 `issue-139-history-add-log`），需用户提交；需**重建后端镜像**才在服务器生效。
2. 表级识别判据 `_identify_label_tables` 仍使用默认 ≥2 位地板（本次未放松）：若某文档**全部**目录表所有行都是一位数 LABEL号（无任何多位行做锚点），该表仍不会被识别为目录表。当前样例均有多位锚点行，未触发；后续如出现整表一位数的文档再评估。
3. Issue 编号待用户回填。

### BUG-20261015-002：HSCU 模板式需求（正文 XXX 占位）的「基本原理」栏信号未参与别名注入，匹配 0 路由键

#### 状态

fixed（代码已改；单测 / 金样 / 真实文档离线复跑验证通过；**改动未提交、镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-15（用户新增需求 `FSF29005501_HLR_024046` 并指出「这种 XXX 描述存在于基本原理栏，需要考虑如何处理」当日定位与实施）

#### 关联 Issue / PR

分支 `issue-x-add-fundamental-process`（改动未提交）。前一条 BUG-20261015-001 已于提交 `8b5f5e0` 入库。Issue 编号待用户回填。样例：`test-input/HSCU裁剪需求/HSCU裁剪2.docx` 表 8（新增的 024046 需求表）。

#### 问题现象

1. `024046` 是**模板式需求**：正文 `当 XXX_R1_Valid为TRUE时，控制软件（A通道）应将XXX_R1的值赋给XXX，并将XXX_R1_Status的值赋给XXX_Status，并将XXX_Valid置为TRUE。`（占位符 XXX）；具体信号列在「基本原理」栏：`其中，XXX为以下信号： ABV2_LOAD_VOLT_AVAIL_RPDU ABV3_LOAD_VOLT_AVAIL_RPDU。`——二者均在目录表词典中（`L051`/SDI=2、`L051`/SDI=3）。
2. 修复前解析产物：`024046` 的 `（亦称：…）` 为空（同文档 5 条需求中唯一 0 别名；preprocess 改写计数 4/5）。
3. 匹配影响：Stage1 路由键 `extract_labels(content)` 实测 **`[]`** → 该需求必然落「逻辑/非通信」0 候选（信号名本身不构成匹配入口、L 号是唯一路由键——同 BUG-20261014-001 结论）。

#### 复现方式

1. 只读：对 `HSCU裁剪2.docx` 走生产路径 `_parse_hlr` → `024046.content` 无亦称、`rationale` 完整；`extract_labels(content) == []`（修复前）。
2. 单测重放：`tests/test_hlr_word_parser_adaptivity.py::test_t19_rationale_signals_feed_alias_injection`（原理栏信号入别名——该断言的别名只可能来自 rationale 扫描，专为此修复设卡）。

#### 影响范围

HSCU 反向链路别名注入（`profiles/hscu/hooks.py`，仅 HSCU 配置启用该 hook）。影响凡正文以占位符（XXX 等）书写、具体信号列在「基本原理」栏的需求——修复前这类需求 0 别名、0 路由键、必然 0 候选。对「正文可自足」的需求：扫描源为并集且跨源去重 → 无新增别名（P0 样例 11 条逐字节不变、ams/fgmc/rpdu 金样 0 行）。既有样例中原理栏含词典内名字的共 2 条：024046（本次补 2 条别名，属修复目标）、022996（原理栏与正文重复，去重后零变化）。

#### 原因分析

`preprocess_hlr_requirements` 的 token 扫描写死只扫 `req.content`，而标注环节（`hlr_labeler.py:104`）与匹配器 Stage1（`reverse_matcher.py:210` `extract_labels(hlr.content)`）也都只读 content 取 L 号路由键。模板式需求把具体信号放在 `rationale`（基本原理）——该字段的解析没有问题（`config.yaml` 的 `field_map.rationale` 早已映射「基本原理」，解析产物完整）——问题在**扫描源与信息所在字段错位**：信息在 rationale，扫描（及注入目标）只看 content → 该类需求拿不到别名、无路由键。（裁判/复查环节已带基本原理：`semantic_judge.py:304`、`re_review.py:117`——但它们在路由之后出场，救不了 Stage1。）

#### 修复方案

扫描源扩为 **`content` + `rationale`（基本原理）**：

- `lbl_tokens` 与 `bare_signal_tokens` 各自先 content 后 rationale 拼接（保持出现序稳定、正文优先）；
- `seen` 跨源去重（同一名字在正文与原理栏重复出现时只注一次）；
- **注入目标不变**：仍追加到 `content` 尾部 `（亦称：…）`（匹配器/标注的路由键只从 content 取）；
- 无新配置（hook 为 HSCU 专属，行为变化仅在 HSCU 线内）。

不改：匹配器 / 标注 / 裁判 / 注入格式 / 其他三个 profile。

#### 修改文件

- `backend/app/v4/profiles/hscu/hooks.py`（模块 docstring 1 处、函数 docstring 1 处、扫描块 1 处；本次增量 **+26/-8**）——**当前未提交**
- `backend/app/v4/profiles/hscu/config.yaml`（`hlr_preprocess` 注释块补 4 行扫描源说明）
- `backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T19 / T19b；本地文件不入库）
- 金样对照（gitignored）：`backend/output/plan_goldens_after3/`（与 `plan_goldens/` 剔 `generated_at` 逐条比对）

未改：`_extract_label_meta`、`_identify_label_tables`、注入格式、匹配器/分类器/pipeline、其他三个 profile。

#### 验证方式

```bash
cd backend
python -m pytest tests/test_hlr_word_parser_adaptivity.py -q      # T1–T19b
python -m pytest tests/ -q \
  --ignore=tests/test_ams_controller.py --ignore=tests/test_fgmc_controller.py \
  --ignore=tests/test_hscu_controller.py --ignore=tests/test_judge_prompt_dispatch.py \
  --ignore=tests/test_reverse_base_stages.py --ignore=tests/test_reverse_controller_attrs.py \
  --ignore=tests/test_reverse_controllers_registry.py --ignore=tests/test_reverse_ctx.py \
  --ignore=tests/test_reverse_pipeline_entry.py --ignore=tests/test_rpdu_controller.py
cd ..
for p in ams fgmc hscu rpdu; do python backend/output/gen_parse_golden.py --profile $p --out-root plan_goldens_after3; done   # 与 plan_goldens 剔 generated_at 逐条 diff
# 真实文档离线复跑：_parse_hlr(HSCU裁剪2.docx) 看 024046 尾注 + extract_labels(content)
```

#### 验证结果

**已通过（本机，2026-10-15）**：

1. 适配性单测 T1–T19b **21 passed**（新增 T19：原理栏信号入别名、词典外名字不注入；T19b：正文/原理重复只注一次——对应 022996 零变化约束）。
2. 真实文档离线复跑（`_parse_hlr` 生产路径）：`024046` 得到 `（亦称：L051_ABV2_LOAD_VOLT_AVAIL_RPDU（SDI=2，SSM类型=DIS）、L051_ABV3_LOAD_VOLT_AVAIL_RPDU（SDI=3，SSM类型=DIS））`；路由键 `extract_labels(content)` **`[] → ['L051']`**；preprocess 改写计数 **4/5 → 5/5**。
3. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / hscu / rpdu **全部 0 行差异**——P0 样例（含 022996 原理栏重复名去重）逐字节不变。
4. 全量回归 **199 passed / 6 failed / 1 skipped**——6 项失败与留档基线同集（非本次引入）；199 = 197 基线 + 本次新增 T19 / T19b。

#### 遗留问题

1. **改动未提交**；需**重建后端镜像**才在服务器生效。
2. 观察（既有，未在本范围）：`LBL_X_Status` 形态的引用经 `_LBL_TOKEN` 会截成 `X_S` 而非 `X`（该正则只剥 `_SSM` 后缀）——当前样例中该形态总与普通形态（`LBL_X`）同现故无影响；若出现「只引用 `LBL_X_Status`」的正文，别名仍会缺失，后续按需评估。
3. 原理栏扫描是「宁多勿漏」方向：若真实文档的原理栏在解释性文字中提及无关的词典内信号名，会为该需求多注入别名（扩大候选，由后续裁判环节收敛）。当前两个样例均无此形态。
4. Issue 编号待用户回填。

### BUG-20261016-001：反向追溯表按文件名写死定位，改名（含落盘清洗 / 编码降级）后任务直接失败

#### 状态

fixed（代码已改；零回归 + 12 个真实降级目录恢复 + 单测 / 全量回归验证通过；**改动未提交、镜像未重建**，服务器上尚未生效）

#### 发现日期

2026-10-16（用户提出「反向中各控制器追溯表输入现在是否按名称写死？追溯表名称有区别时无法正常使用，需更智能适配」当日完成定位与实施）

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向。Issue 编号待用户回填。

#### 问题现象

与 profile 预期不符的追溯表文件名（版本后缀、落盘清洗把全角括号/空格变 `_`、编码降级成下划线残骸）会导致反向任务直接 FAILED（「输入文件缺失」）。`backend/output/v4/` 中现存 12 个此类降级命名目录，例如 FGMC `37a71900`（文件 `______ICD_______FGMC_____.xlsx` / `___________________(____2____).xlsx`）与 AMS `0af61c2a`（`单模块需求矩阵分析_设备2软件高层_-裁剪.xlsx`）。

#### 复现方式

1. 对上述真实目录跑 `build_trace_index(dir, profile.traceability, profile=profile)`：FGMC → `FileNotFoundError: Cannot locate Table 1 (patterns ('*追溯*.xlsx', '*接口基线*.xlsx'))`；AMS → `Cannot locate Table 2 (patterns ('单模块需求矩阵分析（设备2软件高层）-裁剪.xlsx',))`。
2. 或最小重放：任一 profile 任务上传追溯表后，把 `<job_dir>/input/traceability/` 内落盘文件改名再续跑，Step 3 同样抛错。

#### 影响范围

反向追溯表预筛选入口（`trace_parser._discover_trace_files`，唯一调用方 `build_trace_index` ← `pipeline._match_reverse_with_trace`）。凡上传的追溯表文件名未命中 profile 模式（含部署环境字符清洗、不同批次命名、全角/半角差异）即整任务失败。严重度依命名习惯：AMS 模式为精确字面名最脆，FGMC / HSCU / RPDU 为关键词 glob 次之。

#### 原因分析

（已定位）表 1 / 表 2 的区分纯靠文件名模式，内容不参与识别；模式未命中即抛 `FileNotFoundError`（归类 `INPUT_FILE`）。老代码曾有的「主名失败 → `trace_dir.glob('*.xlsx')` 排序兜底」（CHANGELOG 有记录）在 Issue #63 / #74 profile 重构后消失，属回归。附带两处同名类缺陷：候选池 `glob("*.xlsx")` 在 Linux 容器下大小写敏感（`.XLSX` 直接被漏掉）；一个文件名同时命中两套模式时会被两张表同时读、另一候选反被忽略。

#### 修复方案

`_discover_trace_files` 改分层定位（不加配置、不动 profile、不改选 sheet 逻辑）：

1. **文件名模式优先**（原路径逐字保留）；
2. 未命中时**按内容判型兜底**：表 1 = 任一 sheet 首个非空行同时含 ERD 与 ICD 列头关键词（复用既有 `_TABLE1_ERD_KEYWORDS` / `_TABLE1_ICD_KEYWORDS`）；表 2 = 前 50 行 × 12 列内含 `_HLR_` 高层需求编号。识别成功打 `[trace] Table N located by content …`；均识别不出保持原 `FileNotFoundError`（不引入静默行为）。判别矩阵预演（4 控制器 × 正常/降级共 13 文件 + RPDU 桥接表）全部正确：T1 文件仅命中 probe_t1、T2 文件仅命中 probe_t2、桥接表（ERD↔ERD）两者均不命中；
3. 小修：`.xlsx` 大小写不敏感入池；表 2 名称匹配优先避开已被表 1 认领的文件（仅剩单文件时回退共享——保持旧「单文件同时承载两表」能力）。

#### 修改文件

1. `backend/app/v4/traceability/trace_parser.py`（新增 `_HLR_ID_MARKER` / `_PROBE_DATA_ROWS` / `_PROBE_SCAN_COLS` 常量、`_probe_table1_like` / `_probe_table2_like` / `_locate_missing_table_by_content` 函数，重写 `_discover_trace_files` 前半段）——**当前未提交**
2. `backend/tests/test_trace_discovery_fallback.py`（新增 8 用例；本地文件不入库）

未改：任何 profile `config.yaml`、`_select_sheet`、`_read_table*` 读取逻辑、`coverage.py`、正向流程。

#### 验证方式

```bash
cd backend
python -m pytest tests/test_trace_discovery_fallback.py -q
python -m pytest tests/ -q --continue-on-collection-errors
# 真实数据：4 个正常目录索引摘要 digest 对照（改前/改后一致）+ 12 个降级目录 build_trace_index 复跑
```

#### 验证结果

**已通过（本机，2026-10-16）**：

1. 零回归：ams / fgmc / hscu / rpdu 各一正常任务的索引摘要（HLR→Block 全量 sha1 + 计数）与改前**逐项一致**（ams 265/10/364/296、fgmc 9/6/160/550、hscu 15/9/6/30、rpdu 673/1392/53669/601835）。
2. 降级恢复：12 个降级命名真实目录**全部由 FileNotFoundError 变为成功**，且 AMS / FGMC 索引计数与同名正常任务完全相同（内容判型选出的文件与按名匹配等价）。
3. 新增单测 **8 passed**；全量回归 **214 passed / 6 failed / 1 skipped / 10 errors**——6 失败与 10 收集错误与留档基线同集（非本次引入），214 = 206 基线 + 新增 8。

#### 遗留问题

1. **改动未提交**；需**重建后端镜像**才在服务器生效（无新端口 / 无新环境变量 / 无权限变化）。
2. 内容判型对表 2 依赖 `_HLR_` 编号形态；出现无该形态的编号体系时兜底退回原报错（宁失败不误配——桥接表不被误认领正依赖此特性）。
3. sheet 改名适配（`_select_sheet` 关键词未命中按序号静默回退）未在本次范围内，后续按需评估。
4. Issue 编号待用户回填。

## BUG-20261019-001：正向 V3 Excel 兜底报告因 sys.path 缺失导入失败

#### 状态

verified

#### 发现日期

2026-10-19

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限正向适配层。Issue 编号待用户回填。

#### 问题现象

正向任务在「报告生成」步骤失败：

```text
ForwardRunError: 正向 Excel 报告生成失败（exit=1）
ModuleNotFoundError: No module named 'multi_judge_aggregate'
```

MOCK 与真实模型模式都会触发；runner 自身生成的 xlsx 实际已写出，但兜底步骤抛异常后任务仍被判失败。

#### 复现方式

```bash
cd backend/forward
python -c "import runpy, sys; g = runpy.run_path(sys.argv[1], run_name='forward_excel'); \
  m = g.get('main'); m() if callable(m) else None" "multi_judge协同/gen_excel_report.py"
```

稳定复现 `ModuleNotFoundError`（在脚本第 34 行 `from multi_judge_aggregate import _consensus_label`）。

#### 影响范围

`backend/app/forward/artifacts.run_excel_report` → 所有走到 Excel 兜底的正向任务；反向管线不受影响。

#### 原因分析

（已定位）V3 的 `gen_excel_report.py` 顶层直接 import 同目录的 `multi_judge_aggregate` / `multi_judge_report` / `multi_judge_summary`。直接执行脚本时，Python 自动把脚本所在目录放到 `sys.path[0]`；但 V3 起脚本的 `__main__` 是自测入口，适配层改为 `python -c` + `runpy.run_path` 调用 `main()`，此时 `sys.path[0]` 是 `backend/forward`（cwd），`multi_judge协同/` 不在搜索路径中，三个兄弟模块不可见。属于 V3 集成适配引入的回归。

#### 修复方案

在 runpy 前把脚本所在目录插入 `sys.path`，等价于正常脚本执行：

```python
sys.path.insert(0, os.path.dirname(os.path.abspath(p)))
```

不改 cwd、不改 V3 脚本、不改 runner 的 Excel 生成逻辑。

#### 修改文件

1. `backend/app/forward/artifacts.py`（`run_excel_report` 的 `-c` 代码字符串；当前未提交）
2. `backend/tests/test_forward_artifacts.py`（新增回归用例 `test_excel_script_can_import_sibling_modules`；本地文件不入库）

#### 验证方式

1. 用上方复现命令重跑：应越过 import，进入读取 `runs/integration_workspace/multi_judge_aggregate.json` 的逻辑。
2. 构造含兄弟模块 + `main()` + `__main__` 守卫的临时脚本，调用 `run_excel_report`，确认兄弟 import 成功、只执行 `main()`。
3. `python -m pytest backend/tests/test_forward_artifacts.py -q`。
4. 正向目标套件 66 个用例。

#### 验证结果

**已通过（本机，2026-10-19）**：

1. 复现命令不再报 `ModuleNotFoundError`；本地因无 `runs/integration_workspace/multi_judge_aggregate.json` 而报 `FileNotFoundError`（预期，真实任务目录中存在该文件）。
2. 临时脚本验证通过：兄弟模块 import 成功、`main()` 被调用、`__main__` 未执行。
3. `test_forward_artifacts.py` 10 passed（含新增回归用例）。
4. 正向目标套件 67 passed。
5. 尚未在真实 MOCK/真实模型任务与服务器环境复验。

#### 遗留问题

1. 改动未提交；需重建后端镜像才在服务器生效。
2. 尚未执行真实端到端任务复验（MOCK E2E / 真实模型 E2E）。
3. Issue 编号待用户回填。

## BUG-20261023-001：表格式 SWHLR 的 AI LABEL 未参与显式路径路由

#### 状态

verified

#### 发现日期

2026-10-23

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。Issue 编号待用户回填。范围仅限反向匹配。

#### 问题现象

需求 `FSF21000101_HLR_4720` 的内容是 104 行的 `序号 | LABEL | 周期` 表。
反向匹配结果把 `signal_category` 判为 `A429隐式`，走语义匹配路径，最终进入
裁判的 20 个 block 中有 4 个（`L244`–`L247`）根本不在该需求的 LABEL 表中；
同时 AI labeler 已正确提取的 104 个 LABEL 没有参与路由。

#### 复现方式

1. 使用 `test-input/AMSC` 与 `1022测试1.docx` 跑一次反向任务，或直接回放任务
   `f372c271-43e6-408e-9f3a-a7ee700f2c9b` 的 `hlr_requirements.json` /
   `hlr_labels.json` / `eoicd_requirements.json`。
2. 调用 `match_reverse`，检查 HLR 4720 的 `signal_category`、`match_evidence.hlr_labels`
   与 `matched_profile_keys`。

#### 影响范围

`app.v4.matching.reverse_matcher.build_hlr_profile`；所有 LABEL 单元格只有裸数字
（无 `L<num>` 前缀）的表格式 SWHLR。

#### 原因分析

（已定位）`build_hlr_profile` 只使用 `extract_labels(hlr.content)`，其正则只匹配
`L(\d+)`；表格式内容中的 LABEL 是裸数字（如 `11`、`30`），提取结果为空。
`hlr.content` 含 "429"，`classify_hlr` 因此落到 `A429隐式`，走
`_match_path_semantic`：该路径不做 label 约束，扫描所有总线重叠 block；大量
block 同分后按稳定排序截断 top-20，`L244`–`L247` 恰好落入窗口。AI labeler 的
`lbl.labels` 已包含正确的 104 个 LABEL，但 `build_hlr_profile` 未使用。

#### 修复方案

最小修复，仅改路由输入：

1. `build_hlr_profile` 以 `lbl.labels` 为主，合并 `extract_labels(hlr.content)`，
   统一为 `L<num>` 并去重。
2. 若有 label 且 `classify_hlr` 原分类为 `A429隐式`/`逻辑/非通信`，改为
   `A429显式`，走 label 前缀精确匹配路径。

不修改 top-K、语义匹配、Prompt、裁判或报告结构。

#### 修改文件

1. `backend/app/v4/matching/reverse_matcher.py`（`build_hlr_profile`）
2. `backend/tests/test_reverse_label_profile.py`（新增 3 个回归用例；本地文件，
   `backend/tests/` 已在 `.gitignore` 中，不入库）

#### 验证方式

1. `cd backend && python -m pytest tests/test_reverse_label_profile.py -q`
2. 回放任务 `f372c271-43e6-408e-9f3a-a7ee700f2c9b` 的 17 条 HLR，对比修改前后
   的 `signal_category` / `match_type` / `matched_profile_keys`。
3. `cd backend && python -m pytest tests -q --continue-on-collection-errors`

#### 验证结果

**已通过（本机，2026-10-23）**：

1. 新增回归用例 3 passed。
2. 回放结果：仅 HLR 4720 变化；`signal_category` 由 `A429隐式` 变为
   `A429显式`，`hlr_labels` 为 104 个，20 个 matched key 全部落在 HLR 的 LABEL
   集合内，`L244`–`L247` 不再出现。
3. 可收集测试：278 passed / 6 failed / 1 skipped / 10 collection errors。6 个
   failed 与 10 个 collection errors 均为既有问题（job cancel/parse 及
   `app.v4.reverse`、`app.v4.shared.parsing` 源文件缺失），与本次修改无关。
4. 未执行完整反向 E2E（需重新跑模型与 Word 输出）。

#### 遗留问题

1. 问题 1（top-20 窗口只覆盖 104 个 LABEL 中的 4 个）未修复；B3 标签级比对方案
   本次不实施。
2. 改动未提交；Issue 编号待用户回填。
3. 尚未跑完整反向 E2E 复验最终 `reverse_matches.json` 与 Word 报告。

## BUG-20261023-002：反向 HLR 633 表格位号未提取、bit 证据块被过滤、状态/实例口径过严

#### 发现日期

2026-10-23

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线。

#### 问题现象

以 `test-input/AMSC` 与 `1022测试1.docx` 跑反向任务，`FSF21000101_HLR_633`
出现三类问题：

1. SWHLR 将 `OneState/ZeroState` 写成“有效/无效”“有权/无权”等词时，裁判判不一致。
2. HLR 表格中的 `bit10`、`bit11`、`bit12`、`bit13` 未参与位匹配，其中 `bit13`
   对应的 `L262/HPGC_ACTIVATION` 未进入裁判证据。
3. HLR 用左右两行描述同一 bit10 的两个通道实例，裁判按“2 行对 1 个 Block”
   判不一致。

#### 复现方式

1. 回放任务 `f372c271-43e6-408e-9f3a-a7ee700f2c9b` 的
   `hlr_requirements.json` / `hlr_labels.json` / `eoicd_requirements.json`。
2. 调用 `match_reverse`，检查 HLR 633 的 `bit_fields` 与
   `matched_profile_keys`。
3. 调用三家裁判，检查 `coverage_status` 与 `analysis`。

#### 影响范围

`app.v4.matching.hlr_classifier.extract_bit_fields`、
`app.v4.matching.reverse_matcher._filter_sn_zero_within_label`、反向裁判与
一星复查提示词；所有使用 `| bitN | ... |` 表格写法的 SWHLR。

#### 原因分析

1. `extract_bit_fields` 的英文模式要求 `bitN` 后出现“为/是/=/的”等词；
   `| bit13 | 有效-1；无效-0 |` 只有位号单元格，四种模式都匹配不到，整张表的
   单 bit 定义丢失（只偶然提取到 `bit15~bit16` 范围）。
2. `_filter_sn_zero_within_label` 在同一个 Label 已有 `signal_name>0` 的块时，
   会删除所有 `signal_name=0` 的块。`HPGC_ACTIVATION` 的 `signal_name=0`，
   但 `bit_field=20`（HLR 明确写了 bit13），被误当作同 Label 噪声删除。
3. `reverse_judge.md` 的“禁止为差异找借口”条款过严，且缺少“状态语义等价”
   与“定义/实例”通用规则；`re_review` 的 EoICD 证据只列 Label/方向/类型/
   位/范围/单位，复查模型看不到 OneState/ZeroState 与子信号状态。

#### 修复方案

只改反向管线，不新增实例路径字段：

1. `hlr_classifier.extract_bit_fields` 增加表格位号模式
   `| bitN |` / `| bitN~bitM |`，与既有模式按 `(offset, size)` 去重。
2. `_filter_sn_zero_within_label` 在 `bit_field >= 12`（偏移命中或偏移+宽度
   命中）时保留该块，因为 HLR 明确位号属于证据级准入，不是词元噪声。
3. `reverse_judge.md` 增加“状态语义等价”和“定义与实例”规则，放宽
   “表述不同/状态词不同”的误判，同时保留对真实技术矛盾的严格判定；
   `re_review.md` 同步增加相同口径。
4. `semantic_judge._build_reverse_user_prompt` 删除误导性的
   `通道变体数` / `通道=N` 展示（L262 实际有 4 个实例却显示 1）。
5. `re_review._build_re_review_user_prompt` 补充 OneState/ZeroState、
   CodedSet 与字内子信号明细；label/方向改为优先读 Block 字段。

A/B 实验（同一证据，仅比较是否附加接口实例路径）结果：两组三家判定与置信度
完全一致，B 组 prompt 增大约 20% 且触发 deepseek 截断重试，故不实现实例路径。

#### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/comparison/semantic_judge.py`
4. `backend/app/v4/comparison/re_review.py`
5. `backend/app/v4/prompts/reverse_judge.md`
6. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 对 HLR 633 调用 `extract_bit_fields`，检查返回 `10/11/12/13/15(size=2)`。
2. 回放 HLR 633，检查 `matched_profile_keys` 包含
   `L262/HPGC_ACTIVATION`，且共 5 个 Block。
3. 用真实匹配结果、真实 prompt 调用 deepseek/minimax/qwen；再以一星复查
   prompt 复查。
4. 回放全部 17 条 HLR，对比修改前后的 `match_type` 与 matched keys。
5. 可收集测试回归：`python -m pytest tests -q --ignore=...`。

#### 验证结果

**已通过（本机，2026-10-23）**：

1. `extract_bit_fields` 对 HLR 633 返回 5 个位声明：
   `bit10`、`bit11`、`bit12`、`bit13`、`bit15~bit16`。
2. HLR 633 匹配结果为 5 个 Block，`L262/HPGC_ACTIVATION` 已进入证据。
3. 初始裁判：deepseek inconsistent（bit12 内容语义异议）、minimax covered
   0.97、qwen covered 0.90；一星复查后三家均为 covered
   （deepseek 0.88 / minimax 0.98 / qwen 0.95）。左右两行 bit10 均被识别为
   同一 Block 的通道实例，状态词按语义等价处理。
4. 17 条 HLR 回放：匹配类型数量不变（10 已匹配 / 7 待确定）；HLR 633 +1、
   HLR 680 +3、HLR 892 +5，均为 HLR 明确位号对应的 Block；HLR 4720 的差异
   来自既有 LABEL 路由修复，不是本次改动。
5. 可收集测试：278 passed / 6 failed / 1 skipped；6 个 failed 与既有
   job cancel/orphan/parse 问题一致，10 个 collection errors 仍为
   `app.v4.reverse`、`app.v4.shared.parsing` 源文件缺失的既有问题。

#### 遗留问题

1. 未跑完整反向 E2E（重新解析、全量标注、全部 17 条裁判与 Word 报告）。
2. 改动未提交，Issue 编号待用户回填。
3. 初始裁判仍可能对个别内容语义提出异议（如 HLR 633 的 bit12
   “过压故障标志” vs “HP high pressure condition”），由一星复查与多数共识
   兜底；如需完全消除，应单独确认该条业务语义。

---

## BUG-20261026-001：反向裁判把英文 bitN 当物理位号再减 1

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线。

#### 问题现象

`FSF21000101_HLR_680` 的 SWHLR 用表格逐行写 `bit10`~`bit28`。旧运行中
deepseek/minimax 在初判里把 `bitN` 当作“物理第 N 位”，统一换算为
`offset=N-1`，据此把整表判为“系统性偏移 1 位”并给出 inconsistent；
qwen 则按 1 基物理位理解。新版运行虽给出 covered，但 analysis 仍写成
“按物理位号→0基偏移换算”，位号基准处于歧义状态，判定可能随模型/运行翻转。

#### 影响范围

`app.v4.comparison.semantic_judge._build_reverse_user_prompt`、
`app.v4.prompts.reverse_judge`、`app.v4.prompts.re_review`；所有以英文
`bitN`/`bitN~bitM` 描述 A429 位号的 SWHLR。

#### 原因分析

1. `reverse_judge.md` / `re_review.md` 只写了中文“第 N 位”是 1 基物理位、
   需换算为 0 基，没有说明英文 `bitN` 与 EoICD `BitOffsetWithinDS` 同基准。
2. `semantic_judge` 的位声明标题写成“物理位号→0基换算”，把英文 `bitN`
   也暗示成物理位号；模型因此把中文的 -1 规则套到英文写法上。
3. 匹配层 `extract_bit_fields` 本身是正确的（英文 `bitN`→offset=N，中文
   “第N位”→offset=N-1）；HLR 680 最新匹配结果 20 个 Block 的
   `bit_field` 均为 20，包括 bit18/26/27 对应的 PACK_OVHT、
   ZONE_DUCT_OVHT、ADJ_ZONE_DUCT_OVHT。问题只在裁判/复查的基准说明。

#### 修复方案

只改反向管线的提示词与位声明展示，不改匹配、评分、API 与正向管线：

1. `reverse_judge.md` 新增“位号基准”一节：中文“第 N 位”→offset=N-1；
   英文 `bitN`→offset=N，不得再减 1；两种写法分别换算。
2. `re_review.md` 的“判定口径”增加同一规则，并明确不得因 provider 对
   位号基准的意见分歧而判 needs_review。
3. `semantic_judge` 的 ICD 锚点位偏移约定补上英文 `bitN` 规则；位声明
   标题改为“已归一为 0 基 offset（中文第N位按 N-1，英文 bitN 按 N 原值）”。

#### 修改文件

1. `backend/app/v4/comparison/semantic_judge.py`
2. `backend/app/v4/prompts/reverse_judge.md`
3. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 用真实 HLR 680 案例重建 `ReverseCase`，渲染 reverse prompt，检查位号
   规则与位声明标题。
2. 用同一 prompt 调用 deepseek/minimax/qwen，检查三家对 bit10~bit28 的
   映射与最终 coverage_status。
3. 运行触及 `semantic_judge`/`re_review` 的已有测试。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. HLR 680 的 prompt 包含“英文 bitN/BitN 与 EoICD 同一基准，bitN 直接
   对应 offset=N，不得再减 1”；位声明标题为“已归一为 0 基 offset…”，
   `bit10 → offset=10`、`bit28 → offset=28`。
2. 三模型复判均为 covered：deepseek 0.85、minimax 0.94、qwen 0.90；
   analysis 逐项采用 bitN→offset=N，bit18/26/27 分别对齐
   PACK_OVHT/ZONE_DUCT_OVHT/ADJ_ZONE_DUCT_OVHT。
3. `pytest tests/test_forward_config_builder.py tests/test_job_cancel.py
   tests/test_pipeline_errors.py`：48 passed / 1 failed；失败项为既有的
   `job_scheduler.py:155 except BaseException` 检查，与本次改动无关。
   4 个反向测试模块仍因 `app.v4.reverse.*` 源文件缺失而在收集阶段报错，
   属既有问题。

#### 遗留问题

1. 未重跑完整反向 E2E（重新解析、全量标注、全部 17 条裁判与 Word 报告）。
2. 改动未提交，Issue 编号待用户回填。
3. 中文“第N位”与英文 bitN 混写的 HLR 本次无真实样例；规则已按写法分别
   说明，但仍建议后续补一条混写用例。

## BUG-20261026-002：反向裁判看不到来源表与 A429 word，同 Label 跨 word 的 Block 无法区分

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线；与 BUG-20261026-001 同属 HLR 680 排查。

#### 问题现象

HLR 680 的案例共匹配 20 个 Block：16 个来自 Publisher Table、属于
`L272_ACS_Status_Word1`；另外 4 个来自 Subscriber Table，分别属于
`L272_APU_Status_Word_3`（Load_Control_Valve_Open_Position、
Impending_Filter_Bypass_Switch、LOP_Switch）和
`L272_Overheat_Detection_Failures`（FWD_CARGO_TRIM_AREA_O_D_FAIL），
位号 11/12/13/16 与 Publisher 信号重叠。裁判 prompt 只序列化
block_key / signal_family / 属性，AI 看不到来源表和所属 word；deepseek
只能把 4 个 Block 猜成“另一设备实例”，minimax 只能按“未被 SWHLR 引用”
排除，qwen 未提及。若其他 Subscriber Block 分数更高，还可能挤占 top-K 名额。

#### 影响范围

`app.v4.matching.reverse_case_builder._serialize_block`、
`app.v4.comparison.semantic_judge._build_reverse_user_prompt`、
`app.v4.comparison.re_review._build_re_review_user_prompt`、
`app.v4.prompts.reverse_judge`、`app.v4.prompts.re_review`；所有同一
Label 下存在多个 A429 word / Publisher-Subscriber 混合 Block 的反向案例。

#### 原因分析

1. `_serialize_block` 只输出 block_key、signal_family、label、方向、总线、
   通道数和合并属性；`EoICDRequirement.source`（Publisher/Subscriber）与
   `signal_name` 中的 word 段在序列化时被丢弃。
2. `block_key` 形如 `L272/PACK_OVHT`，只保留 Label 和叶节点，无法表达
   “同 Label 不同 word”；A429 的位偏移只在同一 word 内有意义，跨 word
   的同 Label 同位号是不同定义。
3. 提示词没有说明来源表/word 的判定口径，AI 只能从信号名推测，结论不稳定，
   也无法解释为什么同 Label 同位号不构成矛盾。

#### 修复方案

只改反向裁判证据与提示词，不改匹配、评分、API 与正向管线：

1. `_serialize_block` 新增 `sources`（去重排序的 Publisher Table /
   Subscriber Table）与 `words`（该 Block 中所有条目所属 A429 word，
   去重排序）。
2. word 提取按路径形态：
   - 层级路径 `...Msg.L272_ACS_Status_Word1.PACK_OVHT` 取叶节点的父段；
   - 扁平 Subscriber 路径 `...pi429_A1_272_1.L272_1_A1_...` 取 Label +
     可选数字 word 索引前缀（`L272_1`），剥离通道后缀，避免把
     A1/A2/B1/B2/S1/S2 当成不同 word。
3. 裁判与复查 prompt 渲染这两个字段；`reverse_judge.md` 新增“A429 word
   与来源表”一节，`re_review.md` 增加同一判定口径：不同 word 同 Label
   同位号是不同定义；先按 SWHLR 信号名确定所属 word 再比对；来源表只
   说明定义来源，不单独作为判定依据，不得仅因 Subscriber 就排除。

#### 修改文件

1. `backend/app/v4/matching/reverse_case_builder.py`
2. `backend/app/v4/comparison/semantic_judge.py`
3. `backend/app/v4/comparison/re_review.py`
4. `backend/app/v4/prompts/reverse_judge.md`
5. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 用 HLR 680 最新运行的 EoICD/匹配结果重建 Block 与 ReverseCase，
   检查 20 个 Block 的 `sources`/`words`。
2. 渲染 reverse prompt 与 re-review prompt，确认每个 Block 都带来源表和 word。
3. 用同一新 prompt 调用 deepseek/minimax/qwen，检查三家是否引用
   word/来源表并保持 covered。
4. 运行既有反向/管线的定向测试。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. HLR 680 的 16 个 Publisher Block 均输出
   `sources=['Publisher Table']`、`words=['L272_ACS_Status_Word1']`；
   4 个 Subscriber Block 分别输出 `L272_APU_Status_Word_3` /
   `L272_Overheat_Detection_Failures`。
2. 全量 1628 个 Block：946 个单 word、16 个多 word、666 个非 A429 无 word；
   多 word 的 16 个均有真实多定义（如 L356 的 OA/OB 两个 word、L30 的
   两套 CRC 定义），扁平 Subscriber 的 A1/A2/B1/B2/S1/S2 通道已归并为
   同一 word。
3. 新 prompt 三模型复判 HLR 680 均为 covered：deepseek 0.90（明确写
   SWHLR 只引用 `L272_ACS_Status_Word1`，Block 9/15/16/17 属不同 word、
   不在比对范围）、minimax 0.98（明确排除 `L272_APU_Status_Word_3` 与
   `L272_Overheat_Detection_Failures` 上的 Block）、qwen 0.95（未逐字
   引用 word，但判定 covered）。
4. `pytest tests/test_reverse_label_profile.py tests/test_pipeline_errors.py -q`
   → 29 passed；`compileall` 通过。4 个 `test_reverse_*` 模块仍因
   `app.v4.reverse.*` 缺失在收集阶段报错，属既有问题。

#### 遗留问题

1. 未重跑完整 17 条 HLR 回放与 Word 报告；本次只验证 HLR 680。
2. 匹配层 top-K 名额问题未改：Subscriber Block 仍可能挤占名额（本次
   4 个 Subscriber Block 排名 9/15/16/17，真正的 bit18/26/27 Publisher
   Block 排名 18~20，紧贴 top-20 截断线）。若后续出现更高分的
   Subscriber Block，需要单独调整匹配层。
3. 改动未提交，Issue 编号待用户回填。


## BUG-20261026-003：反向裁判把 ID/内容型字段的自定义内容判成不一致，并可能用信号级公共属性否定子信号明细

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线；由 HLR 3898 / 3958 / 4060 的 MSID、Test_ID 判定排查引出。

#### 问题现象

HLR 3898 明确写出 `LABEL356的bit23~bit12=空气管理系统成员系统ID`，EoICD 对应子信号为 `MSID: bit12, 12bit, BNR`，位偏移/位宽一致。部分能力较弱的模型会把“MSID 这种字段名对应的详细内容描述”当作内容语义断言，认为 EoICD 未定义“空气管理系统成员系统ID”这一含义，从而判 inconsistent 或 needs_review。HLR 3958/4060 的 `Command=0001000/0000011`、`Test_ID` 内部 8 bit 测试 ID 码也有同类风险。另一方面，多子信号 Block 的“信号级公共属性”是各 profile 合并后的参考值（如 L356 显示 `PAD/2bit/offset10`，实际 HLR 比对的是 `MSID/12bit/offset12`），弱模型可能拿公共属性否定子信号明细。

#### 影响范围

`app.v4.prompts.reverse_judge`、`app.v4.prompts.re_review` 的判定口径；`app.v4.comparison.semantic_judge._build_reverse_user_prompt` 与 `app.v4.comparison.re_review._build_re_review_user_prompt` 的证据标注。涉及所有含 ID/Code/Name/Command/Test_ID 等标识/内容型字段，以及带 `sub_signals` 的多子信号 Block 的反向案例。

#### 原因分析

1. `reverse_judge.md` 的“内容语义是否与 EoICD 信号定义矛盾”没有任何标识/内容型字段的例外，模型只能按“信号名逐字对应”判断；ID 类字段的具体取值/业务名称由使用方自定义，EoICD 通常只定义位宽/格式/范围，不枚举内容。
2. 证据中“信号级公共属性”与“字内子信号明细”并列，未说明优先级；`merged_attributes` 的多子信号合并值可能取自其中一个子信号。
3. 初判与复查 prompt 缺少同一口径，复查阶段可能重新引入同类误判。
4. EoICD 对 OPAQUE 字段未给出内部子位布局时，SWHLR 对内部内容的细化（如 23 bit Test_ID 中的 8 bit 测试 ID 码）被误当成位宽矛盾。

#### 修复方案

在初判与复查 prompt 中增加通用规则（不针对具体 HLR 写死）：

1. **标识/内容型字段自定义内容**：ID、MSID、Code、Name、Command、Test_ID、Number、标识、编号、代码、名称、命令等字段，具体取值/业务名称属于使用方自定义内容；只要与字段类别相容，不因措辞不同或 EoICD 未枚举该值而判 inconsistent 或 needs_review。
2. **唯一保留的 inconsistent 情形**：改述为另一物理量、与字段类别不相容、取值/编码与 EoICD 明确的范围/CodedSet/格式矛盾、位偏移/位宽与 EoICD 已定义的内部布局矛盾。
3. **OPAQUE 内部细化**：EoICD 只给整体位偏移/位宽、未细分内部子信号时，SWHLR 对字段内部子段的内容说明属于自定义内容细化，不构成位宽矛盾；EoICD 已给出内部子信号明细时仍按明细比对。
4. **子信号明细优先**：Block 的“信号级公共属性”仅为合并参考值，存在“字内子信号明细”时，SWHLR 对子信号的位声明优先与子信号自身比对。
5. 证据渲染同步标注：初判 prompt 的“信号级公共属性”改为“Block 内合并参考值；下方有字内子信号明细时以子信号明细为准”；复查 prompt 在子信号明细前加同义说明。

#### 修改文件

1. `backend/app/v4/prompts/reverse_judge.md`
2. `backend/app/v4/prompts/re_review.md`
3. `backend/app/v4/comparison/semantic_judge.py`
4. `backend/app/v4/comparison/re_review.py`

#### 验证方式

1. 用最新运行的 EoICD/匹配结果重建 HLR 3898/3958/4060 的 ReverseCase，渲染初判 prompt，确认公共属性标注与子信号明细。
2. 用新 prompt 调用 deepseek/minimax/qwen，检查 MSID/Test_ID 不再被判 inconsistent，且仍能识别真实的位偏移/位宽矛盾。
3. 运行反向/管线定向测试与全量 `tests/` 回归。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. HLR 3898 的 prompt 显示“信号级公共属性（Block 内合并参考值…）”，子信号 `MSID: bit12, 12bit, BNR`、`Command: bit24, 7bit, ISO-5`、`Pad: bit10, 2bit, PAD` 完整可见。
2. 实跑三家模型：
   - HLR 3898：deepseek covered 0.65、qwen needs_review 0.6、minimax needs_review 0.76；三家均明确把 MSID 的详细描述判为标识型字段的合法自定义内容，未再判 inconsistent。minimax/qwen 的 needs_review 仅因 `bit8~9` 未定义与“有效标志”无 EoICD 定义，与本次规则无关。
   - HLR 3958：deepseek covered 0.78、qwen covered 0.9、minimax needs_review 0.9（仅“有效标志”缺失）；MSID/Command 内容均未判 inconsistent。
   - HLR 4060：deepseek 0.85、minimax 0.94、qwen 0.85 全部 covered；minimax 在规则补充前曾因 L230 `Test_ID` 内部 8 bit 与整体 23 bit OPAQUE 判 inconsistent，补充“OPAQUE 内部细化”规则后改为 covered，并明确引用“EoICD 未给出内部子位布局，8 bit 细化属自定义内容”。
3. 反例校验（确认规则只放行自定义内容、不放行真实矛盾）：把 HLR 4060 的 MSID 说明改为“空气温度（单位：摄氏度）”→ deepseek inconsistent 0.9（明确引用“标识字段被改述为有量纲物理量”）；把 MSID 改为 `bit23~bit10`（14 bit）→ deepseek inconsistent 0.85（明确引用“与已给出的子信号明细偏移/宽度矛盾”）。
4. 复查链路：用 HLR 4060 构造 minimax 误判 inconsistent（理由为 EoICD 未定义“空气管理系统成员系统ID”），新复查 prompt 下 minimax 改为 covered 0.99，并明确引用标识/内容型字段规则。
5. `pytest tests/test_reverse_label_profile.py tests/test_pipeline_errors.py -q` → 29 passed；`pytest tests -q --continue-on-collection-errors` → 278 passed / 6 failed / 10 errors，失败与收集错误均为既有问题（`app.v4.reverse.*`/controller 模块缺失、job cancel/BaseException 检查），与本次改动无关。

#### 遗留问题

1. 未重跑完整 17 条 HLR 回放与 Word 报告。
2. HLR 3898/3958 的 `needs_review` 仍可能由“有效标志”无 EoICD 定义、`bit8~9` 未定义触发，属独立问题，本次未改。
3. 改动未提交，Issue 编号待用户回填。


## BUG-20261026-004：反向裁判对 HLR 描述与信号名“咬文嚼字”，同义/缩写/详略差异被判不一致

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线；与 BUG-20261026-003 同属裁判语义判定过严问题，但本条针对非 ID 类信号的通用措辞差异。

#### 问题现象

能力较弱的模型会把 SWHLR 的中文描述与 EoICD 英文信号名逐词比对：只要不是字面相同，就可能判“内容语义不一致”。例如 EoICD 为 `PACK_OVHT`（Overheat），SWHLR 写“组件超温告警”或“组件温度过高”，本属同一事件的不同表述，却可能被当成两个不同含义；缩写与全称（MSID ↔ Member System ID）、中英文、同义词、词序、通用类别词（信号/标志/状态/告警）的有无也存在同类风险。

#### 影响范围

`app.v4.prompts.reverse_judge`、`app.v4.prompts.re_review` 的判定口径；所有 SWHLR 使用中文业务叫法、缩写展开、同义表述或不同详略程度描述 EoICD 信号的反向案例。

#### 原因分析

1. `reverse_judge.md` 的“内容语义”规则要求 SWHLR 说明与 EoICD 信号名/子信号名所表达的定义一致，但没有说明“一致”是语义层面而非字面层面。
2. 已有“状态语义等价”只覆盖 1/0 状态词，“标识/内容型字段”只覆盖 ID 类字段；普通信号名的同义/缩写/详略差异没有通用规则。
3. 复查 prompt 同样缺少该口径。

#### 修复方案

在初判与复查 prompt 中新增“信号名/描述语义近似等价”通用规则（不针对具体 HLR 写死）：

1. 判断两者是否指向同一个物理量、事件、状态或对象，不要求逐词对应。
2. 以下属于表述差异，不构成内容语义错配：缩写与全称、中英文对应、同义词/近义词、词序、单复数、连接符/下划线、通用类别词（信号/标志/状态/指令/告警/数据/值）的有无、同一概念的不同详略程度。
3. 保留真实矛盾的判定：描述指向另一物理量（温度 vs 压力）、另一事件/状态（过热 vs 过压）、另一对象（APU vs 发动机）、或相反动作/极性（打开 vs 关闭、有效 vs 无效）时，仍判 inconsistent。
4. 描述能合理落到该信号名所指的对象上时判 covered，不得仅因表述不够精确或不能逐字对应而判 needs_review；避免把过于笼统的描述当作同义。

#### 修改文件

1. `backend/app/v4/prompts/reverse_judge.md`
2. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 用合成 `L272/PACK_OVHT`（offset18、1bit、DIS、OneState=Overheat）案例测试同义改写与另一事件改写。
2. 用真实且已确认存在矛盾的 REV-0001（L40 被说成座舱高度）和 REV-0010（电源可用 vs Power_Supply_Fail）回归，确认不会被新规则放过。
3. 运行反向/管线定向测试。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. 同义改写“bit18=1 判定为组件超温告警” → minimax covered 0.96；详略改写“bit18=1 表示组件温度过高” → minimax covered 0.98。
2. 另一事件“bit18=1 判定为组件过压告警” → minimax inconsistent 0.99、deepseek inconsistent 0.95，均明确说明“过压与过热是不同故障类型”。
3. 真实矛盾回归：REV-0001 minimax inconsistent 0.78（L40 的 1bit 硬件故障被说成 17bit 座舱高度）；REV-0010 minimax inconsistent 0.99（电源可用与 Power_Supply_Fail 极性相反）；均未被新规则放过。
4. 复查链路：构造 minimax 误判“PACK_OVHT 与组件温度过高字面不同 → inconsistent”，新复查 prompt 下改为 covered 0.98，并明确引用“同一事件的不同表述”规则。
5. `pytest tests/test_reverse_label_profile.py tests/test_pipeline_errors.py -q` → 29 passed。

#### 遗留问题

1. 未重跑完整 17 条 HLR 回放与 Word 报告。
2. 新规则依赖模型对“同一物理量/事件/对象”的判断，极端模糊描述仍可能产生 provider 分歧；后续可用真实误判样本继续收敛。
3. 改动未提交，Issue 编号待用户回填。


## BUG-20261026-005：反向裁判看不到 A429 字结构锚点与 SDI CodedSet，把 SDI 位（bit8/9）判成 EoICD 缺失

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线；由 HLR 3898 / 3958 的 `needs_review` 分析引出。

#### 问题现象

HLR 3898 写 `LABEL356的bit11~bit8=0000`，HLR 3958 写 `L227/L230的bit11~bit8均为0`。部分模型（deepseek）判定时称“EoICD 中 bit8、bit9 未定义/缺失”，判 needs_review；其他模型则判 covered，结论不稳定。同时，EoICD 中 SDI 的取值定义（如 `0=AMS_ID`、`0=AMS_Basic_Msg`）没有出现在裁判补充信息里。

#### 影响范围

`app.v4.parsers.eoicd_excel_parser` 的 Rule 9 过滤；`app.v4.matching.signal_profiler.build_blocks` 的同 word 协议锚点；`app.v4.comparison.semantic_judge` 与 `app.v4.comparison.re_review` 的证据渲染；两份裁判 prompt。涉及所有 SWHLR 位声明覆盖 A429 字结构字段（LABEL/SDI/SSM/PARITY），或依赖 SDI CodedSet 判定的反向案例。

#### 原因分析

1. Subscriber 表每一行的 Publisher DP 若为字结构信号（Label/SDI/SSM/Parity 等），Rule 9 会跳过整行。被跳过的行里恰好带着 SDI 的 `BitOffsetWithinDS=8`、`ParameterSize=2`、`DataFormatType=A429SDI`、`CodedSet`（如 `0=AMS_ID`）、以及 LABEL/PARITY 的位布局，导致这些定义从未进入条目化结果。
2. `build_blocks` 的 `word_protocol_fields` 只从已解析 profile 生成。L356/L227 在条目化结果中没有 SDI profile，因此 Block 证据里只有 LABEL/PARITY 锚点（甚至 L227/L230 连锚点都没有），裁判无法知道 8~9 位是 SDI。
3. `SDIExpected`（如 `0/-1/-1/0`）在 Block 公共属性里只是一个裸值，未说明它是按通道排列的期望 SDI 值、`-1` 表示不约束；弱模型把它读成“该位未定义”。
4. 复查 prompt 完全没有渲染 `word_protocol_fields`，复查阶段无法补上初判缺失的 SDI 证据。

#### 修复方案

均为反向管线内的通用处理，不针对具体 HLR 写死：

1. **解析器侧通道**：Subscriber 解析遇到 Rule 9 跳过的字结构行时，额外把该行的字结构节点（DP 优先，Subscriber 叶子作为兜底）记录到 `EoICDOutput.protocol_anchors`，按 Label 分组，只保留 `BitOffsetWithinDS`、`ParameterSize`、`DataFormatType`、`CodedSet`、`Label`、`SSM`。该字段 `exclude=True`，不写入 `eoicd_requirements.json`，条目化输出逐字节不变。DP 优先是必须的：同行 Subscriber 叶子通常是数据信号（如 `ParameterSize=32 / OPAQUE`），不能覆盖 SDI 自身的 `2 bit / A429SDI`。
2. **Block 锚点合并**：`build_blocks(profiles, protocol_anchors=None)` 把解析器锚点并入 `word_protocol_fields`（同名且同 bit 跨度视为同一字段，CodedSet 合并去重），并按 bit 偏移排序。
3. **SDI 兜底锚点**：Block 含 `SDIExpected` 但没有 SDI 锚点时（如 L230，原始表无 SDI 行），补一个 `SDI: offset=8 Bits, size=2 Bits, DataFormatType=A429SDI, SDIExpected=<Block 合并值>` 的推导锚点。
4. **证据与口径**：初判与复查 prompt 增加 [推导] SDI 位定义（offset 8~9 即物理第9~10位；`SDIExpected` 按通道顺序、`-1` 不约束；位声明覆盖 8~9 即包含 SDI）；复查 prompt 同步渲染 `word_protocol_fields` 与 `SDIExpected`；`reverse_judge.md` / `re_review.md` 增加通用 SDI 规则。
5. **调用链**：`pipeline.run_reverse_pipeline` 的非 refine 分支与 `refine.runner` 构建 Block 时传入 `eoicd_out.protocol_anchors`。复用 `--eoicd-json` 时锚点无法恢复，但第 3 条兜底仍生效。

#### 修改文件

1. `backend/app/v4/models.py`
2. `backend/app/v4/parsers/eoicd_excel_parser.py`
3. `backend/app/v4/matching/signal_profiler.py`
4. `backend/app/v4/pipeline.py`
5. `backend/app/v4/refine/runner.py`
6. `backend/app/v4/comparison/semantic_judge.py`
7. `backend/app/v4/comparison/re_review.py`
8. `backend/app/v4/prompts/reverse_judge.md`
9. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 用 `test-input/AMSC` 的 Publisher/Subscriber 表解析，确认条目化条数不变、`eoicd_requirements.json` 不含 `protocol_anchors`，并检查 L356/L227/L230 的锚点。
2. 重建 Block，确认 `word_protocol_fields` 含 SDI（offset=8、size=2、CodedSet）与 LABEL/PARITY。
3. 渲染 HLR 3898/3958 的初判与复查 prompt，确认出现 SDI 锚点与 [推导] 说明。
4. 运行定向测试与全量 `tests/` 回归。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. 解析 137,758 条，与修改前一致；`protocol_anchors` 覆盖 69 个 Label，序列化结果不含该字段（`model_dump()` 校验）。
2. 锚点实测：
   - L356：LABEL offset=0/8bit、SDI offset=8/2bit/CodedSet=`0=AMS_Basic_Msg`、PARITY offset=31/1bit；
   - L227：SDI offset=8/2bit/CodedSet=`0=AMS_ID`；
   - L230：原始表无 SDI 行，Block 兜底锚点给出 SDI offset=8/2bit、SDIExpected=`-1/0/-1/0`。
3. HLR 3898/3958 的初判 prompt 出现“同 word 协议字段”SDI 行与 [推导] SDI 位定义；复查 prompt 同样出现 SDI 锚点、`SDIExpected` 与说明。`bit11~bit8` 仍按英文 bitN 基准归一为 offset 8~11。
4. 实跑三家模型（新 prompt，含 SDI 锚点）：
   - HLR 3898：deepseek needs_review 0.75（仅“有效标志”无 EoICD 定义）、minimax covered 0.94、qwen covered 0.80；三家均明确把 `bit11~bit8` 中的 offset 8~9 识别为 SDI，并引用 CodedSet `0=AMS_Basic_Msg`，不再报“bit8/bit9 缺失”。
   - HLR 3958：deepseek covered 0.85、qwen covered 0.85、minimax needs_review 0.90（仅“有效标志”）；三家均引用 `SDIExpected=-1/0/0/-1` 并说明 `-1` 为不约束通道。
5. `pytest tests/... --ignore=<既有收集错误文件>` → 278 passed / 6 failed（与修改前基线一致，均为 job cancel / orphan / artifact reuse 等既有失败）；定向 `test_reverse_label_profile + test_pipeline_checkpoints + test_zip_entry_normalize + test_pipeline_errors` → 47 passed。

#### 遗留问题

1. HLR 3898/3958 的“有效标志”仍无 EoICD 定义支撑（deepseek/minimax 仍因此判 needs_review），属 SSM/有效性字段的独立问题，本次未改。
2. 复用 `--eoicd-json` 时解析器锚点不可恢复（标准管线不受影响）。
3. 改动未提交，Issue 编号待用户回填。

## BUG-20261026-006：反向裁判看不到字内子信号自己的 CodedSet，误判“EoICD 未提供 1/0 映射”

#### 发现日期

2026-10-26

#### 关联 Issue / PR

分支 `issue-x-x`（改动未提交）。范围仅限反向管线；由 HLR 4878 的判定分析引出。

#### 问题现象

HLR 4878 要求 `bit25=1` 时使用对应端口 LABEL 数据并置“有效标志”为有效。EoICD 中 `A429Payload_POT1_Validaty`（offset=25、1bit、COD）明确给出 `CodedSet=1=Invalid;0=Valid`，但 deepseek、qwen 判定时称“这涉及 Validity 位的值语义；EoICD 未提供该位的 1/0 与有效/无效映射”，据此判 needs_review；仅 minimax 自行推断出 `1=Invalid、0=Valid` 并判 inconsistent。

#### 影响范围

`app.v4.matching.reverse_case_builder._serialize_block` 的判断 case 序列化；`app.v4.comparison.semantic_judge` 与 `app.v4.comparison.re_review` 的子信号证据渲染；两份裁判 prompt。涉及所有“一个 A429 word 内多个子信号各有不同 CodedSet”的反向案例。匹配与评分不受影响。

#### 原因分析

1. 解析层没有问题：`CodedSet` 已进入条目化结果（该 Block 相关 36 条），`build_profiles` 的 `entries` 也按 `dp_ref_name` 保留了每个子信号自己的 `CodedSet`。
2. `build_profiles` 合并 profile 属性时，把同一 Block 内多个子信号的 `CodedSet` 用 `/` 拼成 Block 级公共值（如 `1=OK/1=Invalid;0=Valid`），丢失了“哪个编码属于哪个子信号”的绑定。
3. `build_blocks` 组装 `sub_signals` 时只输出 `dp_name / bit_offset / size / dtype`，子信号行没有任何状态/编码信息，裁判只能看到 `A429Payload_POT1_Validaty: bit25, 1bit, COD`。
4. 裁判 prompt 的“字内子信号明细优先于信号级公共属性”规则使模型把 Block 级合并后的 `CodedSet` 视为非权威参考值；而子信号行又没有自己的 CodedSet，模型只能得出“该位没有 1/0 映射”的结论。

#### 修复方案

均在判断 case 序列化与证据渲染层处理，不针对具体 HLR 写死，不改 `build_blocks` 与匹配：

1. `reverse_case_builder._field_coded_map(block)`：从 `profile.entries` 中收集 `is_dp_ref` 行的 `CodedSet`，按 `dp_ref_name` 归组；同一子信号出现多个不同值时才用 `/` 拼接（与 Block 级合并约定一致）。`_serialize_block` 复制 `sub_signals` 后，按 `dp_name` 把 `coded_set` 附到对应行，`block.sub_signals` 本身不被修改。
2. `semantic_judge` 与 `re_review` 的子信号行渲染增加 `CodedSet=<值>`，与既有 `OneState / ZeroState` 同列展示。
3. `reverse_judge.md` 规则 4 与 `re_review.md`“字内子信号优先”补充通用口径：子信号行自带的 `CodedSet` 是该子信号自身的编码定义，应直接用于比对其取值范围/状态断言；Block 级公共 `CodedSet` 是合并参考值，不得因公共属性是合并值而忽略子信号行自带的 `CodedSet`，也不得把拼接串整体套到单个子信号上。

#### 修改文件

1. `backend/app/v4/matching/reverse_case_builder.py`
2. `backend/app/v4/comparison/semantic_judge.py`
3. `backend/app/v4/comparison/re_review.py`
4. `backend/app/v4/prompts/reverse_judge.md`
5. `backend/app/v4/prompts/re_review.md`
6. 新增 `backend/tests/test_reverse_case_coded_set.py`

#### 验证方式

1. `python -m py_compile` 上述三个 Python 文件。
2. 用 `test-input/AMSC` 重建 Block 与 HLR 4878 的判断 case，检查序列化 `sub_signals` 的 `coded_set`。
3. 渲染该 case 的初判与复查 prompt，确认子信号行出现 `CodedSet=1=Invalid;0=Valid`。
4. 运行定向 `pytest`。
5. 实跑三家模型，确认均能引用该 CodedSet。

#### 验证结果

**已通过（本机，2026-10-26）**：

1. `COMPILE_OK`。
2. L300/L301/L302/L304/L305（各 `_1`/`_2` 共 10 个 Block）的 `A429Payload_POT1~POT5_Validaty` 子信号行均带 `coded_set=1=Invalid;0=Valid`；`SN_1` 未被误挂该值。
3. 初判 prompt 出现 `A429Payload_POT1_Validaty: bit25, 1bit, COD（CodedSet=1=Invalid;0=Valid）`（10 个 Block 各 5 个 POT）；复查 prompt 同样出现 10 行。
4. 定向测试 `test_reverse_case_coded_set + test_pipeline_checkpoints + test_reverse_label_profile + test_zip_entry_normalize + test_hlr_word_parser_adaptivity` → 43 passed。
5. HLR 4878（case `REV-0016`）实跑三家模型：deepseek inconsistent 0.72、minimax inconsistent 0.97、qwen inconsistent 0.85；三家均指出 EoICD 为 `1=Invalid;0=Valid` 而 SWHLR 把 `bit25=1` 当作有效，极性矛盾。deepseek/qwen 明确引用 `CodedSet`。
6. 匹配不受影响：`build_blocks` 未改，`reverse_matcher` 仍以 `build_blocks(eoicd_profiles)` 构建匹配用 Block；本次只改判断 case 的序列化副本。

#### 遗留问题

1. 完整反向管线尚未重跑，现有历史报告仍是修复前的结果；需重跑确认 HLR 4878 的最终报告结论。
2. 改动未提交，Issue 编号待用户回填。

---

## BUG-20261028-001：反向裁判因范围端点被拆成独立单 bit、且位偏移只认 DS 基准而误判 HLR 511

#### 状态

verified

#### 发现日期

2026-10-28

#### 关联 Issue / PR

当前本地分支（改动未提交）；Issue 编号待回填。

#### 问题现象

以 `test-input/AMSC/1028测试.docx` + `EoICD_Publisher_Table.xlsx` + `EoICD_Subscriber_Table.xlsx` 运行反向管线，`FSF21000101_HLR_511`（“其中 bit13 至 bit28 为 N2 速度的实际值”）被 deepseek / minimax / qwen 三家一致判 `inconsistent`（5★ full）。该信号的 RP 原始行为 `BitOffsetWithinMsg=13`、`ParameterSize=16`（消息内 13~28），与 HLR 完全吻合；DP 原始行为 `BitOffsetWithinDS=16`（数据集内 16~31）。同一 HLR 的 `FSF21000101_HLR_288` 属真实的 bit17/bit18 对调，应保持 `inconsistent`。

#### 复现方式

1. 用上述三个输入文件运行反向管线。
2. 查看 `FSF21000101_HLR_511` 的初判 prompt 与三家 judgment。
3. 旧 prompt 中 SWHLR 位声明出现两条：
   - `bit13至bit28 → offset=13, size=16`
   - `bit28为N2速度的实际值。 → offset=28, size=1`
4. 旧 prompt 的“位号基准”与 `[推导] 位段声明` 都把英文 `bitN` 绑定到 `BitOffsetWithinDS`，三家据此把 13~28 与 DS 的 16~31 比对后判不一致。

#### 影响范围

反向判断阶段的 SWHLR 位声明提取、初判/复查 prompt 与确定性推导注入。匹配、聚类、评分与 Block 组成均未改动。

#### 原因分析

1. **范围端点断句**：`hlr_classifier.extract_bit_fields` 的中文路径会把落在已提取范围内的单 bit 跳过，但英文路径的 `_BIT_SINGLE_RE` 没有同等保护。`bit13至bit28为…` 中的后一个 `bit28` 同时命中 `_BIT_SINGLE_RE`，被追加成 `(28,1)` 的独立断言。该断言进入裁判 prompt，minimax 还把它列为不一致理由之一。此外 `_BIT_RANGE_RE` 的分隔符集合比 `_EN_BIT_RANGE_ASSERT_RE` 窄（缺“到/～/—”），同类写法会连范围本身都丢失。
2. **位偏移基准被写死为 DS**：EoICD 对同一信号可同时给出 `BitOffsetWithinMsg`（消息内）与 `BitOffsetWithinDS`（数据集内）两套坐标；二者数值不同不是差异，接收侧也完全可能按发布侧的 DS 位偏移解析。旧 `reverse_judge.md` / `re_review.md` 只把 `BitOffsetWithinDS` 定为基准，`_append_bit_range_derivation` 也把英文 `bitN` 绑定 DS，导致模型即使看到 `BitOffsetWithinMsg=13` 也不敢采用。正确口径是：**与任一可用基准吻合即一致，与全部基准都不吻合才判不一致**，不得按发送/接收侧预先指定基准。

#### 修复方案

1. `extract_bit_fields`：英文单 bit 的三个提取器（`_BIT_SINGLE_RE` / `_BIT_ASSIGN_RE` / `_BIT_POSSESSIVE_RE`）命中位置若紧邻范围分隔符（`至/到/~/～/-/—` + 可选空白）则跳过；把 `_BIT_RANGE_RE` 的分隔符集合扩到与 `_EN_BIT_RANGE_ASSERT_RE` 一致，保证“到/～/—”写法仍能提取到完整范围。逗号后真正独立的 `bit28=1` 不受影响。
2. 裁判规则：`reverse_judge.md` 与 `re_review.md` 增加“两套位偏移基准必须同时考虑、任一吻合即一致”的通用口径，删除“英文 bitN 只与 DS 同一基准”的暗示。
3. Prompt 推导：`_append_bit_range_derivation` 改为“与任一可用基准吻合即一致”；`_build_reverse_user_prompt` 的位偏移约定说明两套基准均为 0 基、数值差本身不是差异；`_append_side_views` 新增数据驱动的“可用位偏移基准”清单，逐条列出属性名、offset、ParameterSize 推出的位段及来源侧（如 `BitOffsetWithinMsg = 13 Bits，位宽 16 bit ⇒ 13~28（来源：RP）`）。

#### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`
2. `backend/app/v4/comparison/semantic_judge.py`
3. `backend/app/v4/prompts/reverse_judge.md`
4. `backend/app/v4/prompts/re_review.md`

#### 验证方式

1. 直接调用 `extract_bit_fields` 覆盖 `至/到/～`、范围+范围内单 bit、逗号后独立断言、`bit8=0，bit9=0` 等写法。
2. 用 `1028测试.docx` 的真实 HLR_511 与已保存的 DP/RP 快照重建裁判 prompt，检查位声明、两套基准清单与推导文字。
3. 用修改后的代码在一次性容器中重跑真实反向管线（复用已解析 EoICD JSON 与 sidecar），检查 HLR_511 / HLR_288 的三家判定与最终共识。
4. 运行后端测试。

#### 验证结果

**已通过（本机，2026-10-28）**：

1. 提取检查：`bit13至bit28为N2速度的实际值` → 仅 `offset=13, size=16`（旧行为多出 `offset=28, size=1`）；`bit13到bit28`、`bit13～bit28` 同样只得到 `(13,16)`；`bit13至bit28为数据，其中bit20为符号位` 保留 `(20,1)`；`bit13至bit28为数据，bit28=1` 保留逗号后的 `(28,1)`；中文路径结果不变。
2. 重建 prompt：SWHLR 位声明只剩 `bit13至bit28 → offset=13, size=16`；每个 Block 的“可用位偏移基准”同时列出 `BitOffsetWithinDS = 16 ⇒ 16~31（来源：DP）` 与 `BitOffsetWithinMsg = 13 ⇒ 13~28（来源：RP）`；位段推导明确“任一可用基准吻合即判一致”。
3. 真实管线重跑（输出 `backend/output/v4/verify-20261028`）：
   - `REV-0002 / FSF21000101_HLR_511`：deepseek / minimax / qwen 全部 `covered`（0.72 / 0.84 / 0.90），三家均明确按 `BitOffsetWithinMsg=13` 的 13~28 吻合判定，并说明 DS 的 16~31 不同不构成差异；共识 5★ full → 已覆盖。
   - `REV-0001 / FSF21000101_HLR_288`：三家仍全部 `inconsistent`，理由仍是 EoICD 的 OVERHEAT_FAULT=17、UNDER_SPEED=18 与 SWHLR 的 bit18/bit17 对调；说明“任一基准”规则没有把真实不一致放过。
4. 测试：`pytest tests -q --ignore=<10 个既有收集错误文件>` → **302 passed / 6 failed / 1 skipped**；6 个失败均为 job cancel / orphan / `BaseException` 兜底 / artifact reuse 等既有漂移，与本次 4 个文件无关。另 10 个测试文件在本分支无法收集（引用当前 `app` 中不存在的 `app.v4.reverse.pipeline`、`app.v4.shared.parsing.hlr_parser_config` 等），属既有测试与分支代码不一致，非本次改动引入。定向 `test_reverse_side_views + test_glossary_prompt_injection + test_reverse_case_coded_set` → 16 passed。

#### 遗留问题

1. 匹配层 `reverse_matcher` 仍只用 `BitOffsetWithinDS` 计算位段重叠，本 case 的 `match_type` 仍为“待确定”（38 分）；本次按“匹配过程与匹配结果不变”的约束未改匹配。裁判已能正常判 covered，但若 SWHLR 使用 Msg 偏移且 Block 未在候选集内，仍可能出现匹配层漏召回，需另立 Issue 评估。
2. `extract_bit_value_assertions` 的英文单 bit 值断言（如 `bit13至bit28为1`）未加同样的端点保护；该路径只在凑成相邻位对时才注入推导，本例不触发，本次按最小修改未扩大范围。
3. 提示词与代码改动需**重建后端镜像**才在部署环境生效；现有历史任务的结果不会自动重算。
4. 改动未提交，Issue 编号待用户回填。

## BUG-20261020-001：SWHLR「SDI=0或1」枚举只解析首个值，兄弟 Block 被门控剔除致裁判误报

#### 状态

verified

#### 发现日期

2026-10-20

#### 关联 Issue / PR

- Issue 待补
- 关联 job：`e114c550-3ee1-4c4b-971a-ecc2cc0eb566`

#### 问题现象

反向差异报告中，SWHLR 写「SDI=0或1」时，裁判结论为「EoICD 的 SDIExpected=0，SWHLR 覆盖范围更宽」；写「SDI=2或3」时，裁判结论为「SDI=3 超出 EoICD SDIExpected=2 的契约范围」。REV-0003 / REV-0004 的 consensus 均将 SDIExpected 列为不一致属性（4 星，三家 provider 全票）。

#### 复现方式

1. 使用 job `e114c550` 的输入（`1019测试3.docx` + AMS Pub/Sub 表）重跑反向管线；
2. 查看 `reverse_matches.json`：HLR_512 / HLR_513 均只匹配 1 个 L172 Block；
3. 查看 consensus：两条 HLR 的 SDIExpected 被判不一致。

#### 影响范围

所有以行内枚举写法声明多个 SDI 值的 SWHLR 需求；单 SDI、以及用多个独立 `SDI=` 分开声明的需求不受影响。扫描 246 个历史 job（2371 条 SWHLR），仅本 job 的 HLR_512 / HLR_513 使用枚举写法。

#### 原因分析

（已定位）`_SDI_RE = SDI\s*[=为]?\s*(\d+)` 只捕获每个 `SDI` 关键字后的一个数字：

- `SDI=0或1` → `{'0'}`（「或1」前无 SDI 前缀）
- `SDI=2或3` → `{'2'}`

`_score_block` 的 SDI 维度与 `_apply_hard_gates` 的 Gate 2（SDI 矛盾门控）都使用该集合。L172 实际有 4 个 Block（EEC1A/EEC1B/EEC2A/EEC2B，SDIExpected 分别为 0/1/2/3）；HLR_512 的集合只有 `{'0'}`，Gate 2 把 SDI=1/2/3 的 Block 全部删除，裁判只收到 EEC1A。裁判的「ICD 只有 SDI=0」是对被裁剪输入的忠实判断，根因在匹配层的数据丢失，不在裁判。

#### 修复方案

新增 `extract_sdi_values()` 解析行内枚举，SDI 打分与 Gate 2 统一改用该集合；`_SDI_RE` 与 `extract_sdi()` 保持原样，避免影响 `sdi_value` 字段和其他调用方。

```python
_SDI_ENUM_RE = re.compile(
    r"SDI\s*[=为]?\s*(\d+(?:\s*(?:或|、|/|和|及|,|，)\s*\d+)*)",
    re.IGNORECASE,
)

def extract_sdi_values(text: str) -> set[str]:
    values: set[str] = set()
    for m in _SDI_ENUM_RE.finditer(text):
        values.update(re.findall(r"\d+", m.group(1)))
    return values
```

#### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`（新增 `_SDI_ENUM_RE` / `extract_sdi_values`）
2. `backend/app/v4/matching/reverse_matcher.py`（两处 `hlr_sdis` 改用新函数，移除 `_SDI_RE` 导入）

#### 验证方式

1. 单测断言：`SDI=0或1` → `{'0','1'}`；`SDI=1` → `{'1'}`；多处独立 `SDI=1 … SDI=2` → `{'1','2'}`；无 SDI → 空集。
2. 历史回归：246 个 job、2371 条 SWHLR，比较新旧提取集合。
3. job `e114c550` 匹配复算：比较新旧 `matched_profile_keys`。
4. Case/prompt 复算：确认 HLR_512 的裁判输入包含 EEC1A+EEC1B，HLR_513 包含 EEC2A+EEC2B。

#### 验证结果

**已通过（本机，2026-10-20）**：

1. 单测断言全部通过；`extract_sdi('SDI=0或1')` 仍返回 `'0'`（旧字段语义不变）。
2. 2371 条历史 SWHLR 中仅 `FSF21000101_HLR_512` / `_513` 两条集合变化，其余 0 差异。
3. 全量匹配复算：仅 HLR_512 / HLR_513 的 `matched_profile_keys` 变化（分别变为 EEC1A+EEC1B、EEC2A+EEC2B），其余 6 条逐条相同。
4. 裁判 user prompt 复算：两条 case 均包含两个 SDI 变体 Block。
5. **尚未调用真实模型复验最终裁判结论**；BitOffset（DS/Msg 混用）误报未在本次修复范围内。

#### 遗留问题

1. 需重建后端镜像才在服务器生效。
2. 真实模型端到端结论待复验。
3. BitOffsetWithinDS / BitOffsetWithinMsg 的接收侧基准问题另案处理。

---

## BUG-20261029-001：环控内部通道需求被按 Label 命中 Pub/Sub Block，裁判误报不一致

#### 状态

verified（匹配层已复验；真实模型端到端待复验）

#### 发现日期

2026-10-29

#### 关联 Issue / PR

- Issue 待补（本地分支 `issue-xxx-internal-channel-false-alarm-release`）
- 关联 job：`0a724eaa-39f0-4065-88e6-3118d72a6544`
- 关联文档：`issues_file/plan-内部通道需求无匹配标注-2026-10-28.md`

#### 问题现象

环控（AMS）SWHLR 中 HLR_915 / HLR_916 / HLR_923 / HLR_926 描述“从邻通道、对侧通道、对邻通道A429接收数据中解析 Lxx”。这类需求是两型 AMSC 控制器之间的内部数据通路，不在 EoICD Pub/Sub 表中，但 HLR 里的 Label 编号恰好能命中 EoICD 中的某个 Block。匹配层据此给出 `已匹配` / `待确定` 并送裁判，裁判看到信号名、偏移量、SDI 等完全对不上，判为不一致或需确认，形成误报。

#### 影响范围

仅 AMS profile 的“三通道内部数据”写法；两通道/单通道描述、无数据路径动词的引用、以及 FGMC/HSCU/RPDU/FSECU profile 均不受影响。39 条环控文档中 21 条内部需求命中、18 条外部需求 0 误报；57 个历史 AMS job 去重 111 条需求中旧规则 5 条命中、新规则同样 5 条。

#### 原因分析

（已定位）匹配层没有“内部接口”概念，`match_reverse` 对所有 HLR 一律按 Label 前缀粗筛 + 6 维评分找 Block。内部通道需求的 Label 编号与 Pub/Sub 中的块编号同域，粗筛必然命中，评分维度（Label 相同、信号关键词部分重叠）又能过阈值，于是产生“看似匹配、内容全错”的结果。

#### 修复方案

在匹配层（不改提示词）加入 R_norm3 前置判断：

1. `MatcherEnhancementConfig` 新增 5 个内部通道字段（默认关闭），仅 AMS `config.yaml` 启用；
2. 新增 `internal_channel.py`：同句至少 3 个不同通道词（邻通道/对侧通道/对邻通道，支持 `邻、对侧、对邻通道` 简写展开与 `以及/或者/和/及/与/或` 分隔）+ 数据路径动词（`A429 接收/发送/解析/写入`）即命中；
3. `match_reverse` 在 Label 分支前插入该判断，命中直接输出 `match_type=无匹配` + `match_evidence.internal_channel=true` + `[内部接口]` summary，不进入 Block 评分与裁判；
4. `stats` 增加 `hlr_内部接口` 子计数，`_merge_reverse_match_outputs` 同步；trace fallback 排除内部条目。

#### 修改文件

1. `backend/app/v4/matching/internal_channel.py`（新增）
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/profiles/base.py`
4. `backend/app/v4/profiles/ams/config.yaml`
5. `backend/app/v4/pipeline.py`

#### 验证方式

1. 5 个 profile 加载与配置校验（词表不足 / 非法正则 / 空数据路径正则抛 `ProfileLoadError`）。
2. 39 条环控文档 ground-truth 对比；57 个历史 AMS job 去重需求扫描。
3. job `0a724eaa` 匹配层复跑，逐条对比 `reverse_matches.json`。
4. mock 反向全流程（`USE_MOCK_LLM=1`）检查 stats、case 数与 4 份 Word。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 39 条文档：21 条内部全部命中、18 条外部 0 误报；5 个 profile 仅 AMS 启用。
2. job `0a724eaa`：915/916/923/926 → `无匹配` + `internal_channel=true`；其余 4 条逐字段不变；`hlr_已匹配/待确定/无匹配` 4/4/0 → 3/1/4，`eoicd_blocks_matched/unmatched` 22/1606 → 10/1618，`hlr_内部接口=4`。
3. mock 全流程：裁判 case 8→4，4 份 Word 均出现 `[内部接口]` 文案。
4. 历史 AMS 语料：新旧规则命中集合一致（5 条），无新增/丢失。
5. **尚未执行**：真实模型端到端复跑、39 条文档 mock 全流程（mock 标注恒为空标签）、2371 条历史 SWHLR 回归、trace fallback 运行时路径（当前 job 无 trace_dir，仅代码审查）。

#### 遗留问题

1. 报告层“关键发现”汇总句未加内部接口说明（按“只改匹配层”范围未实施）。
2. 告警语境不再排除；若后续出现“三通道均故障发送告警”类外部需求，需重新评估 `internal_channel_exclude_pattern`。
3. 需重建后端镜像才在服务器生效。

---

## BUG-20261029-002：HLR Word 文档第一张需求表被扫描起点跳过

#### 状态

verified

#### 发现日期

2026-10-29

#### 关联 Issue / PR

- Issue 待补（本地分支 `issue-xxx-internal-channel-false-alarm-release`）
- 关联 job：`6f72537b-f09c-4852-897f-73ecc34c31d2`、`ae916d09-4f64-4793-b078-5246448388db`

#### 问题现象

部分测试文档第一张表就是需求表。解析后该表需求没有进入 `hlr_requirements.json`，也没有 parse warning，后续标注、匹配、报告均缺少这条需求。

实测两份 AMS 文档：

- `1029测试1.docx`：输出 4 条，缺少表 0 的 `FSF21000101_HLR_2939`；
- `环控控制器控制软件待确认需求.docx`：输出 23 条，缺少表 0 的 `FSF21000101_HLR_288`。

#### 影响范围

仅 `after_glossary` 模式且扫描起点大于 0 的 profile（AMS `glossary_table_index=0`、FGMC `glossary_table_index=1`）。HSCU 使用 `all_tables`（`start=0`）不受影响；RPDU 走 xlsx 解析器，不经过 `HLRWordParser`。

#### 原因分析

（已定位）`parse()` 的需求表扫描起点为 `glossary_idx + 1` 或 `glossary_table_index + 1`，只遍历 `range(start, len(tables))`。虽然 `requirement_indices` 已在全文范围识别需求表（用于避免术语表误判），但表 0 从未进入提取循环。AMS 未定位到术语表时 `start=1`，FGMC 为 `start=2`，因此表 0（以及 FGMC 的表 1）被静默跳过；AMS/FGMC 未开启 `register_skipped`，不会产生告警。

#### 修复方案

方案 B（仅纳入表 0）：在 `after_glossary` 模式下，若表 0 已在 `requirement_indices` 中且列 0 同时存在 `id` 与 `content` 两个行头，则把索引 0 追加到扫描序列最前。其余前置表、`all_tables` 路径、既有 `id_pattern`/空 ID/`_extract_requirement` 门控均不变。双行头判断用于排除首行为列头的汇总表。

#### 修改文件

1. `backend/app/v4/parsers/hlr_word_parser.py`（新增 `_has_requirement_fields` + 扫描序列追加表 0）
2. `backend/app/v4/profiles/base.py`（`RequirementScanConfig` docstring 补充表 0 例外）

#### 验证方式

1. 修改前后对 27 份历史反向 docx 做解析快照，逐份比较需求 ID、正文 SHA、术语/缩略语数量、告警类型。
2. 目标两份文档比较需求条数与首条 ID。
3. HSCU 文档随全量快照比较。
4. `1029测试1.docx` 执行 `USE_MOCK_LLM=1` 反向全流程。
5. `py -m py_compile`。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 27 份文档中仅目标 2 份变化，其余 25 份（含 4 份 HSCU）逐字段一致。
2. `1029测试1.docx` 4→5 条，新增 `HLR_2939` 排首位；`环控控制器控制软件待确认需求.docx` 23→24 条，新增 `HLR_288` 排首位；原有需求顺序、正文哈希、术语/缩略语、告警类型均不变。
3. mock 全流程通过：5 条需求进入标注/匹配，4 份 Word 正常生成。
4. **尚未执行**：真实模型端到端复跑。

#### 遗留问题

1. 表 1～扫描起点之间的前置需求表仍保持原行为；当前语料未出现该形态。
2. `parse-hlr` CLI 缺少 profile 参数（`TypeError`），与本次无关，另行处理。
3. 需重建后端镜像才在服务器生效。

---

## BUG-20261029-003：零 Block 的“待确定”被当作有证据结果送入 AI 裁判

#### 状态

verified（匹配层差分 + mock 全流程已复验；真实模型端到端待复验）

#### 发现日期

2026-10-29

#### 关联 Issue / PR

- Issue 待补（本地分支 `issue-xxx-internal-channel-false-alarm-release`）
- 关联 job：`8569002a-6947-4419-a929-7af3ced706a4`（当前复现）
- 历史同型 job：`0d4c8720-2e90-49cb-a103-d7e6666bb059`、`75ac77de-0c9d-46cb-b8ba-2912a413d75d`、`a93e900e-39d6-4d98-ba3b-e86fbe028f63`、`5a46f028-235b-4d78-9ac8-aa8da8fb8957`

#### 问题现象

`FSF21000101_HLR_2939` 预期为无匹配：EoICD 中只有 `L20/AFT_CED_U1`（方向接收、`signal_name=0`），没有 HLR 描述的 `FWD_CAR_TS` 温度/有效性信号。但 `reverse_matches.json` 输出 `待确定`、`matched_profile_keys` 为空，随后 `build_reverse_cases` 仍把该条送入 AI 裁判，裁判只能看到 0 个 Block。

#### 影响范围

仅 A429显式路径、Label 前缀命中但硬门控剔除全部候选的 HLR。历史上 225 个 job 输出中 530 条 `待确定` 里 21 条为 0 Block；其中 HSCU `FSF29005501_HLR_023194` 在当前 HEAD 上已因代码漂移不再重现，实际新旧代码差分为 20 条（9 个不同 HLR）。仍有 Block 的 509 条 `待确定` 与 1183 条 `已匹配` 不受影响。

#### 原因分析

（已定位）`match_reverse` 的 A429显式兜底分支在 Path1 无候选时，会重评分全部 Label 块并执行硬门控，但旧代码用 `has_label_in_eoicd` 决定类型：只要 Label 在 EoICD 中出现过就输出 `待确定`，不检查硬门控后 `scored` 是否为空。`HLR_2939` 的唯一候选因方向矛盾被 Gate 1 剔除，`scored` 已为空，`match_type` 仍为 `待确定`；`build_reverse_cases` 的过滤条件为 `match_type in ("已匹配", "待确定")`，因此 0 Block 结果进入裁判。

#### 修复方案

以硬门控后的候选集合为准，而不是 Label 是否存在：

```python
match_type = "待确定" if scored else "无匹配"
```

兜底分支的全量重评分、硬门控、排序与 Top-K 逻辑不变；Block 选择与证据内容不变。

#### 修改文件

1. `backend/app/v4/matching/reverse_matcher.py`

#### 验证方式

1. HEAD 匹配器与工作区匹配器在同一解析输入上差分（6 个含零 Block 待确定的历史 job，覆盖 AMS/HSCU）。
2. 当前 job `8569002a` 全量 8 条 HLR 逐字段对比。
3. 四 profile 回归：AMS `ae916d09`、HSCU `cb2110b2`、FGMC `d619f867`、RPDU `cbe23e48`。
4. `1029测试1.docx` 执行 `USE_MOCK_LLM=1` 反向全流程，检查 stats、裁判 case、Word 产物。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 6 个 job 差分：仅 20 条 `待确定`（0 Block）→ `无匹配`（0 Block），`matched_profile_keys` 全部一致；`hlr_已匹配`、`eoicd_blocks_matched/unmatched` 不变。第 21 条 HSCU `HLR_023194` 在 HEAD 上已不重现（新旧代码均为 0 条待确定），属于历史代码漂移。
2. 当前 job：仅 `HLR_2939` 变化（`待确定` 0 Block → `无匹配` 0 Block），其余 7 条逐字段不变；stats `待确定 3 → 2`、`无匹配 2 → 3`，`eoicd_blocks_matched` 27 不变。
3. 四 profile：AMS 23 / HSCU 10 / FGMC 7 条 0 差异；RPDU 11 条匹配类型不变（Block 数差异来自历史 trace 模式基线，非本改动）。
4. mock 全流程：8 条 HLR，stats `已匹配 3 / 待确定 2 / 无匹配 3 / 内部接口 2`；裁判 case 5 条，`HLR_2939` 进入 NOMATCH；4 份 Word 与 Excel 正常生成。
5. **尚未执行**：真实模型端到端复跑。

#### 遗留问题

1. `comparison/report_generator.py` 的“关键发现”仍写“N 条SWHLR未进入AI裁判: x条待确定, y条无匹配”，其中 `待确定` 实际会进入裁判，且与“判定分布”重复统计；经确认该字段只写入 `reverse_report.json` 并打印到任务日志，不进入 4 份 Word，暂不修改。
2. 历史已落盘结果不回溯；续跑/重跑才应用新类型。
3. 需重建后端镜像才在服务器生效。

---

## BUG-20261109-001：内部通道“两通道 + 收到”源选择写法未被识别，误入 AI 裁判

#### 状态

verified（规则级 + 完整匹配差分 + mock 全流程已复验；真实模型端到端待复验）

#### 发现日期

2026-11-09

#### 关联 Issue / PR

- Issue 待补（本地分支 `issue-xxx-internal-interface-for-AMSC`）
- 关联文档：`input_doc_file/HLR故障注入版本/1103测试1.docx`
- 关联需求：`FSF21000101_HLR_5113`

#### 问题现象

`FSF21000101_HLR_5113` 描述“从对侧通道和对邻通道收到的 LABEL37 有效标志…进行源选择”，属于 AMS 两型控制器之间的内部通道数据。匹配层未识别为内部接口，按 `A429显式` 带 1 个错误候选 Block（`L37/BAS_BLEED_PRESSURE_REF_psig`）以 `待确定` 进入 AI 裁判。

#### 影响范围

仅 AMS profile 的“同句 2 个通道词 + `收到`”源选择写法。历史 200 个 AMS job / 137 条去重需求中无此写法，规则调整后命中集合与旧规则完全一致（6 条），5 条非内部需求（HLR_2939/680/4443/14466/14470）均未被误判。

#### 原因分析

（已定位）现有 R_norm 规则要求同一子句至少 3 个不同通道词，且数据路径动词只有 `接收/发送/解析/写入`。HLR_5113 只有 `对侧通道` + `对邻通道` 两个词，动词为 `收到`，两个条件都不满足；前两个子句各只有 1 个通道词，只有第（3）子句同时出现两个通道词，因此整条需求漏判。

#### 修复方案

按方案 A 做配置级最小改动，不改匹配逻辑：

1. AMS `internal_channel_min_terms` 由 3 调整为 2；
2. AMS `internal_channel_data_path_pattern` 增加 `收到`；
3. 保持逐子句判定，不按整条需求统计通道词，避免 HLR_4443 这类“通道词分散在不同表格行”的外部需求误报。

#### 修改文件

1. `backend/app/v4/profiles/ams/config.yaml`
2. `backend/app/v4/matching/internal_channel.py`（仅注释/文档）
3. `backend/app/v4/profiles/base.py`（仅注释/文档）
4. `backend/app/v4/matching/reverse_matcher.py`（仅注释）

#### 验证方式

1. 规则级：1103 文档 5 条需求 + 历史 11 条含通道词样本（6 条内部、5 条非内部）。
2. 完整匹配：旧/新 AMS 配置在 1103 文档 + 3 条历史样本上逐条差分。
3. 历史语料：200 个 AMS job、137 条去重需求，对比新旧命中集合。
4. mock 全流程：`USE_MOCK_LLM=1 reverse-analyze`，检查 `reverse_matches.json`、stats 与 4 份 Word。

#### 验证结果

**已通过（本机，2026-11-09）**：

1. 规则级：1103 文档仅 `HLR_5113` 由 false→true，其余 4 条不变；6 条历史内部需求仍为 true，5 条非内部需求仍为 false。
2. 完整匹配差分：仅 `HLR_5113` 由 `待确定/1 Block` 变为 `无匹配/0 Block/[内部接口]`；其余 4 条 1103 需求与 HLR_2939/4443/915 逐字段不变。
3. 历史语料：新旧命中集合均为 6 条且 ID 完全一致，新增/丢失均为 0。
4. mock 全流程：5 条 HLR，stats `已匹配 0 / 待确定 4 / 无匹配 1 / 内部接口 1`；`HLR_5113` 为 `match_type=无匹配`、`internal_channel=true`、0 Block；4 份 Word 均正常生成并显示 `[内部接口]`。
5. **尚未执行**：真实模型端到端复跑。

#### 遗留问题

1. 方案 A 的残余误报面：若外部需求把两个通道名写在同一子句并带接收/发送动词，可能被判为内部接口；历史 137 条未出现，暂不启用 `internal_channel_exclude_pattern` 兜底。
2. 历史已落盘结果不回溯；续跑/重跑才应用新规则。
3. 需重建后端镜像才在服务器生效。

### BUG-20261113-001：管理员顶栏导航与右上角用户区文字重叠

#### 状态

verified

#### 发现日期

2026-11-13

#### 关联 Issue / PR

- 无（审计管理员功能 UI 复核时发现）

#### 问题现象

管理员登录后，顶栏导航右侧（「用户管理」等）与右上角「用户名 / 退出」文字重叠；Windows 125% / 150% 缩放下明显。

#### 复现方式

1. 使用系统管理员账号登录。
2. 将浏览器视口宽度调整到 1280–1536（或使用 1920 屏幕 + 125% / 150% 缩放）。
3. 观察顶栏中右侧导航与右上角用户区。

#### 影响范围

全局顶栏布局（`frontend/src/App.tsx`、`frontend/src/index.css`），不影响接口与业务功能。

#### 原因分析

`.header__nav` 采用绝对定位居中，不占 flex 布局空间；审计功能新增第 6 个导航项与顶栏角色徽标后右侧区域变宽，原有 1100px 换行阈值不足。无头 Chrome 加载真实 CSS 实测（含角色徽标）：管理员在 1366 宽时导航右边缘 965px、用户区左边缘 877px，重叠 88px；1440 重叠 51px；业务用户在 1280 重叠 37px。

#### 修复方案

1. 移除顶栏角色徽标（按用户要求只显示用户名，不再显示「系统管理员」等角色文字）。
2. 管理员 header 增加 `header--wide-nav` 类，`@media (max-width: 1400px)` 时导航换到独立一行居中。
3. 通用换行阈值保持 1100px（移除徽标后业务用户 1200px 起单行不重叠）。

#### 修改文件

1. `frontend/src/App.tsx`
2. `frontend/src/index.css`

#### 验证方式

1. `cd frontend && npm run build`。
2. 无头 Chrome 加载真实 `index.css`，在 1100 / 1200 / 1280 / 1366 / 1400 / 1440 / 1536 / 1600 / 1920 下测量导航与用户区边界。
3. `docker compose build frontend && docker compose up -d frontend`，确认容器内源码包含新规则。

#### 验证结果

1. `npm run build` 通过（仅既有 chunk 体积提示）。
2. 管理员：≤1400 时导航换行，1440–1920 单行，均无重叠（1440 时导航与用户区间距 36px）。
3. 业务用户：1200 起单行且无重叠；≤1100 时导航换行（既有响应式行为）。
4. 顶栏只显示用户名，角色徽标与对应 CSS 已移除。
5. 前端容器重建完成，页面源码已包含新规则。
6. 浏览器内人工视觉检查**尚未执行**。

#### 遗留问题

1. 后续继续增加导航项或加宽右侧用户区时可能再次重叠，需同步调整 `1400px` 阈值。
2. 用户名超过约 15 个字符时，1440–1536 宽度下可能重新接近重叠；当前账号名较短，未做额外处理。

## BUG-20261123-001：Qwen / MiniMax 关闭思考在内网自建模型服务上不生效

#### 状态

fixed（本地请求体探针 + 正向自测通过；真实内网网关行为尚未验证）

#### 发现日期

2026-11-23

#### 关联 Issue / PR

- Issue 待补（本地分支 `issue-185-186-outputs-handle`）
- 关联能力：模型设置页思考模式开关（反向 + 正向）

#### 问题现象

设置页关闭 Qwen / MiniMax 思考后，内网模型服务仍按开启思考运行（依据：请求字段与服务端协议不匹配；真实网关表现待探针确认）。

#### 复现方式

1. 部署 `.env` 指向 `QWEN_BASE_URL=http://dtagtcore.jz.ai`、`QWEN_MODEL=qwen35-397b-int8`；
2. 设置页关闭 Qwen 思考并保存；
3. 跑反向任务，观察 qwen 裁判耗时 / 响应 reasoning token 未明显下降。

#### 影响范围

反向 Qwen / MiniMax 裁判的思考开关；正向 Qwen / MiniMax judge、聚类映射、名称判定、术语翻译、属性比对与 Step5/5.5 仲裁的思考开关。DeepSeek 字段不在本次改动内。

#### 原因分析

（已定位）调用链本身完整：`runtime_settings` 写入 `QWEN_THINKING`，`factory.get_llm()` 将 `thinking=thinking_enabled("qwen")` 传入 `QwenClient`，关闭时 payload 带顶层 `enable_thinking: false`。但该字段是 DashScope 兼容接口的协议；生产指向的 `dtagtcore.jz.ai` 是自建 OpenAI 兼容服务（模型名 `qwen35-397b-int8`，vLLM / SGLang 一类）。这类服务由服务端渲染 chat template，思考开关只从 `chat_template_kwargs` 读取，顶层 `enable_thinking` 被静默忽略，因此关闭无效。正向 3 个 `thinking_payload()` helper 同样只返回顶层字段，问题一致。

#### 修复方案

关闭时双字段同时发送：保留顶层 `enable_thinking: false`（DashScope），追加 `chat_template_kwargs: {"enable_thinking": false}`（自建 vLLM / SGLang）。开启 / 未知 provider / mock 仍返回空字典，请求体不变；DeepSeek 分支不动。

#### 修改文件

1. `backend/app/v4/llm/qwen_client.py`
2. `backend/app/v4/llm/minimax_client.py`
3. `backend/forward/EoICD-HLR正向匹配与属性比对_支持追溯/shared/utils.py`
4. `backend/forward/multi_judge协同/multi_judge_arbitrator.py`
5. `backend/forward/HLR需求聚类/hlr_cluster_tool/ai_client.py`
6. `backend/forward/tests/test_thinking_toggle.py`

#### 验证方式

1. 反向探针 `python backend/tests/verify_thinking_payload.py`（mock HTTP，断言开启 / 关闭两态的完整请求体）；
2. 正向 `python tests/run_all.py`（7 个测试模块 + 3 个生产文件自测）；
3. 服务器 / 容器内对真实网关发 A/B/C 三组请求，比较 `reasoning_content` 与 `usage.completion_tokens_details.reasoning_tokens`（A 不加字段、B 仅顶层、C 仅 `chat_template_kwargs`）。

#### 验证结果

**部分通过（本机，2026-11-23）**：

1. 反向探针：关闭时 qwen / minimax 均带两个字段，开启时均不带；通过。
2. 正向自测：`[OK] 所有自测通过`；通过。
3. DashScope 公网实测（`python backend/tests/probe_qwen_thinking_live.py qwen`，模型 `qwen3.6-35b-a3b`）：
   - A 不加字段：`reasoning_content` 4160 字符 / 1347 reasoning tokens / 12.8s；
   - B 仅顶层、C 仅 `chat_template_kwargs`、D 两者都加：reasoning 均为 0 / 2.3~3.2s；
   - 修复后的 `QwenClient`（`QWEN_THINKING=0`）实跑：reasoning 0 / 2.5s，说明关闭字段确实发出并被服务端接受。
4. **反向 MiniMax 实测不通过（模型限制）**：本地 `.env` 的 `MINIMAX_BASE_URL` 指向 DashScope、模型 `MiniMax-M2.5`，该模型返回 `400 InvalidParameter: The value of the enable_thinking parameter is restricted to True`；旧实现（仅顶层字段）同样 400，本次双字段改动未引入该错误，但该模型无法关闭思考。
5. **尚未验证**：本机访问 `dtagtcore.jz.ai` 的公网 DNS 已解析为域名停放页（HTTP 200 但内容为 "domain for sale"），不是内网网关；SSH 到 `106.14.182.88` 超时。真实网关仍需在服务器 / 容器内（或接入内网 DNS 后）执行第 3 项探针。

#### 遗留问题

1. 真实内网网关是否接受 `chat_template_kwargs`、以及自建 vLLM / SGLang 是否忽略顶层字段，需在服务器 / 容器内用同一 A/B/C/D 探针确认；
2. 生产 minimax / deepseek 两个槽位实际都指向同一网关上的 `DeepSeek-V4-Flash-0731-INT8`，自建 DeepSeek 的开关字段可能是 `chat_template_kwargs: {"thinking": false}`，本次未改，需单独评估；
3. DashScope 上的 `MiniMax-M2.5` 明确禁止 `enable_thinking=false`，若本地 / 某部署仍以该模型作 MiniMax 槽位，关闭思考会 400；需决定是忽略该配置错误、前端提示，还是按模型能力裁剪字段；
4. 需重建后端镜像才在服务器生效。

## BUG-20261126-001：流式请求体缺少 `stream: true`，真实调用拿不到任何 SSE 内容

#### 状态

已修复（本机公网实测通过；改动未提交）。

#### 发现日期

2026-11-26。

#### 关联 Issue / PR

无独立 Issue；属于分支 `issue-xxx-timeout-mechanism-fixed` 的流式改造（`LLM_STREAM=1` 启用后暴露）。

#### 问题现象

本地 `.env` 设 `LLM_STREAM=1` 后，经应用调用链（`factory.get_llm` → `chat_with_retry` → `_stream`）请求 qwen / deepseek / minimax，全部返回 `streamed=True`，但 `content`、`reasoning_content`、`usage` 均为空、`finish_reason` 为空串，且不抛异常；耗时与模型生成时长相当（1.6s~24s）。

#### 复现方式

1. `cd backend && python tests/live_streaming_smoke.py`（真实 key、公网 DashScope / DeepSeek）→ 修复前 3 项 FAIL，均为 `streamed=True finish='' content=0ch reasoning=0ch usage=False`。
2. `python tests/debug_stream_raw.py qwen` 抓请求 / 响应：首个请求带 `stream_options` 返回 **HTTP 400**；`_stream` 去参重试后返回 **HTTP 200 且 `Content-Type: application/json`**（不是 `text/event-stream`）。

#### 影响范围

所有 `LLM_STREAM=1` 的真实调用；本地假服务器测试（`verify_streaming_e2e` 等）全部通过，因为假服务器不看请求体、恒返回 SSE，缺陷未被覆盖。

#### 原因分析

`chat_completion` 只把 `stream` 用作 `requests.post(stream=True)` 的传输层开关，**未在 JSON 请求体写入 `"stream": true`**。OpenAI 兼容网关按请求体字段决定是否返回 SSE，于是返回普通 JSON；`_stream` 把整段 JSON 当作非 `data:` 行丢弃，返回空的 `ChatResponse`，不报错也不触发重试。

#### 修复方案

1. `chat_completion` 流式分支在 body 中显式设置 `body["stream"] = True`（`stream_options` 逻辑不变）。
2. `verify_client_streaming.py` 增加第 8 组断言：流式请求体必须含 `stream=True`、`stream_options={"include_usage": True}`，且 SSE 行能解析出 content / finish_reason。

#### 修改文件

1. `backend/app/v4/llm/streaming.py`
2. `backend/tests/verify_client_streaming.py`

#### 验证方式

1. 先 RED：`python tests/verify_client_streaming.py` → `[FAIL] stream body flag: got=None want=True`。
2. 修复后 GREEN：同命令 → `ALL PASS`。
3. 全量回归：`backend/tests/` 下 11 个验证脚本逐个执行。
4. 公网真实链路：`python tests/live_streaming_smoke.py`（qwen / deepseek / minimax，thinking 开与关）。
5. 网关流式探针：`python tests/probe_streaming_live.py --providers qwen,minimax,deepseek`。

#### 验证结果

1. 单测 RED → GREEN（修复前 `stream body flag` 失败，修复后 `ALL PASS`）。
2. 11 个脚本全部 OK（2026-11-26）。
3. 真实链路 smoke 4/4 PASS（2026-11-26，公网 DashScope / DeepSeek）：
   - qwen（thinking on）：`streamed=True`，content 7 字符 / reasoning 680 字符 / usage 完整，15.9s；
   - deepseek（thinking on）：`streamed=True`，1.0s；
   - minimax = qwen3.8-flash（thinking on，短问答）：`streamed=True`，12.7s；
   - minimax（thinking off）：`streamed=True`，39.0s。
4. 探针：qwen、deepseek（thinking off）、minimax（thinking off）均 `STREAMING_OK`（增量多 chunk、usage 完整）；minimax 长 prompt + thinking on 曾出现 180s 无任何 SSE 数据（服务端沉默，与本缺陷无关）。

#### 遗留问题

1. 改动未提交（按用户要求不擅自 commit）。
2. 内网网关（`dtagtcore.jz.ai`）的流式探测仍未执行，本机无内网连接条件；`LLM_STREAM` 是否允许在内网开启仍需该探测结论。
3. qwen3.8-flash 在长 prompt + thinking on 时首包可能超过 60s 读超时；若线上继续使用该模型，需评估关闭思考或调大 `LLM_STREAM_READ_TIMEOUT`。
4. 本地假服务器测试不会校验请求体 `stream` 字段，后续改流式传输层时需保留第 8 组单测断言。

## BUG-20261126-002：网关忽略 `stream: true` 时静默返回空结果

#### 状态

已修复（本机模拟 + 公网实测通过；改动未提交）。

#### 发现日期

2026-11-26。

#### 关联 Issue / PR

无独立 Issue；由用户对「内网关闭思考未实际生效」的同类担忧触发专项检查。

#### 问题现象

若 OpenAI 兼容网关忽略请求体 `stream: true`、以 HTTP 200 + `Content-Type: application/json` 返回普通 completion，`_stream` 只按 SSE 解析（`data:` 行），整段 JSON 被丢弃，返回 `streamed=true` 但 content / reasoning / finish_reason / usage 全空的 `ChatResponse`；不报错、不重试、不熔断。

#### 复现方式

`cd backend && python tests/check_stream_ignored.py`（本地 HTTP 服务模拟「忽略 stream 的网关」）→ 修复前输出 `SILENT_EMPTY=True`、`content=''`。

#### 影响范围

所有启用 `LLM_STREAM=1` 且部署到非标准 / 自建网关的环境；公网 DashScope / DeepSeek 不受影响。与 BUG-20261126-001 同属「字段未生效但静默成功」类缺陷。

#### 原因分析

`_stream` 假定 200 响应必为 SSE，未检查 `Content-Type`，也未处理普通 completion JSON。

#### 修复方案

1. `_stream` 在状态码与预算检查后检查响应 `Content-Type`：存在且不含 `text/event-stream` 时，读取 body → `json.loads` → 复用新增的 `_completion_from_json` 解析，返回 `streamed=False`，并向 stderr 打印 `[provider] WARNING: gateway ignored stream=true ... falling back to non-stream parse`。
2. 非 JSON body → `StreamInterrupted(..., "BAD_OUTPUT")`，不再静默。
3. `_non_stream` 改用同一 `_completion_from_json`，避免两份解析逻辑漂移。

#### 修改文件

1. `backend/app/v4/llm/streaming.py`
2. `backend/tests/verify_client_streaming.py`（新增第 9 组，先 RED 后 GREEN）

#### 验证方式

1. `python tests/verify_client_streaming.py`
2. `python tests/check_stream_ignored.py`
3. `backend/tests/` 下 11 个验证脚本全量复跑
4. `python tests/live_streaming_smoke.py`（公网真实链路）

#### 验证结果

1. 第 9 组 RED（6 项失败：content 空、streamed=True、无 WARNING）→ 修复后 GREEN。
2. `check_stream_ignored.py`：`streamed=False`、`content='normal completion'`、`SILENT_EMPTY=False`，并打印 WARNING。
3. 11 个脚本全部 OK（2026-11-26）。
4. 公网 smoke 4/4 PASS：qwen 13.5s、deepseek 1.2s、minimax（thinking on）11.3s、minimax（thinking off）10.9s，均 `streamed=True`。

#### 遗留问题

1. 内网网关是否真的忽略 `stream` 仍需 `probe_streaming_live.py` 实测；若 `verdict=STREAMING_OK`，回退路径不会触发。
2. 回退只覆盖「200 + 非 SSE JSON」；若网关返回空 body 或其他格式，将以 `BAD_OUTPUT` 失败（可见，不再静默）。
3. 改动未提交。

## BUG-20261126-003：`LLM_STREAM_READ_TIMEOUT` 未接线，流式实际读超时仍是 `LLM_TIMEOUT`

#### 状态

已修复（本地验证通过；改动未提交）。

#### 发现日期

2026-11-26。

#### 关联 Issue / PR

无独立 Issue；由用户要求核查「stream 配置是否也会像 thinking 开关一样静默不生效」时发现。

#### 问题现象

`backend/.env` 配置 `LLM_STREAM_READ_TIMEOUT=60`，但流式请求实际传给 `requests.post` 的 read timeout 是 `LLM_TIMEOUT`（当前 120s）。`LLM_STREAM_READ_TIMEOUT`、`factory.llm_stream_read_timeout_seconds()` 与 `DegradationConfig.stream_read_timeout` 均只被读取、无任何消费点，修改该 env 不产生任何行为变化。

#### 复现方式

`cd backend && python tests/check_stream_timeout_wiring.py`（monkeypatch `requests.post` 抓取 timeout 参数）→ 修复前：

```text
stream=True  timeout(connect,read)=(5.0, 120.0)
stream=False timeout(connect,read)=(5.0, 120.0)
env LLM_TIMEOUT='120'
env LLM_STREAM_READ_TIMEOUT='60'
```

#### 影响范围

所有 `LLM_STREAM=1` 的部署；非流式不受影响。慢模型首包 / 块间静默需等 120s 才判 `TIMEOUT`（配置预期 60s），单次慢响应对 case 预算的占用翻倍；`tests/live_streaming_smoke.py` 中设置的 `LLM_STREAM_READ_TIMEOUT=15` 同样未生效。

#### 原因分析

`chat_with_retry` 把调用方传入的 `timeout`（客户端默认取 `llm_timeout_seconds()`，即 `LLM_TIMEOUT`）同时赋给流式与非流式的 `read_timeout`；流式专属配置 helper 没有被调用。

#### 修复方案

1. `chat_with_retry` 流式分支改用 `llm_stream_read_timeout_seconds()`（默认 60s）作为基准读超时；非流式继续使用调用方 `timeout`。
2. 流式截断重试保持该超时不变；非流式放大逻辑不变。
3. `verify_client_streaming.py` 新增第 10 组断言：流式读超时来自 env、流式截断保持 env 值、非流式不受该 env 影响、非法值回落 60。

#### 修改文件

1. `backend/app/v4/llm/streaming.py`
2. `backend/tests/verify_client_streaming.py`

#### 验证方式

1. 先 RED：`python tests/verify_client_streaming.py` → 第 10 组 3 项失败（got=120 want=45/60）。
2. 修复后 GREEN：同命令 → `ALL PASS`。
3. 非流式回归：`python tests/verify_llm_timeout_env.py` → `ALL PASS`。
4. 接线证明：`python tests/check_stream_timeout_wiring.py` → `stream=True (5.0, 60.0)`、`stream=False (5.0, 120.0)`。
5. 相关脚本回归：`check_stream_ignored.py`、`verify_thinking_payload.py` → OK。

#### 验证结果

1. RED → GREEN（2026-11-26，本地）。
2. `verify_llm_timeout_env.py` 全 PASS，非流式仍为 120 / 240 及截断翻倍。
3. 接线输出：流式 60s、非流式 120s，与 `.env` 一致。
4. `check_stream_ignored.py` 仍 `SILENT_EMPTY=False`；`verify_thinking_payload.py` 仍 OK。

#### 遗留问题

1. `DegradationConfig.stream_read_timeout` 仍无消费点（配置对象中的冗余字段），后续可评估删除或接入。
2. 内网网关实测仍未执行；本次仅证明配置值已到达 HTTP 边界。
3. 改动未提交。

### BUG-20261214-001：不一致性分析 Excel 打开时报「字符串属性」并触发修复

#### 状态

fixed

#### 发现日期

2026-12-14

#### 关联 Issue / PR

- Issue 待补

#### 问题现象

用 Excel 打开 `EoICD与SWHLR不一致性分析报告_20261214_0942.xlsx` 时提示：

```text
已修复的记录: /xl/worksheets/sheet1.xml 部分的 字符串属性
```

Excel 修复后文件内容仍可打开。

#### 复现方式

1. 用改造后的 Excel 生成器生成任一带不一致条目的报告；
2. 用 Excel 打开生成的 `.xlsx`；
3. 出现上述修复提示。

#### 影响范围

人读版不一致性分析 Excel 产物；首次打开触发 Excel 修复，影响交付观感，但不阻断查看。

#### 原因分析

`openpyxl` 的富文本序列化对纯空白 `TextBlock` 不会写 `xml:space="preserve"`。生成器此前用独立的 `TextBlock("\n")` 表示换行，`sheet1.xml` 中出现 `<t>\n</t>` 这类纯空白节点；Excel 将其视为需要修复的字符串属性。

#### 修复方案

1. `_RichBuilder.newline()` 不再新建纯空白 run，而是把换行追加到上一个文本 run，避免生成 `<t>\n</t>`。
2. 顺带调整版式：ICD 信息增加「关键属性」标题、块间空行与多块编号；原「不一致说明」拆为「差异类型 / 不一致点 / 分析」三列，不一致点列的每个条目、依据之间，以及分析列的段落之间增加空行。

#### 修改文件

1. `backend/app/v4/doc_generators/analysis_report_excel_generator.py`
2. `backend/tests/test_analysis_report.py`

#### 验证方式

1. 重新生成样例并解包 `sheet1.xml`，断言不存在纯空白 `<t>` 节点；
2. 检查含换行的 run 是否需要 `xml:space`（内部换行无需该属性）；
3. 用 `xml.etree.ElementTree` 解析 `sheet1.xml` / `styles.xml` 验证 XML 良构；
4. 运行 `python -m pytest tests/test_analysis_report.py -q`。

#### 验证结果

1. 检查用户实际报错文件 `EoICD与SWHLR不一致性分析报告_20261214_0942.xlsx`：`sheet1.xml` 中存在 **190** 个纯空白 `<t>\n</t>` 节点，确认原因。
2. 修复后样例 `whitespace-only t: 0`；`sheet1.xml` / `styles.xml` 均良构（**已验证**）。
2. `tests/test_analysis_report.py` → **6 passed**（含新增的「XML 无纯空白 `<t>`」回归断言；**已验证**）。
3. 尚未在 Excel 客户端重新打开复验；按已知原因判断修复有效，但仍需用户实测确认。

#### 遗留问题

1. 需要用户在 Excel 中重新打开新生成文件确认不再触发修复。
2. 旧文件（修复前生成）仍会触发修复，需重新生成/重新下载。

### BUG-20261222-001：继承来源 Label 被当作路由依据导致 A429显式 错配

#### 状态

verified

#### 发现日期

2026-12-22

#### 关联 Issue / PR

- 无独立 Issue；D2 讨论项，当前分支 `feat/issue-xxx-ref-inherited-by-chapter`

#### 问题现象

真实任务 `backend/output/v4/e4f11612-0d41-489d-8dbd-92d0c34d4c0d` 中，`main:3`（`JD_FS_0004_HL_2059`）的章节继承行英文名为 `L013_TCAS_Mode_Control_SDI_1`，EoICD 实际目标为 `L016/L016_TCAS_Mode_Control_SDI_1` / `L016_TCAS_Mode_Control_SDI_2`；反向匹配却将 `hlr_labels` 定为 `['L013']` 并匹配 4 个 `L013/*` 块（其中 `L013_TCAS_Display_Control_SDI_1/2` 各 40 分），真正 `L016` 目标在评分前被排除。

#### 复现方式

1. 加载任务保存的 HLR、labeler 标签、引用解析结果与原始 EoICD，以基线提交的 `match_reverse` 做确定性回放；
2. 检查 `main:3|g:e3b0c44298fc|s:0`：`hlr_labels=['L013']`，`matched_profile_keys` 全为 `L013/*`；
3. 或运行 D2 匹配测试套件中 Rule 1 合成用例（继承线索完整身份在原 Label 下无命中、在唯一另一 Label 下命中则纠偏；原文显式 Label、歧义、无命中或开关关闭则保持）。

#### 影响范围

`A429显式` 需求在原文无独立显式 Label、且 D1 结构化继承线索携带与 EoICD 不一致的 Label 前缀时可能错配；原文存在独立显式 Label 的场景保持原路由。

#### 原因分析

继承说明进入 `analysis_text` 后，labeler 与 `extract_labels` 将继承来源前缀 `L013` 当成路由 Label，`build_hlr_profile` 强制分类为 `A429显式`；`_match_path1_label` 仅按当前 `L013/` 前缀硬筛候选，未区分原文显式 Label 与继承线索，也没有跨 Label 的完整身份校验与纠偏入口。

#### 修复方案

1. `hlr_classifier.extract_explicit_labels` 沿用平台 `L<num>` 语法并校验 ASCII 标识符边界，只在 HLR 原始正文中提取独立显式 Label（不把 `L900_Field` 这类复合标识符当作显式 Label）。
2. `identity_evidence.LabelIdentityIndex` 以共享归一化和语义 token 索引带 Label 块的完整身份及其实际 Label token；审阅修复补充从 `block.profiles[*].profile_key` 保留 `build_blocks` 去前缀前的完整叶身份，使带 Label/端口/总线前缀的引用名同样可纠偏。
3. `reverse_matcher.match_reverse` 仅在 `A429显式`、当前有 Label 且 `enable_label_conflict_reroute` 启用时调用 `resolve`：原文有显式 Label 直接锁定；线索必须携带当前 Label 前缀、完整身份在当前规范 Label 无命中、仅在唯一其它规范 Label 命中且该 Label 实际 token 唯一，才更新路由；否则保持原行为。评分、阈值、公式与证据字段未改。

#### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`
2. `backend/app/v4/matching/identity_evidence.py`（新增）
3. `backend/app/v4/matching/reverse_matcher.py`
4. `backend/app/v4/profiles/base.py`
5. `backend/app/v4/matching/tests/`（新增 synthetic 测试）

#### 验证方式

1. `cd backend && PYTHONPATH=. PYTHONIOENCODING=utf-8 python -m unittest discover -s app/v4/matching/tests -t . -v > C:/tmp/d2_all_tests_final.txt 2>&1`；
2. 确定性真实任务回放：`python C:/tmp/d2_regression_probe.py snapshot C:/tmp/d2_after.json` 后与 `C:/tmp/d2_baseline.json` diff；
3. 关闭开关快照：`python C:/tmp/d2_regression_probe.py snapshot C:/tmp/d2_disabled.json --disable-d2` 后与基线 diff。

#### 验证结果

1. 全部 82 项匹配测试通过（`OK`，`EXIT=0`）；最终审阅发现的完整前缀身份缺口先以回归测试复现红灯（5 项失败），修复后目标 56 项与全量 82 项通过。
2. `JD_FS_0004_HL_2059`：`hlr_labels` `L013 → L016`；匹配 key 变为 `L016/L016_TCAS_Mode_Control_SDI_1`、`L016/L016_TCAS_Mode_Control_SDI_2`、`L016/Altitude_Reporting`，不再含 `L013`；两个 SDI 块各 40 分（`signal_name=30 + data_type=10`），`match_type` 保持 `已匹配`。
3. 三个新开关全部关闭后与基线逐 job diff 为 `TOTAL_CHANGED_HLRS=0`；审阅修复前后启用快照逐 job diff 为 `TOTAL_CHANGED_HLRS=0`。
4. 仅验证匹配层确定性回放，未重跑真实 LLM 全链路。

#### 遗留问题

1. 用户已接受残余风险：原文无显式 Label 且引用完整名称本身确只映射到另一唯一 Label 时允许改路由。
2. 改动未提交。

### BUG-20261222-002：单活跃维度完整身份精确命中仍被判为待确定

#### 状态

verified

#### 发现日期

2026-12-22

#### 关联 Issue / PR

- 无独立 Issue；D2 讨论项，当前分支 `feat/issue-xxx-ref-inherited-by-chapter`

#### 问题现象

真实任务 `main:5`（`JD_FS_0004_HL_2064`）在 D1 继承线索进入后，top 已是 `L277/L277_ISS_Selection_Control`，总分 30，但 `match_type` 仍为 `待确定`，未达到 `已匹配`。

#### 复现方式

1. 使用任务保存的输入做确定性反向匹配回放；
2. 检查 `JD_FS_0004_HL_2064`：`hlr_labels=['L277']`，top `L277/L277_ISS_Selection_Control` 总分 30，`dimensions={"signal_name":30, ...其余为0}`，`match_type=待确定`。

#### 影响范围

总分达到高置信门槛（25）、`signal_name>0` 且 top 块完整身份与需求证据精确一致，但只有一个活跃评分维度的 `A429显式` 需求被降级为 `待确定`。

#### 原因分析

原高置信判定统一要求 `active_dims >= _MIN_ACTIVE_DIMS(2)`；对完整身份精确命中的高置信单维候选未做条件豁免，导致目标虽已排首位仍无法按高置信处理。

#### 修复方案

1. `reverse_matcher._is_high_confidence_match` 保留原 `top_total >= 25`、`signal_name > 0`、`active_dims >= 2` 判定。
2. 仅在 `enable_single_dim_exact_identity_exemption` 启用、`active_dims >= 1` 且 `identity_evidence.has_exact_identity` 判定 top 块完整规范化身份与 `(original_text, *reference_clues, *signal_keywords)` 精确匹配时，才允许单活跃维度按高置信处理。审阅修复补充 `block_identity_bodies` 读取 `block.profiles[*].profile_key`，确保带 Label/端口/总线前缀的原文完整身份可命中去前缀后的 block。
3. 未修改 `_HIGH_SCORE_THRESHOLD`、`_MIN_ACTIVE_DIMS`、`_MIN_SCORE_THRESHOLD`、评分权重或公式；排序与候选集合不变。

#### 修改文件

1. `backend/app/v4/matching/identity_evidence.py`（新增）
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/profiles/base.py`
4. `backend/app/v4/matching/tests/`（新增 synthetic 测试）

#### 验证方式

1. 同 BUG-20261222-001 的匹配测试套件；
2. 同确定性真实任务基线/实施后/关闭开关 diff。

#### 验证结果

1. 全部 82 项匹配测试通过；Rule 2 合成用例覆盖开启/关闭、单维精确身份（含带前缀完整原文身份）、无精确身份、双活跃维度保持原判定、非数值维度不计入等场景；完整前缀身份缺口回归先红灯后转绿。
2. `JD_FS_0004_HL_2064`：top 与 14 个匹配 key、排序、分值均未变，`match_type` 由 `待确定 → 已匹配`。
3. 关闭开关后与基线 diff 为 0；审阅修复前后启用快照 diff 为 0。
4. 仅验证匹配层确定性回放，未重跑真实 LLM 全链路。

#### 遗留问题

1. 改动未提交。

### BUG-20261222-003：空总线 A429隐式 被强制总线门控阻断导致漏召回

#### 状态

verified

#### 发现日期

2026-12-22

#### 关联 Issue / PR

- 无独立 Issue；D2 讨论项，当前分支 `feat/issue-xxx-ref-inherited-by-chapter`

#### 问题现象

真实任务 `main:8/9/10`（`JD_FS_0004_HL_57` / `HL_1473` / `HL_1474`）与 `main:12/13`（`JD_FS_0004_HL_1728` / `HL_100`）的 `bus_types=[]`、`labels=[]`、分类 `A429隐式`，均判 `无匹配`；但原正文分别写有 `FCS_Output_ADA20`（确为 EoICD 中的 A664 MessageName）与 `AOT_Distributed_Message`，EoICD 中存在对应的 FCM_1/2/3 与 AOT_1/3 信号组。

#### 复现方式

1. 使用任务保存的输入做确定性反向匹配回放；
2. 检查上述 5 条 HLR：修复前 `match_path=语义匹配`、`matched_profile_keys=[]`、`top_scores=[]`、`match_type=无匹配`；
3. 只向 `bus_types` 注入 `{"a664"}` 做反事实可看到候选被放开但跨 FCM/AOT 实例混排，说明仅解除 bus gate 不足以确定唯一范围。

#### 影响范围

`A429隐式` 且 profile/需求未给出总线类型的反向匹配；既有非空 bus、`A429显式`、模拟量/离散量路径不受影响。

#### 原因分析

1. `_match_path_semantic` 对 `A429隐式` 强制 `bus_overlap`，空 bus 直接跳过全部候选。
2. `signal_profiler.build_profiles` / `build_blocks` 只保留 Label/family 归并后的块，消息作用域路径未进入 `block_key` / `signal_family`；但原始 `SignalProfile.entries.signal_name` 仍包含 root.scope.leaf 完整路径，旧逻辑未利用。
3. 无范围约束时直接评分会混入无关设备和其它消息实例。

#### 修复方案

1. 新增纯模块 `message_scope.py`：`extract_path_metadata` 只读原始 `entries.signal_name` / `layer_path_types` 重建 root / scope / leaf；`MessageScopeIndex.from_blocks` 按归一化作用域身份索引来源叶语义 token。
2. `resolve` 要求证据中存在精确归一化作用域身份、至少一个有效设备锚点（多 token 或单 token 长度 ≥4）；按含锚点的非根路径末级作用域分组，以叶 token 包含关系计成员命中，按 `(成员命中数, 命中锚点数)` 取唯一最高组；无、歧义或平票返回 `None`。不写死任何协议、消息或字段名称。
3. `reverse_matcher._select_empty_bus_scope_candidates` 仅在 `A429隐式`、空 bus、`enable_message_scope_fallback` 启用时调用；设备锚点优先取 `HLRMatchProfile.raw_devices` 保留的原始大小写拼写，避免 `devices_set` 小写化后无法按 CamelCase 切出设备锚点 token，原 `devices` 小写集合继续仅用于评分；命中唯一组则将该组全部块交给既有 `_score_and_rank_blocks`（沿用原阈值、门控、排序、定向软排序），否则走原 `_match_path_semantic`；`path` 与证据 schema 不变。未修改 `extract_direction`。
4. `profiles/base.py` 新增 `enable_message_scope_fallback=True`、`message_scope_min_member_matches=1` 等配置。

#### 修改文件

1. `backend/app/v4/matching/message_scope.py`（新增）
2. `backend/app/v4/matching/identity_evidence.py`（新增）
3. `backend/app/v4/matching/reverse_matcher.py`
4. `backend/app/v4/profiles/base.py`
5. `backend/app/v4/matching/tests/`（新增 synthetic 测试）

#### 验证方式

1. 同 BUG-20261222-001 的匹配测试套件（含 selector 单测与 `match_reverse` 集成用例）；
2. 同确定性真实任务基线/实施后/关闭开关 diff。

#### 验证结果

1. 82 项匹配测试通过；合成用例覆盖唯一接收组含非业务兄弟块、发送端 root 重复组不选中、无作用域身份/无有效设备锚点/无锚点命中组/平票返回 `None`、空/非空 bus、开关关闭行为，以及原始大小写 CamelCase 设备名经真实 `HLRLabel` 构建后仍能唯一定位候选组（先红灯后转绿）。
2. `JD_FS_0004_HL_57` / `HL_1473` / `HL_1474` 由 `无匹配 → 已匹配`，分别命中 `HFS_I_RX_FCM_1/2/3_Voted_ADS_Data` 组内 10 个 key，无跨实例混入；4 个块 32 分（`signal_name=30 + device_bus=2`），6 个块 26 分（`signal_name=24 + device_bus=2`）；`Application_CRC_ADS_Data_*` / `Freshness_Counter_ADS_Data_*` 未被名称过滤，按既有评分进入结果。
3. `JD_FS_0004_HL_1728` / `HL_100` 由 `无匹配 → 已匹配`，各命中对应 `HFS_I_Rx_AOT_1_MSG` / `HFS_I_Rx_AOT_3_MSG` 组内 8 个 key，两实例不串；`ICAO_ADDRESS` 32 分，7 个 `Aircraft_Tail_Number_Char_*` 各 26 分。
4. 无消息作用域证据的 `main:0` 保持 `无匹配`；关闭开关后基线 diff 为 0；其它 5 个既有适配系统零差异；审阅修复前后启用快照 diff 为 0。
5. 仅验证匹配层确定性回放，未重跑真实 LLM 全链路。

#### 遗留问题

1. 全局 `extract_direction` 在正文同时出现接收/发送时返回空的问题仍按用户要求另开 Issue，不在本次修改。
2. 改动未提交。

### BUG-20261229-001：共享裁判调度器以原始返回时刻排序，导致合格的第三票被当作过期结果丢弃

#### 状态与关联

- 状态：已验证修复（工程外隔离并发回归及独立复审；未做真实网关、Celery/Redis 多进程或断电验证）。
- 发现日期：2026-12-29，F3-04 实施后自检及独立复审期间。
- 关联：F3-04 共享调度与采用账本；适配器 `C:/tmp/icd_fast3_tests/test_step4_adapter.py`、既有 W1 测试 `C:/tmp/icd_fast3_tests/test_shared_scheduler.py`、`backend/app/v4/orchestration/shared_scheduler.py`。测试与证据在工程外。

#### 问题现象

真实本地线程、不添加任何人工延迟的运行中，三路合格成功偶尔没有正常收敛到两星后第三票的目标数，而是在宽限结束后报 `case_deadline`。诊断运行 `C:/tmp/icd_fast3_verify/F3-04/W4a/_debug_hang_dump2.log`：目标 3 仅采用 `inst-beta`、`inst-gamma`，`inst-alpha` 为成功且非背景，却被标为未采用、无排名；`inst-alpha` 的实际完成时间早于另外两者，而决定时间仍是启动后五秒的宽限截止。该结果不是模型实质失败，也不是应靠延长超时解决的问题。

#### 复现方式与影响范围

1. 最终确定性回归：`PublicationTimestampOrderRegressionTests.test_raw_early_alpha_frozen_outside_lock_is_adopted_at_publication_order`，用受控时钟和事件同步而非 sleep 猜时序。alpha 工作线程已完成模型工作，在调度锁外采样实际返回时被暂停；beta、gamma 完成并先后发布为待定成功，第三票尚未到，竞态仍非终结；释放 alpha 后，其原始完成值较早，但发布值晚于前两者。修复前该票被当旧结果，修复后按采用顺序 `(beta,gamma,alpha)` 收敛到 `target_reached`。
2. 影响进程内共享调度器对未决并发完成的接收：可能丢失真正合格的一票并拖延到宽限截止，或错误改变采用顺序／排名；不把迟到输出重新计入已终结决定，也不涉及模型调用、缓存内容或真实网络。
3. 最初适配器测试曾以 `fake_stagger` 人工错开完成，掩盖了这个无延迟的真实竞态；当时绿色结果被撤回，不用于最终验收。移回原始无延迟测试后真实失败才稳定暴露。第一次只观察到超时而未定位根因、以及归因于一般抖动的中间报告均已纠正。

#### 原因分析

1. 原实现在模型工作返回后立即采样原始完成时间，但之后才取得条件锁，将完成事件分类、追加到待处理列表并从列表中取出应用。两处不是一个线性化点：CPU 线程可能在实际采样后、获锁前被抢占；其他线程先发布、先被驱动应用并推进逻辑时钟。随后该较早原始时间的结果入账，调度账本将其转为成功，竞态状态机却按已前进的逻辑时钟把它判为过期成功而丢弃，这是同一完成事件在两个状态机中的分叉。
2. 修复尝试一（候选 `9665a58c…`，未保留）：把原始完成时间延迟到持有条件锁时再采样，企图令完成先后与入账顺序相同。它破坏了既有 W1 合法契约：测试 `AbandonedLateCancellationTests.test_late_timestamp_inversion_is_background_only_in_own_ledger` 中，实际完成较早的线程在原始采样处受控阻塞，其他三票应先正常采用；若阻塞发生在条件锁内，其他调用无法取得锁，套件发生超时失败（候选记录 `_check_w1_after_pubfix.log`、`rereview_shared_scheduler_suite_candidate_9665.out`）。不得为让候选通过而改写既有 W1 契约或测试。该候选被拒绝并撤回。
3. 修复尝试二（备选但未采用）：按原始完成值重排已入账事件并重建竞态状态。已入账的终结失败不能事后降级，历史重排可能造成账本与不可逆决定冲突，且需要无必要的追溯改写；保持追加事实、只统一尚未决定并发的发布顺序更小且可证明。

#### 最终修复方案

对同一次完成保留两个用途严格的时刻，不做事件事后重排：

1. `finished_at`：工作线程从调用返回或抛错后，在条件锁外立即采样。它是实际完成审计遥测，应用于账本完成记录、背景／放弃记录的时间。它可以早于随后被采用结果的发布时刻，也可以早于整个案件的决定时刻，不用于判断是否过期。
2. `published_at`：分类完成后在同一个条件锁临界区、追加完成事件之前，由同一逻辑时钟采样。已发布事件只用于未决并发的发布线性化顺序：成功／失败计票、采用排名、宽限与截止资格、决定时刻以及驱动处理排序均取此值；驱动排序再以取消类型和候选原顺序稳定破同值。
3. 对已经由终结事件发布的决定，后到结果仍只追加为背景，不修改冻结决定。原始时间较早但发布较晚的合格结果，在案件尚未终结时仍成为有效票；账本保留原返回时刻，不回写先前记录。兼容直接构造、没有发布标记的旧事件时回退到原始完成值；所有生产调度器追加的完成事件均显式写入发布值。校验阶段发现不可冻结的载荷时仍按原完成时刻形成失败；发布时刻沿原值传递，不重新赋予更晚逻辑时间。

#### 修改文件

- `backend/app/v4/orchestration/shared_scheduler.py`：完成结果的双时刻、锁外原始采样、锁内立即发布前采样、统一排序取值、校验失败路径保留发布时刻及对应注释。
- 工程外：`C:/tmp/icd_fast3_tests/test_step4_adapter.py` 增加确定性乱序回归与容量／取消探针，移除掩盖缺陷的 fake stagger 与调试开关；最终生产代码未含调试标记。
- `docs/development/debug-log.md` 本记录；`CHANGELOG.md`、`docs/architecture/current-architecture.md`、`docs/development/development-log.md` 同步最终语义与范围。

#### 验证方式

1. 控制器最终产品哈希下分别跑新功能分组、旧后端分组、ADR-014／015 分组，命令与分项见 development-log 同日 F3-04。最终 `shared_scheduler.py` SHA-256 `3976a68611541a1419b370d61050f24df9e3a793e12833413649a4f2cf4f9d86`，最终外部适配器 `b2753c5f…`，证据 `C:/tmp/icd_fast3_verify/F3-04/controller-dual-{new11,legacy12,reference15,static,diff-check}.log`。
2. 独立复审 R4a：保留原始 W1 套件在最终代码跑 39 项；直接执行原始无 stagger 容量并发套件五次一组、重复 20 轮（共 100 个测试执行），前后哈希校验；独立发布乱序、取消不可打断和真实线程核验。R4b：对最终调度器增量及生产接线独立复审，运行真实线程双时刻探针、取消／重试探针、容量复用探针及外层提交故障注入；报告在 `C:/tmp/icd_fast3_verify/F3-04/R4a/`、`R4b/final_rereview/`。
3. 只运行与最终改动有直接关系的既有回归和被改动模块；先前候选绿色日志不沿用为最终证据。

#### 验证结果

1. 最终控制器新功能及共享调度分组 417 项通过（含共享调度 39、Step 4 适配器 67、生产接线 28、端到端接线 15、ADR-014／015 门控及动态重审 58）；旧后端分组 325 项、ADR 回归分组 193 项分别通过。静态 17 个 Python 文件按 3.11 语法解析、编译成功，`git diff --check` 退出码 0。
2. R4a 在最终哈希上 X20 无 stagger 复跑每轮 5 项全部通过、W1 套件 39 项通过；最终外部适配器 67 项重复 10 次通过，独立六类发布时序探针重复 20 轮共 120 个情形全通过，容量39项检查、归属23情形及取消探针也通过。确定性回归 alpha 原始返回 1.0、beta 2.0、gamma 3.0，冻结alpha 后 beta／gamma 先待定发布，alpha 于逻辑时刻 4.0 发布成为第三票；最终 `target_reached`、采用及计票顺序 `(beta,gamma,alpha)`、决定时刻 4.0、账本分别保留原始完成值、排名依次 1/2/3、无失败、调度器和任务占用归零。宽限同刻发布由完成胜出，严格过界仍为晚到背景，校验失败回退继承原发布时刻。未改为以原始时间决定采用顺序；R4a 最终对其容量增量及双时刻发布排序给出 CLEAN，无已确认产品阻断（报告 `R4a/rereview_hashes.txt` 及同目录探针输出）。
3. R4b 对最终精确哈希给出 READY，未确认剩余缺陷；其独立线程探针重放原始早／发布晚乱序获一致采用顺序和原始账本值，并验证无发布权限的慢调用阻塞期间取消保留占用、另一任务仍可用剩余槽位，释放后重试成功且最终线程归零。外层提交异常、回调异常、取消已进入提交以及恢复的接线证据由 R4b、W4b 分别复验。
4. 尚未验证：不声称在真实 LLM 网关、Celery 多进程、Docker/Redis、断电或目标 POSIX 文件系统上完成验收；独立复审的结论仅是固定哈希的代码及隔离运行判断。未新增仓库内测试或证据文件。

#### 遗留问题与改进

1. 最终规则是“以实际返回作审计，以发布作未决并发采用线性化”，采用顺序不必等于实际完成顺序；这是明确的架构契约，不把它继续称为排序缺陷。
2. 发布排序假定调度器注入时钟单调；生产路径每项完成均写发布标记，直接构造的不带标记旧辅助事件才回退原始时刻。物理池由首次单例获取固定，之后更大请求只能复用并收紧／告警，运行中不扩容；过小池需占用归零并显式重置后才能改变，属于已确认容量边界。
3. W1 原有晚到背景／取消边界及 F3-04 提交边界继续适用；新功能、真实环境验收与提交由用户决定。中间失败记录与错误候选证据只保留在工程外供复盘，不写成正式契约。

### BUG-20261230-001：Python 3.11 不接受调度结果的不可哈希直接默认值，导致后端启动导入失败

#### 状态与关联

- 状态：已验证修复（容器内 Python 3.11.18 导入、实际镜像重建及后端／Worker 启动通过；尚未做真实模型端到端任务验收）。
- 发现日期：2026-12-30，用户本地启动时后端容器退出，退出码 1。
- 关联：F3-01～F3-03 引入的 `backend/app/v4/orchestration/contracts.py`（提交 `e35b796`）。本轮只修复启动错误，不调整调度、模型或环境配置。

#### 问题现象

后端在业务逻辑执行前于模块导入阶段退出；日志调用链为 `app.main` → API 路由 → `app.v4.llm.compatible_client` → `app.v4.orchestration` → `app.v4.orchestration.contracts`，在 `CaseRaceResult` 的 `@dataclass(frozen=True)` 处理期间报 `ValueError: mutable default <class 'mappingproxy'> for field judgments is not allowed: use default_factory`。

#### 复现方式与影响范围

1. 在原镜像 `icd-tool-backend:local` 内执行 `docker run --rm --entrypoint python icd-tool-backend:local -B -c "import app.v4.orchestration.contracts"`，Python 3.11 下稳定退出 1，调用栈定位 `contracts.py:732`；本机 Python 3.14.5 导入正常，因此此前本地测试未暴露这一版本兼容问题。
2. 影响 Python 3.11 镜像中所有导入该共享契约的后端／Worker 启动路径，与 `.env` 中的模型、密钥或数据库连接无关；后端未进入 Uvicorn 监听阶段。

#### 原因分析

`CaseRaceResult` 的 `judgments` 和 `failures` 均以 `MappingProxyType({})` 作为直接默认值。`mappingproxy` 不可哈希，Python 3.11 的 `dataclasses._get_field` 将其判为不允许的可变直接默认值；`frozen=True` 只禁止实例字段重新赋值，不改变类创建时的默认值校验。错误先报 `judgments`，只改该字段后 `failures` 会报同类错误。后端数据类静态检查仅发现这两处。

#### 修复方案与修改文件

1. `backend/app/v4/orchestration/contracts.py`：导入 `field`，两个字段改用 `field(default_factory=lambda: MappingProxyType({}))`。每个实例通过工厂获得独立的空只读映射，保留原字段类型及默认值意图；既有 `__post_init__` 对判定内容的冻结、排序、校验不变，不改成普通字典或删除默认值。未调整业务逻辑、依赖、Dockerfile 或其他配置。
2. `docs/development/debug-log.md`：补充本记录。

#### 验证方式与结果

1. 候选修法先在工程外临时副本验证，获用户确认后修改实际文件。以原镜像的 Python 3.11.18 只读挂载修改后的 `backend/`，导入 `app.v4.orchestration.contracts` 成功；两个默认值均为独立、不可赋值的空 `mappingproxy`，缺省 `failures`、显式失败映射、判定解冻输出和冻结字段赋值保护检查通过；Python 语法编译退出 0。证据：`C:/tmp/icd_fast3_verify/f306_startup_fix_py311.log`、`f306_startup_contracts_py311.log`（修复前失败）。
2. `docker compose build backend worker` 退出 0，沿用项目 Dockerfile 的 `python:3.11-slim`，应用代码层重新复制，依赖层复用缓存；`docker compose up -d --no-build backend worker` 退出 0。新镜像 ID `sha256:a2b22dde1b23bd37f80cf67499632691a61d35123445a6c22cee938255c8acd6`。
3. 后端与 Worker 均为 `running`、退出码 0、重启次数 0，后端容器内 `python --version` 为 3.11.18；后端日志出现 `Application startup complete` 与 `Uvicorn running on http://0.0.0.0:8000`；Worker 已连接 Redis、显示 `celery@… ready`；`GET http://localhost:8000/api/v4/health` 返回 `{"status":"ok","api_version":"v4","database":"ok"}`。证据：`C:/tmp/icd_fast3_verify/f306_startup_build_py311.log`、`f306_startup_up_py311.log`、`f306_startup_runtime_check.log`。

#### 遗留问题

1. 本次验收范围是 Python 3.11 导入、镜像重建、服务启动与健康检查；未执行真实模型调用或完整分析任务。启动日志提示当前没有活跃授权管理员，这是账号初始化事项，不是本次启动失败的原因；是否补充配置由用户决定。
2. 本地 Python 3.14 不能替代项目交付镜像 Python 3.11 的兼容性验证；本次未新增工程内测试脚本，证据保留在工程外。

### BUG-20261230-002：裸协议词被当作单元格引用，且真实外部文件未附被一概强制阻断

#### 状态与关联

- 状态：已实施并经离线专项、外部回归、HEAD 对照及两件已授权真实任务产物只读回放验证；**未重跑真实模型，未改写旧任务结果，未提交或部署**。
- 发现日期：2026-12-30，用户反馈反向结果大量待确认、没有已覆盖项；经用户授权只诊断两个指定任务目录并批准两层修正。
- 关联：ADR-017；引用检测 `backend/app/v4/references/detection.py`、引用集成 `backend/app/v4/reference_integration/{gap_semantics,units,aggregate,prompt_section,report_view,report_sheet}.py`。测试、回放脚本与证据全部在工程外 `C:/tmp/icd_ref_fix/`。

#### 问题现象与根因

1. **假引用污染**：任务 `48285870-cb4f-4a0b-b67f-404127e4d2ae`（16 条需求）旧最终为不一致 5／待确认 7／无匹配 4／已覆盖 0。旧检测把协议名或 Label 裸词误报为 `cell_range`，共 31 个伪引用分布于 11 条需求；7 条待确认中 6 条有该污染，原始投票中本有 covered，却被规范化缺失缺口、低星复查或最终门控压低。余下 1 条需确认是独立匹配/候选问题。旧算法用宽泛 `[A-Z]{1,3}\d+` 捕单格坐标，不验证是否真的在说电子表格。
2. **真引用过度阻断**：任务 `befa9e19-8d45-4ae5-a51f-d45b0a233c41`（10 条需求）旧最终为不一致 8／待确认 2／无匹配 0／已覆盖 0。6 条确有规范性的外部文件引用，原因 `MISSING_TARGET_FILE`；无附件使解析结果 `missing`、`critical_unresolved=true`。两条旧待确认的原始裁判中，有明确认定技术属性与 EoICD 一致却仅因“强制缺口”投 needs_review，也有原始 covered 票；但 units 把该缺失写入模型/报告强制缺口与 critical，aggregate 对任何原始 needs_review 保持保守，已覆盖被过度压低。另一方面该任务的 8 条不一致是真实技术矛盾，其中后续复查也维持不一致；不能为增加已覆盖数而屏蔽。

#### 修复方案

1. **层一，只修坐标语法边界**：在 `detection.py` 保持原坐标模式与其他检测不变，单格坐标另需真实语境：前/后文显式 `单元格`/`cell`、命名工作表/工作簿地址或 `Sheet!A1` 形式；冒号范围仍按本身明确语法。同一显式单元格或工作表语境修饰的并列坐标逐项保留（包括中英文顿号/逗号、和/及/以及/或/或者、Oxford comma `A1, B2, and C3`、至/到/to/through 等自然范围连接）；`Excel中A1和B2`、`读取SheetData中的D24和E25`、`从Sheet1!取A1和B2`均不丢后续坐标。带引号名称允许 `!` 前后普通空格及 `!` 后取值动作（`'My Sheet'! A1`、`'工作表配置'! B2`）。未加引号的空格/动作形式最终按以下结构边界处理（完整规则见 ADR-017 D1）：
   - **英文显式前缀**：`sheet`/`worksheet`/`workbook` 单复数左侧不紧接 ASCII 标识符字符，且直接跟随结构化后缀；后缀首字符为数字、下划线、大写 ASCII 字母或汉字，或以 `.`、`-` 等连接符起始。显式结构化名称允许 `!` 前后普通空白（含制表符）及 `!` 后的取值动作（`Sheet1 ! A1`、`Workbook__Config ! A1`、`workbook配置 ! A1`、`Sheet1 !取 A1`）。下划线属于标识符名称材料，单独的尾随下划线也有效（`Sheet_! A1`、`Workbook_! A1`、`Workbook_.-! A1`，含取值动作和紧贴形式）；点/横线只有标点而无名称字符时拒绝（`sheet...! A1`、`workbook--! A1`）。ASCII 字母/数字起步且尚未经显式连接符转成混写的名称保持 ASCII 结构，只有 `.`、`_`、`-` 显式分隔后才可直接续写中文（`Sheet1_说明! A1`、`WorkbookConfig_说明! A1`、`Workbook_Config_说明! A1`）；前导连接符或下划线后进入 ASCII 标识符也适用同一边界，`Workbook_Config显示! A1`、`Workbook-Config显示! A1` 不拆表名；分隔符后直接接汉字仍可识别（`Workbook-配置! A1`），首个汉字之后的混写尾部是保守边界。无分隔的汉语谓语 `Sheet1显示! A1`、`Workbook1表明! A1`、`WorksheetConfig显示! A1` 不并入表名，与中文显式前缀采用同一通用结构边界。汉字起始后缀仍支持（`workbook配置! A1`、`workbook配置!取 A1`、`Workbook配置! A1`）；`SheetData! D24`、`Workbook__Config! A1`、`workbook._Config! A1` 等结构化写法保留。完整普通词 `not a sheet! A1` 及其他英文词内嵌 `factsheet! A1` 不识别；完整英文复数 `sheets`/`workbooks`/`worksheets`（大小写不限）直接接空白、`!` 或取值动作时，不许可选复数词尾回溯成区分大小写的大写 `S` 名称后缀，`SHEETS! A1`、`Those are WORKSHEETS! A1`、`SHEETS ! A1`、`SHEETS!取 A1`、`sheetS! A1` 均拒绝；完整复数后仅跟由 `.`/`-` 构成的纯标点串再接可选空白和 `!`（如 `SHEETS...! A1`、`SHEETS--! A1`、`WORKBOOKS...! A1`、`SHEETS... ! A1`、`workbookS...! A1`）同样是普通词边界，不能把点横线当后缀名称材料；下划线仍属真实标识符材料。确有后续真实名称材料或下划线的 `SHEETSeries! A1`、`SHEETS1! A1`、`SHEETS_Config! A1`、`SHEETS_! A1`、`SHEETS...Config! A1` 仍保留。全小写 `sheetdata! A1` 不满足显式后缀边界，紧贴的单数 `Sheet!A1` 仍走通用结构化规则；这是不用词表区分普通英文名词/复数与表名的保守取舍，引号可明示名为复数的表。
   - **中文显式前缀**：固定 `工作表`/`工作簿`/`数据表`，不再把任意以 `表` 结尾的文本当表名（`填表! A1`、`请填写下表! A1` 拒绝）。裸前缀只在短语起始或空白/标点后（`数据表! A1`、`请核对：工作表! B2`），不把中文词或动词末尾截出 `读取工作表! A1`、`非工作表! A1`。带后缀时以 ASCII 字母/数字/下划线开头（`工作表Config_v2! B2`、`数据表_v2! A1`、`数据表2!取 A1`、`工作簿v2! A1`），显式结构化名称允许 `!` 前后普通空白及 `!` 后取值动作（`数据表2 ! A1`、`工作表Config ! B2`、`工作表Config\t!\tB2`）。ASCII 字母/数字起步的后缀保持 ASCII 结构，只有 `.`、`_`、`-` 显式分隔后才可直接续写中文，例如 `工作表Config_配置! B2`、`数据表2_配置! A1`。无分隔汉语谓语 `数据表2表明! A1`、`数据表2显示! A1`、`工作表1显示! B2`、`工作表Config显示! B2` 不拆为表名；前导连接符/下划线后进入 ASCII 标识符也适用同一边界，`工作表_Config显示! B2`、`工作表-Config显示! B2`、`工作表.Config显示! B2` 拒绝，而 `工作表_配置! B2`、`工作表-配置! B2` 这类分隔符后直接接汉字或 `Workbook_Config_说明! A1` 可识别，首个汉字后的混写尾部保留为保守边界。下划线是名称材料，单独的 `工作表_! B2`、`工作表_.-! B2` 有效，点/横线纯标点后缀 `数据表...!`、`工作簿--!` 仍拒绝。普通连续汉语 `试验数据表明! A1`、`工作表明! A1`、`数据表显示! A1`、`数据表还显示! A1` 不拆词；纯中文追加名称 `工作表配置! B2` 无分隔时也不再强认，改用引号 `'工作表配置'! B2`、ASCII 后缀 `工作表Config! B2` 或原有 `工作表配置中的 B2` 语境。
   - **其余通用名称**：未加引号的无关键字结构化名称保留紧贴 `!` 的写法（`配置2!B2`、`参数_2!A1`、`Sheet!A1`），不支持 `!` 前普通空白（`配置2 ! A1消息`、`参数Config ! A1消息` 拒绝），纯中文裸词 `注意!A1`/`注意!取A1` 仍不单独作表名证据，引号可显式标注。通用名适用同一 ASCII 结构边界：ASCII 标识符后不无分隔吞入汉语谓语，紧贴的 `配置2表明!A1消息`、`参数2显示!B2消息` 不生成坐标；前导连接符/下划线后进入 ASCII 标识符也相同，`配置_Config显示!A1消息`、`参数-Config显示!B2消息` 拒绝，而 `配置_配置!A1`、`参数_2!A1`、含下划线或真实 ASCII 材料的尾部保留，混写中文须显式分隔、分隔符后直接接汉字或用引号，首个汉字后保留保守边界。完整英文复数关键词（大小写不限）在通用紧贴路径即使直接连接 `!` 或取值动作也不作为名称，`sheets!A1`、`Sheets!取 A1消息`、`SHEETS!取 A1消息` 拒绝；后接纯点/横线再 `!` 的 `sheets...!A1`、`workbooks...!A1`、`worksheets--!A1`、`sheets--!取 A1`、`Sheets...!取 A1` 也拒绝。整词守卫只在英文标识符起始边界生效，不把正则搜索从词中间的 `HEETS` 等后缀误当通用名称；下划线（`SHEETS_!`）或点横线后有真实名称材料（`sheets...Config!取 A1`）及引号继续支持。保留带汉字前缀的通用混合名称（如 `这些sheets...!取 A1`），这是 `[Han]+` 通用名称既有保守取舍，可能仍有自然语言歧义，不宣称零误报。`Warning! A1`、`ALERT! A1消息` 不按坐标语境处理。没有 `A429`、`L30`、警告词、业务词或协议名黑名单。
2. **层二，缺失来源与实质核验分道**：新增 `gap_semantics.py` 统一中性文案/安全读取。`units.py` 仅在无结果/引用警告、来源行完整且无其他缺口，且全部未决显式引用仅 `MISSING_TARGET_FILE` 时标记 `provenance_only_missing`：只有来源缺失时原始 `status` 保留为 `missing`；若同一结果另有已核实的规范引用，解析器原本会标为 `partial`，该事实原样保留，已核实证据照常投影，不再把该混合情形追加为 `PARTIAL`/`UNRESOLVED` 阻断；引用自身为部分提取等真实部分状态仍拒绝放宽。未附目标若是 explanatory/referential 非规范引用，结果级状态按其原有汇总口径保留 `none`（仅此类引用）或 `resolved`（另有已核实规范引用），同样仅作中性来源说明。不写模型/报告阻断 gaps、不置 critical，另存 `provenance`/`provenance_codes`。混合来源、内容/行缺失、部分提取、其他原因、警告、权限限制均走旧严格门控。`aggregate.py` 合并时保留各上下文实质条件并仅在全体纯来源且无其他阻断时保留标记；原始模型/采用状态、投票与统计口径不改。
3. **共享裁判语义**：`prompt_section.py` 为含来源说明的上下文追加独立【非阻断来源说明】与政策段；反向初判、低星复查、共识（含重跑共识）已经共用该渲染器，未见相冲突的基础提示词。背景/出处提及不阻断；明确采用的技术断言若可由本次权威 EoICD 与已确认证据独立核实且无矛盾，来源缺失只作说明；必须依赖缺失内容才能核验的实质断言仍保留真实缺口并 needs_review；已证实矛盾优先 inconsistent，其他强制缺口/警告/失败照旧。来源说明本身不能使状态变 covered。
4. **报告分离**：`report_view.py`/`report_sheet.py` 将中性【非阻断来源说明】从阻断 `gap_detail`、`gaps`、`critical_unresolved`、`has_gap`、gap_count 分离，保留 `provenance` 信息供格式化和引用说明展示；同时有真实阻断时两部分均保留。纯来源上下文的新增安全摘要可选 `provenance_count` 只作说明，旧字段含义与旧无来源输出兼容；未改前端或 API 路由/请求结构。

#### 修改文件

- 生产：`backend/app/v4/references/detection.py`；新增 `backend/app/v4/reference_integration/gap_semantics.py`；修改同目录 `units.py`、`aggregate.py`、`prompt_section.py`、`report_view.py`、`report_sheet.py`。
- 文档：新增 `docs/decisions/ADR-017-区分引用来源说明与实质核验缺口.md`，同步本记录、`CHANGELOG.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`。
- 未修改匹配、解析器、模型提示 `.md`、投票/采用/复查阈值、真实配置或运行时产物；无仓库内测试文件新增；无删除文件。

#### 验证方式

在 `backend` 下设 `PYTHONPATH=.`、`PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`，使用本机 Python 3.14.5 的 `unittest`（本机无 pytest），全部输出落盘工程外：

```text
python C:/tmp/icd_ref_fix/test_detection_cell_context.py
python C:/tmp/icd_ref_fix/matrix_final12.py
python C:/tmp/icd_ref_fix/test_reference_provenance_policy.py
python C:/tmp/icd_ref_fix/probe_detection_replay.py
python C:/tmp/icd_ref_fix/probe_actual_provenance.py
python -m unittest reference_tests.b.test_aggregate_gate reference_tests.b.test_report_view reference_tests.b.test_units_keys reference_tests.b.test_review_fixes reference_tests.b.test_reference_summary_wiring reference_tests.b.test_options_attachments reference_tests.test_resolver_inheritance reference_tests.test_inherited_evidence reference_tests.test_inheritance_report reference_tests.test_section_inheritance reference_tests.b.test_inherited_match_clues
```

外部基线回归逐模块执行 `python <C:/tmp/icd_a1_tests 或 C:/tmp/icd_inherited_step1_tests 下的脚本>`；四失败模块以 `git archive HEAD backend/app` 解出到 `C:/tmp/icd_ref_fix/head_baseline`，配原参考测试在独立副本复跑作对照。静态检查 `git diff --check`。

#### 验证结果

1. 专项最终结果：坐标语境 19 项通过（`final12_detection.log`；含中英文并列单元格列表、工作表/工作簿语境下的列表与自然范围、带引号与受约束空格表名、连续/混合连接符、数字/ASCII 结构化后缀、尾随下划线及真实名称材料保留、ASCII/连接符起步后无分隔汉语谓语拒绝、完整英文复数及纯标点边界拒绝、警告感叹句与普通连续汉语负例、原有冒号范围/尖括号抑制）；补充边界矩阵 216 例零失败（`matrix_final12.py` → `matrix_final12.log`；含文档全部示例、历次评审补充边界及既有冒号范围回归）。独立复审最终只读核验 `detection.py` SHA256 `8ac169e9…`：19 项全绿、216 例零失败，确认纯点/横线、空白/tab、混合点横线及动作绕过已关闭，合法下划线、真实 ASCII 材料、引号及既有正例保留；给出“本轮要求的显式表名前缀守卫、其直接绕过/回归及已授权测试范围内 scoped clean”。保留的中文前缀通用名称、含下划线/真实材料尾部仍可能按名称识别，是明确的保守取舍，不宣称自然语言零歧义。需如实记录：核心初始实现及最早一轮独立复审后的首批修订并非全部测试先行，其后才补齐失败复现并持续按 RED→GREEN 收敛；`red_detection_refinements.log` 的 5 个失败子例（Oxford/中文逗号加连词、数字中文表名）与 `red_detection_alternative.log` 的 3 个失败子例（中文“或/或者”）修正后，11 项中间版通过；`final5_detection.log` 后独立复审又报普通空格表名漏检及 `注意!A1` 类误报，`red_detection_review2.log` 9 个失败子例先复现，修订后 `final6_detection.log` 的 13 项通过。随后复审直接复现任意 `…表!`/无边界英文前缀误报（如 `填表! A1`、`not a sheet! A1`）及 `数据表_v2! A1` 类空格漏检：`red_detection_review3.log` 11 个失败子例，收窄显式前缀至 `final6`；下一轮复审复现 `数据表明!`/`工作表明!` 等连续汉语误报及 `Workbook__Config! A1`、`workbook._Config! A1` 等连接符空格漏检：`red_detection_review4.log` 14 个失败子例，修订为 `final7_detection.log` 14 项通过；随后自查发现放宽连接符会把 `sheet...! A1`/`工作簿--! A1` 及中文动词内嵌 `读取工作表! A1` 再次误认，先落入 `red_detection_review4b.log` 6 个失败子例，再加“连接符后须有实际名称字符、中文裸前缀须在边界”后 `final8_detection.log` 14 项全绿。随后独立复审在最终版上直接复现两类剩余缺陷：① 中文显式前缀接数字/ASCII 起步后缀时仍无分隔吞入汉语谓语（如 `数据表2表明! A1消息`、`工作表Config显示! B2消息`、`工作表与数据表2显示! A1消息`）；② 英文显式路径漏掉单独尾随下划线 `Sheet_!`、`Workbook_!`、`Workbook_.-!`，而带动作/紧贴形式已通过，存在不一致。按同一根因检查还复现英文 ASCII 起步与紧贴通用名的同类问题（`Sheet1显示!`、`Workbook1表明!`、`WorksheetConfig显示!`、`配置2表明!A1消息`、`参数2显示!B2消息`）。先写 `red_detection_review5.log`：16 项中 14 个列明子例失败；再将英文/中文显式与通用 ASCII 起步后缀统一为“ASCII 结构，只有显式连接符后才直接续写汉字”，下划线明确为标识符材料，仍保留汉字起始后缀 `workbook配置!`、`Workbook配置!`、显式分隔混写 `工作表Config_配置!`、`Sheet1_说明!` 与通用 `配置2!B2`。修订后 `final9_detection.log` 16 项全绿，`matrix_final9.py`/`matrix_final9.log` 143 例零失败。此后复审继续先复现再修：① final9 上复现前导连接符/下划线后的 ASCII 标识符吞汉语谓语（`Workbook_Config显示! A1`、`工作表_Config显示! B2`、紧贴 `配置_Config显示!A1`）及显式结构化名称 `!` 前空白的漏检；`red_detection_review6.log` 的 18 个失败子例先 RED，final10 将前导连接符/下划线后的 ASCII 主体递归按同一首汉字边界处理、显式结构化名称允许 `!` 前空白而通用仍紧贴，`final10_detection.log` 18 项全绿、`matrix_final10.py` 174 例零失败。② final10 上复现完整英文复数回退末尾大写 `S` 为名称后缀（`SHEETS! A1`、`WORKBOOKS! A1`、`sheetS! A1`）及通用紧贴支的 `sheets!A1`/`Sheets!取 A1`；`red_detection_review7.log` 14 个负例失败，final11 加显式回退守卫与通用整词守卫，19 项全绿、矩阵 197 例零失败。③ final11 上复现完整复数加纯点/横线再感叹号可绕过（`SHEETS...! A1`、`WORKBOOKS...! A1`、`sheets--!A1`、`Sheets...!取 A1`）；`red_detection_review8.log` 15 个负例失败，final12 将仅由 `.`/`-` 构成的纯标点串纳入边界，下划线及真实后续名称材料保留，`final12_detection.log` 19 项全绿、`matrix_final12.log` 216 例零失败。final10/final11 的独立复审发现均记录为子代理评审发现，不代替用户验收；最终 hash `8ac169e9…` 的复审结论为 scoped clean。所有测试、探针和日志均在工程外，未改忽略目录旧测试。新来源语义 24 项通过（`final12_provenance.log`；合成原始状态/合并/真实聚合投影/报告、安全摘要与 Excel；不调用真实模型）；自 final9 后仅改 `detection.py`，最终来源层文件与 final8/final9 一致。其中补测两组真实解析器状态口径：①“已核实规范引用 + 仅未附外部文件”返回 `partial`，②缺失只在 explanatory/referential 引用时返回 `none` 或与已核实规范引用并存时返回 `resolved`。修复前这些状态未被识别，修复后单位上下文、实际聚合投影与安全报告均保留原状态和已核实证据、仅把缺文件列为中性来源说明，全票 covered 可过门控；单独的 partial 引用、规范缺失却伪称 resolved/none 的不一致形态仍阻断。
2. 最终外部基线 A1 六脚本 52 项、继承九脚本 141 项全部通过（共 15 脚本 193 项，分别落于 `final12_test_*.log`）。既有 `reference_tests` 相关 11 模块最终复跑 `final12_reference_tests.log`：7 模块共 121 项通过；另 4 模块共 170 项内 152 项通过、18 个失败项。HEAD 独立副本复现其中 17 项既有失败（aggregate_gate 2、resolver_inheritance 5、inheritance_report 8、inherited_match_clues 2），与本次修改无关，不顺手修。唯一新增不一致是 `resolver_inheritance.test_own_detection_failure_or_anchor_link_skips_inheritance` 的旧夹具 `A1消息…` 依赖裸 `A1` 被误当坐标从而“自有检测失败”；层一移除该误判后它正确进入章节继承，属于批准的新语义，不是生产回退。该既有忽略目录中的旧测试未改动，不能宣称全套绿色。
3. 真实任务只读重放 `C:/tmp/icd_ref_fix/detection_replay_final12.txt`：任务 A 16 条需求旧 31 个伪坐标在新检测下归零（该任务不再检出任何引用）；任务 B 10 条需求仍恰好保留 6 条真实 `file_alias` 规范引用（对应 `main:0..5`），未产生 `cell_range` 或丢失真实文件引用。未打开大型原始文档或附件，未读取真实环境/密钥。
4. 真实产物投影 `C:/tmp/icd_ref_fix/actual_provenance_replay.json`（最终 `final12_probe_stdout.log` 重跑，结构断言见 `final12_projection_invariants.log`）：B 的 `main:0..5` 六条真实缺文件上下文均为 `provenance_only_missing=true`、原始状态 `missing` 保留、`critical_unresolved=false`、`model_gaps=[]`、`report_gaps=[]`、`gap_codes=[]`、仅中性来源说明，且提示包含共享实质判断政策；`main:6..9` 无引用需求不增加来源说明。条件式纯门控核对：6 条真实来源上下文在全票 covered 时得 covered；任一带 needs_review 得 needs_review；任一 inconsistent 得 inconsistent。这只是后端规则回放，不是新投票。A 的旧落盘 resolution 仍有旧伪引用，重新投影旧记录不会修复；新检测回放本身已无伪引用，但需新运行才生成新上下文/裁判结果；旧落盘任务结果未被改写。
5. 最终静态核验：七个生产模块按 Python 3.11 `ast.parse` 成功；两个新增文件换行/尾随空白核验通过；`git diff --check` 退出码 0（仅既有 `docs/development/debug-log.md` 的 LF/CRLF 提示，无空白错误）；没有暂存、提交、部署或改动真实配置。

#### 遗留问题与下一步

1. **尚未验证真实模型行为改变**：没有付费/内网模型调用或新任务端到端验收。旧任务数字是修复前事实；新规则下实际能增加多少已覆盖取决于新原始判断是否真正按实质依赖纠正。建议用户重启/部署获授权的代码版本后重新运行上述两类代表任务，观察原始裁判与复查是否不再只凭缺文件投 needs_review，并保留真实矛盾。
2. **语法收紧的保守取舍**：自然语言没有零歧义；例如带汉字前缀的通用混合名称（如 `这些sheets...!取 A1`）仍可能识别为结构化名称，显式/通用名称一旦含下划线或连接符后的真实名称材料也保留宽尾部。任意特殊名称可用引号明确标注。这些取舍不得为追求数量继续扩大到词表或改动其他引用类型；真名噪声减少不等于自动已覆盖。
3. 任务 B 的 `REV0006` 另有一路原始模型输出（qwen3.6）状态为 `inconsistent`，但正文摇摆并总结为需要复查，属于模型输出自洽性/复查问题，不在后端缺失门控内强行改判；其原始票不会被本次修复自动提升。任务 A 尚有独立匹配候选待确认项。本次不修改这些模块，不承诺所有待确认都转已覆盖。
4. 既有 17 项参考测试失败与本次 1 项过期夹具预期保持透明；本次改动仍未提交、未部署，由用户确认后决定提交与真实复跑。

### BUG-20261231-001：F3 冻结反向裁判路径未上报逐需求进度，前端只显示阶段

#### 状态与关联

- 状态：已验证修复（工程外单元测试、真实 F3-04 阶段的隔离集成测试、实际前端解析器和生产构建通过；尚未在真实模型新任务中做浏览器端到端验收）。
- 发现日期：2026-12-31，用户反馈多智能体裁判过程中前端似乎不显示具体进度。
- 关联：F3-04 提交 `d5ed75e` 引入的冻结反向裁判尾段；排查时分支 HEAD 为 `d8b1f39`。本次只修复进度观测及启动横幅兼容，不改裁判核心或旧任务产物。

#### 问题现象

带冻结快照的新反向任务进入 Step 4 后仍显示裁判阶段及计时，但不再提供逐案完成数／总数、快速判断的逐项与近期状态、逐裁判实例结果、由完成时间计算的预计剩余时间，以及裁判模型列表。前端状态与日志轮询未失效。

#### 原因定位与复现边界

1. 旧 `_judge_with_degradation` 每完成一案调用 `report_progress(case_index=…, case_total=…)` 并输出 `[multi] … (n/total) {实例: 状态}`，启动横幅使用 `providers=`。F3-04 的 `run_reverse_pipeline` 对带快照任务改走 `_run_frozen_reverse_tail`，调用 `run_fast_judge_stage`；新尾段只上报通用阶段，未提供逐案计数字段，也未传入该阶段已经支持的 `on_result`。阶段自身不打印旧格式的完成行，启动横幅实际输出 `candidates=`。
2. `parseJobProgress` 原本只识别 `providers=` 的启动横幅，逐案条目和预计剩余时间依赖 `[multi]` 语义行；因此新路径日志只能回落为通用阶段展示。这是 F3-04 接线遗漏，不是轮询或 `d8b1f39` 引入。
3. 阶段在裁决成功且整套决定持久化，或从已有决定恢复后，于驱动线程调用 `on_result(index, case, multi_result)`。它把回调抛出的异常记作独立裁判失败并中止阶段，所以进度观测必须在自己的边界隔离普通异常。冻结路径的 `MultiJudgeResult.judgments` 只含实际采用的有效成功结果；配置候选及 `failures` 是审计信息，不能当作已采用结果展示。K=0 是成功提交的保守完成结果，不是一次有效模型成功。

#### 最小修复与修改文件

1. `backend/app/v4/pipeline.py`：新增 `_FrozenJudgeProgress` 尽力观测器。启动时沿用原通用进度上报并补 `case_index=0`、`case_total=len(cases)`，沿用 `force_flush=True` 让跨进程状态读取立即看到分母。回调按 `case_id` 防重复，按实际交付顺序递增计数；上报结构化 `case_index/case_total`，同时向日志输出既有格式的 `[multi]` 行，状态映射只取实际采用的 `judgments[*].coverage_status`。进度上报和摘要打印分别捕获普通异常，外层再隔离回调普通异常；不吞 `BaseException`，不向日志输出失败原因、原始响应或密钥，也不修改阶段实现。
2. 同文件 `_run_frozen_reverse_tail`：创建观测器，并把 `judge_progress.on_result` 传给 `run_fast_judge_stage(on_result=…)`。调度、竞态、准入、票数门槛、采用顺序、恢复、报告、API 字段和前端请求均未改。
3. `frontend/src/components/progress/parseJobProgress.ts`：启动横幅正则由仅 `providers=` 扩为 `(providers|candidates)=`，捕获组不变；复用既有 `[multi]` 解析、计数与展示逻辑，旧 `providers=` 保持兼容。
4. `CHANGELOG.md`、本记录同步。无仓库内新增或删除文件，无运行时旧任务改写；新增的核验脚本和日志全部在工程外。

#### 验证方式

在仓库根目录的 Git Bash 中使用本机 Python 3.14.5 与 Node v24.16.0，Python 均带 `PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 PYTHONIOENCODING=utf-8`，输出落盘 `C:/tmp/icd_progress_fix/`：

```text
/c/Python314/python C:/tmp/icd_progress_fix/test_frozen_judge_progress.py
node C:/tmp/icd_progress_fix/test_progress_parser.cjs
/c/Python314/python C:/tmp/icd_progress_fix/test_frozen_judge_integration.py
npm --prefix frontend run build
PYTHONPATH=backend /c/Python314/python C:/tmp/icd_fast3_tests/test_step4_adapter.py
PYTHONPATH=backend /c/Python314/python C:/tmp/icd_fast3_tests/test_step4_production_wiring.py
PYTHONPATH=backend /c/Python314/python C:/tmp/icd_fast3_tests/test_step4_e2e_wiring.py
PYTHONPATH=backend /c/Python314/python /c/tmp/icd_fast3_tests/test_runtime_boundary.py
```

#### 验证结果

1. 后端专项先 RED 后 GREEN：修复前 `red_backend.log` 3 项全失败（未传回调、启动 `case_index` 缺失）；修复后 `green_unit_backend.log` 3/3 通过，覆盖启动清单落盘、乱序完成计数 `[1,2,2,3]`（含重复交付去重）、仅输出实际采用状态、K=0 输出 `{}`，以及进度／摘要异常不影响后续计数。
2. 前端实际解析器先 RED 后 GREEN：`red_frontend.log` 4 项中 2 项失败（`candidates=` 分母缺失、冻结路径完整进度未形成）；`green_unit_frontend.log` 4/4 通过，覆盖启动分母、完成矩阵、近期结果、完成时间采集、实际采用状态、K=0 回退文案、中间持久化日志不重复计数、旧 `providers=` 兼容。
3. 真实阶段隔离集成 `integration_green.log` 2/2 通过（0.446 秒）。仅注入发明的案例、快照、临时任务目录和假模型客户端，阶段及本次观测器跑真实代码。首次 3 案各 3 个假候选均通过真实提交路径，收到 3 次回调、计数 `[1,2,3]`、总数 3，每案决定标记已存在且 9 次假调用有记录；换新 Job 从同一临时输出恢复时假调用为零、结果与首次相同、仍逐案收到 `[1,2,3]` 并打印 3 条摘要。另注入进度上报 `OSError` 后，启动及后续 3 次回调均被尝试，真实阶段仍返回 3 案全采用结果、9 次假调用完成、3 条摘要齐备，证明观测异常不成为裁判失败。
4. `npm --prefix frontend run build`（`tsc && vite build`）退出 0，2291 个模块转换并产出 `frontend/dist`；仅有既有单 chunk 大于 500 kB 的提示，无类型或构建错误。后端 `pipeline.py` 另以 Python 3.11 语法模式 `ast.parse` 成功。
5. 工程外既有回归：Step 4 适配器 67/67、生产接线 28/28 通过。旧 `test_step4_e2e_wiring.py` 15 项中 11 通过、4 失败；三处仍断言旧版应有 6 个 xlsx（实际当前输出 4 个），一处仍要求旧的三份单模型文件名。旧 `test_runtime_boundary.py` 6 项中 5 通过、1 个静态源码断言仍要求 `coverage.py` 使用旧 `select_judges(requested, mock=mock)` 签名。用 `git archive HEAD backend/app` 导出到工程外 `C:/tmp/icd_progress_fix/baseline_head`，确认导入的是其中未含本次改动的 `pipeline.py`，复跑得到完全相同的 E2E 4 项及边界测试 1 项失败（`baseline_head_step4_e2e.log`、`baseline_head_runtime_boundary.log`）；属于既有脚本预期滞后，不顺手修改忽略目录旧测试或无关源码。`git diff --check` 退出 0。

#### 遗留问题与下一步

1. 尚未验证真实模型、真实运行中任务及浏览器点击验收；本次证据为假客户端隔离集成、实际 TypeScript 解析器与构建。建议由用户审阅改动并在实际运行的新反向冻结任务中确认逐案数字和日志滚动显示；已完成的旧任务不补写进度。
2. 旧外部回归里的 4 项 E2E 预期和 1 项静态签名断言与 HEAD 基线一致，不属本次范围，未修复也不宣称全套回归绿色。本次未暂存、提交、推送或部署。
