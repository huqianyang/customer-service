# 在线教育智能客服系统（edu-customer-service）

尚硅谷 AI 全能开发课程的实战作业：按老师的最新三服务架构，重做旧项目"客服-教育"。

## 必读文档（开始任何模块前先读相关部分）

| 文档 | 用途 |
|---|---|
| `docs/开发计划.md` | **按这里的模块编号一个一个做**；末尾有进度记录表 |
| `docs/PRD.md` | 做什么、为什么、已确认事项 |
| `docs/spec/01-架构设计.md` | 子工程划分、目录结构、配置项、通信、权限、与老师代码的差异 |
| `docs/spec/02-接口规格.md` | 全部接口的路径、字段、错误码 |
| `docs/spec/03-数据库设计.md` | 全部表、索引、种子数据（含固定 ID 场景） |
| `docs/spec/04-状态机与业务规则.md` | 状态流转表、退费规则 |
| `docs/spec/05-智能体规格.md` | 提示词、技能、工具、页面动作、护栏 |
| `docs/spec/06-测试规格.md` | 每个模块的验收用例编号（U-/A-/F-/E-） |
| `docs/prototype/index.html` | 前端原型图（浏览器打开） |
| `docs/knowledge/*.pdf` | 知识库规则文档（自编），`make_pdfs.py` 可重新生成 |

文档与代码冲突时以 SPEC 为准；发现 SPEC 本身有问题，先告诉用户，商量后再改 SPEC 和代码。

## 参考代码（照着写）

| 子工程 | 参考 |
|---|---|
| edu-service | `D:\huqianyang\尚硅谷ai全能开发20260831\WH20260831\03_大模型_电商小二项目\02_information\后端电商服务部署\ecommerce-service` |
| customer-service | `D:\huqianyang\尚硅谷ai全能开发20260831\workspace\teacher_customer_0831` |
| ai-service | `D:\huqianyang\尚硅谷ai全能开发20260831\workspace\teacher_ai-service` |
| 前端参考 | `D:\huqianyang\尚硅谷ai全能开发20260831\WH20260831\03_大模型_电商小二项目\02_information\frontend\frontend`（只参考，页面以原型图为准） |
| 种子 CSV | `D:\huqianyang\尚硅谷ai全能开发20260831\WH20260831\电商小二项目_实战\客服-教育\3.代码\edu-data\seeds`（复制 3 个 CSV 到 `edu-service/seeds/`） |

旧项目 `电商小二项目_实战\客服-教育` 的**代码不参考**（架构过时），只用它的 seeds CSV。

老师代码里已知的问题（写的时候要修掉，见 SPEC-01 §8）：内部令牌请求头两端名称不一致；`HandoffService` 的 HTTPException 从 `http.client` 导入；Redis 地址写死；customer-service 默认端口 8001 与业务服务冲突；护栏对只有知识库工具的技能会误判。

## 已定决策（不要再问）

- 三个后端全部 Python（FastAPI + SQLAlchemy 2 + PostgreSQL 16 + Redis），uv 管理，每个子工程独立 `pyproject.toml`。
- 5 个子工程：`edu-service`(:8001)、`customer-service`(:8000)、`ai-service`(:8002)、`user-frontend`(:5173)、`admin-frontend`(:5174)。根目录 `uv init` 生成的 `src/`、`pyproject.toml`、`uv.lock`、`.venv` 在 M0.1 删除。
- **AI 只读**：写操作（退费、取消订单、建工单）只能由前端页面调业务服务；AI 只生成白名单 `page_action` 按钮。
- 业务服务是精简重写版，不迁移旧 edu-data 的经营/风控/组织/题库域（理由见 PRD §1.4）。
- 不做数字人；前端页面可以自行设计，但路径和交互以原型图和 SPEC 为准。
- 大模型 API Key 由用户自己填进 `ai-service/.env`。**不要读取、打印、提交任何 `.env` 内容或密钥。**

## 工作方式

1. **一次只做一个模块**（`docs/开发计划.md` 的 M 编号）。开始前先用几句话说明本模块要做什么、改哪些文件、对照 SPEC 哪一节，然后直接动手。
2. 写代码的同时写本模块的测试；做完要实际运行测试 / 启动服务，把命令和结果给用户看。
3. **不要自行 git 提交**。模块做完后停下，等用户看过代码并确认，再提交（一个模块一个提交，信息如 `M1.6 课程接口`）。
4. 每完成一个模块，在 `docs/开发计划.md` 的进度记录表加一行。
5. 不要跨模块"顺手"做后面的内容；发现前面模块有问题，单独说明。
6. 代码注释、文档、提交信息用中文；新建的文档类文件用中文文件名（如 `部署说明.md`），代码文件用英文名。
7. **代码注释要写详细**，要求见下一节"代码注释规范"。

## 代码注释规范（用户明确要求：注释写详细）

这是学习项目，注释的目标是**用户只看代码和注释就能看懂每一步在做什么、为什么这么做**。风格参照老师代码（`teacher_customer_0831/atguigu/main.py`、`models.py` 里那种逐段解释）。

| 位置 | 要写什么 |
|---|---|
| 文件开头 | 模块文档字符串：这个文件负责什么、在整体架构里的位置、被谁调用、对应 SPEC 哪一节 |
| 类 | 这个类代表什么、主要职责、关键属性含义 |
| 函数 / 方法 | 文档字符串：做什么；每个参数含义；返回值；可能抛出的异常或返回的业务码；对应的 SPEC 规则编号（如"SPEC-04 §5.1 R3"） |
| 关键逻辑 | 行内注释解释**为什么**这么写，而不只是复述代码：如为什么用部分唯一索引、为什么先落库再推送、为什么要 `trust_env=False`、为什么用 `Decimal` |
| 业务规则 | 每条规则旁注明来源（SPEC 编号或 PRD 章节），例如退费判断的 R1–R5 逐条标注 |
| 框架 / 第三方用法 | 第一次出现的 FastAPI 依赖注入、SQLAlchemy 写法、LangChain 中间件、Pydantic 配置等，简要说明它的作用和原理 |
| 配置项 | `settings.py` 每个字段写清含义、单位、默认值为什么这么取 |
| 数据模型 | 每张表、每个字段的业务含义；索引和约束的目的 |
| 测试 | 每个测试函数写明用例编号（如 `A-E-10`）、前置数据、期望结果 |
| 前端 | Vue 组件开头说明页面用途和对应原型页；关键状态、接口调用、WebSocket 处理写注释 |
| 部署文件 | `compose.prod.yml`、`Dockerfile`、`nginx.conf`、部署脚本逐段注释每个配置的作用 |

不需要注释的：`import` 语句、一眼能看懂的赋值。注释必须和代码保持一致，改代码时同步改注释。

## 环境

- Windows 11，默认 PowerShell 5.1（不支持 `&&`），也可用 Git Bash。
- 已装：uv 0.13、Python 3.13、Node 24、Git、Docker Desktop（**使用前需用户启动 Docker Desktop**）。
- 本地 PostgreSQL / Redis 用项目根目录 `compose.yml` 起（M0.2）。

## 服务器（只在每个阶段的"阶段部署"模块使用：M1.13、M2.7、M3.10、M4.9，以及阶段 5）

- 本地先跑通：只部署**已提交并打了 tag** 的版本（`git archive` 打包上传），流程见 `docs/开发计划.md` §10.5；本地未提交的改动不上服务器。

- `ssh root@42.192.76.246`，已配置密钥免密登录。**只用密钥，永远不要使用或索要密码。**
- Ubuntu 24.04，4 核 3.6G，Docker 已装。
- 上面已有 **sub2api**（3 个容器，占 8080）和 **v2raya**（占 2017）在运行：**不要停止、修改或重启它们**，也不要动它们的容器和数据卷。
- **3 个项目各自独立部署**（sub2api、本项目、金融项目）：本项目部署目录 `/opt/edu-customer-service`，编排项目名 `edu`，有自己的 PostgreSQL / Redis / nginx，不连其他项目。阶段 1–3 后端只绑 127.0.0.1:8000/8001/8002，阶段 4 起 nginx 对外开 8010（学员端）、8011（管理端）。
- **防护规则（硬性）**：每个容器设内存上限、日志上限、`restart: unless-stopped`；**禁止** `docker system prune` / `volume prune` / `container prune` / `network prune`；`docker compose down` 只在本项目目录执行且不加 `-v`。详见 `docs/开发计划.md` §10.6。
- 服务器 `.env`（含 API Key）由用户自己在服务器上填写，不进 git、不进部署包。
- 在服务器上执行任何会改变状态的操作（装软件、开端口、启停容器）前，先告诉用户要做什么并得到同意。

## 姊妹项目

金融项目 `D:\huqianyang\尚硅谷ai全能开发20260831\workspace\finance-customer-service` 在本项目完成后开发，会复用本项目的 customer-service、ai-service 框架和前端组件。所以本项目代码要写得通用、领域相关的内容（工具、技能、提示词、页面动作）集中放在固定文件里，方便金融项目替换。
