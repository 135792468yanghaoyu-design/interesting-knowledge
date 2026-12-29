# 📚 每日权威趣味文献雷达 (Daily Paper Radar)

一个**零第三方依赖（纯 Python 3.11+ 标准库）**、全自动云端运行的每日文献雷达脚本：
每天早上定时搜寻全球四大领域最新、最权威、最有意思的前沿论文，调用**国内免代理免费大模型 API**（智谱 GLM-4-Flash / 硅基流动免费模型，支持多引擎自动故障切换）筛选并生成通俗严谨的中文概括，同时自动更新你的**专属文献日报网页（GitHub Pages）**并推送到**微信 / 飞书 / 钉钉 / 企业微信 / 邮箱**，每篇都附带**原文直达链接与免费全文/PDF 链接**！

---

## ✨ 核心亮点

1. **四大权威文献赛道全覆盖**（全部免费官方公开接口，无需学术抓取付费 key）：
   - **综合顶刊**：*Nature*、*Science*、*Cell*、*PNAS*、*Nature Human Behaviour*、*Science Advances*、*Nature Communications*（Crossref API + 官方 RSS + OpenAlex/Europe PMC 自动补全摘要与免费 OA 全文链接）
   - **AI 与计算机**：Hugging Face Daily Papers（带社区点赞热度与 GitHub 代码链接）+ arXiv 最新论文（`cs.AI` / `cs.LG` / `cs.CL` / `cs.CV` / `cs.RO`）
   - **生命与医学**：PubMed 官方 E-utilities 直抓 *Nature* / *Science* / *Cell* / *Lancet* / *NEJM* / *JAMA* / *BMJ* / *Nature Medicine* 等，自动提取 PMC 免费全文链接
   - **自定义跨学科探索**：心理与认知、物理天文、材料能源、历史演化等（OpenAlex 主源 + Europe PMC / Crossref 双重自动回退），可在 [`config.toml`](./config.toml) 里随时增减任何你感兴趣的关键词！
2. **优先国内免代理免费 AI，支持自动回退**：
   - 首选 **智谱 BigModel** 长期免费模型 `glm-4-flash`（也支持更新的 `glm-4.7-flash`）
   - 备选 **硅基流动 SiliconFlow** 免费开源模型 `Qwen/Qwen2.5-7B-Instruct`（也支持 `Qwen/Qwen3-8B` / `THUDM/glm-4-9b-chat`）
   - 兼容任意 OpenAI 格式免费平台（魔搭 ModelScope、通义百炼、Groq、OpenRouter 等）
   - 如果同时配置了两个免费 Key，其中一个遇到限流或波动会自动无缝切换到下一个！
3. **两阶段 AI 智能筛选 + 防幻觉深度概括**：
   - 第一阶段像主编一样综合“权威度 + 趣味度”打分，并强制保证四个赛道雨露均沾、历史 180 天不重复推送；
   - 第二阶段输出**中文吸睛标题、一句话亮点、核心概括、为什么有意思、标签**，严格约束只基于原文标题与摘要概括，绝不编造实验数据。
4. **推送直达阅读 + 免费静态文献网站**：
   - 支持 **微信（Server酱 / PushPlus）、飞书机器人、钉钉机器人、企业微信机器人、QQ/163/Gmail 邮件、Telegram、iOS Bark**（填哪几个 Secret 就推送到哪几个）；
   - 每次推送都自带 **网页版今日日报直达链接** + 每篇论文的 **📖 直达原文 / 📄 免费全文 PDF / 💻 代码项目** 按钮；
   - 自动生成 `docs/index.html`（支持暗黑模式、赛道筛选、关键词搜索、历史日期回顾、RSS 订阅），一键开启 GitHub Pages 即可拥有自己的每日文献网站！

---

## 🚀 5 分钟免费部署到 GitHub Actions（电脑关机也每天自动推！）

### 第 1 步：免费申请一个国内大模型 API Key（1 分钟，免代理）

推荐以下两个免费平台任选其一（**两个都填更稳，自动互相备用**）：
- **智谱 BigModel（强烈推荐）**：前往 [open.bigmodel.cn](https://open.bigmodel.cn/) 注册登录 → 右上角“API 密钥”新建一个 Key → 记作 `ZHIPU_API_KEY`（`glm-4-flash` 免费调用）。
- **硅基流动 SiliconFlow**：前往 [cloud.siliconflow.cn](https://cloud.siliconflow.cn/) 注册登录 → 左侧“API 密钥”新建 Key → 记作 `SILICONFLOW_API_KEY`（`Qwen/Qwen2.5-7B-Instruct` 等免费模型直连稳定）。

### 第 2 步：选一个你最顺手的推送渠道（1 分钟）

任选下面**任意一种**即可（也可以同时配多个）：
- **微信直接收（最省事）**：
  - [PushPlus](https://www.pushplus.plus/) 微信扫码登录获取 `Token` → 记作 `PUSHPLUS_TOKEN`（微信里直接看排版精美的 HTML 卡片和直达链接！）
  - 或 [Server酱](https://sct.ftqq.com/) 获取 `SendKey` → 记作 `SERVERCHAN_SENDKEY`
- **飞书 / 钉钉 / 企业微信群**：建一个只有你自己的群 → 添加“自定义机器人” → 复制 Webhook 地址（`FEISHU_WEBHOOK_URL` / `DINGTALK_WEBHOOK_URL` / `WECOM_WEBHOOK_URL`）。
- **QQ 邮箱 / 163 邮箱**：在邮箱设置开启 SMTP 获取授权码，配置 `SMTP_HOST`（QQ 邮箱填 `smtp.qq.com`）、`SMTP_PORT`（`465`）、`SMTP_USER`（你的邮箱）、`SMTP_PASS`（授权码）、`EMAIL_TO`（收件邮箱）。

### 第 3 步：上传本目录到你的 GitHub 仓库

1. 在 GitHub 上新建一个仓库（公开或私有均可；若想免费开启 GitHub Pages 网页版，建议建**公开仓库 Public**）。
2. 将本项目全部文件推送到该仓库的 `main` 分支。

### 第 4 步：在 GitHub 填入 Secrets 并开启网页版

1. 进入仓库页面 → **Settings** → **Secrets and variables** → **Actions** → 点击 **New repository secret**，添加你刚准备好的密钥（至少 1 个 AI Key + 1 个推送渠道密钥）：
   - 免费 AI：`ZHIPU_API_KEY` 和/或 `SILICONFLOW_API_KEY`
   - 推送渠道（任选）：例如 `PUSHPLUS_TOKEN`、`SERVERCHAN_SENDKEY`、`FEISHU_WEBHOOK_URL`、`DINGTALK_WEBHOOK_URL`、`WECOM_WEBHOOK_URL` 或 `SMTP_*`
2. （强烈推荐，免费生成可直达的文献网站）进入仓库 **Settings** → **Pages**：
   - **Build and deployment → Source** 选 **Deploy from a branch**
   - **Branch** 选 `main`，目录选 **`/docs`**，点击 **Save**。
   - 几分钟后就会生成你的专属网址 `https://<你的用户名>.github.io/<仓库名>/`，脚本在 GitHub Actions 运行时会自动把这个链接附在每天的推送消息顶部！
3. 确保工作流有写入权限：进入 **Settings** → **Actions** → **General** → 底部 **Workflow permissions** 勾选 **Read and write permissions** → 点击 **Save**。

### 第 5 步：立即手动试跑一次！

进入仓库的 **Actions** 标签页 → 左侧选择 **每日权威趣味文献雷达 (Daily Paper Radar)** → 点击右上角 **Run workflow** → 等待约 1 分钟，就能收到你的第一份权威趣味文献推送啦！
之后无需任何操作，**每天北京时间早上 08:00**（可在 [`.github/workflows/daily_digest.yml`](./.github/workflows/daily_digest.yml) 调整 cron 时间）GitHub 云端会自动为你搜寻、概括、更新网页并推送。

---

## 🌐 对外公开访问与国内高速访问（免费托管）

本项目自带完整的静态网站输出（`docs/` 目录），**不需要购买服务器**，任何人打开链接就能像逛科技杂志一样浏览每日精选、筛选领域、翻看往期归档、收藏论文与一键分享：

1. **最省事（内置）：GitHub Pages（完全免费）**
   - 仓库设为 Public，在 `Settings → Pages` 中选 `main` 分支的 `/docs` 目录保存即可上线。
   - 公开访问地址：`https://<你的用户名>.github.io/<仓库名>/`
2. **国内打开更快（推荐）：Cloudflare Pages 或 腾讯云 EdgeOne Pages（免费）**
   - 如果你的朋友在国内直接打开 `github.io` 偶尔较慢，可以直接免费绑定同一个 GitHub 仓库：
     - **Cloudflare Pages**（`pages.cloudflare.com`）或 **腾讯云 EdgeOne Pages** → 导入你的 GitHub 仓库 → 构建命令留空、输出目录填 `docs` → 部署即可！
   - 每次 GitHub Actions 每天更新 `docs/` 后，网站会自动秒级同步更新；若用了自定义域名，在 GitHub Secrets 里填一个 `SITE_URL=https://你的域名/`，推送里的链接也会同步变成你的新网址！

---

## 💻 本地运行与调试

本项目无需安装任何 pip 包（Python 3.11+ 直接运行）：

```powershell
# 1. 复制环境变量示例文件并填入你的免费 AI Key 与推送配置
Copy-Item .env.example .env

# 2. 试运行（抓取 + AI 概括 + 生成 docs/index.html，不发送推送、不写入历史去重库）
python run.py --dry-run

# 3. 无 API Key 先测试抓数与页面排版
python run.py --dry-run --no-ai

# 4. 完整运行（包含推送与去重存档）
python run.py
```

运行完成后，直接双击打开 `docs/index.html` 即可在本地浏览器预览今日精选文献页面！

---

## 🛠️ 自定义偏好

打开 [`config.toml`](./config.toml)，你可以随时修改：
- `daily_pick_count`：每天精选多少篇（默认 8 篇）
- `[ai]`：调整免费模型（例如升级为智谱 `glm-4.7-flash` 或硅基流动 `Qwen/Qwen3-8B`）
- `[sources.top_journals]`：增减你关注的顶级期刊 ISSN 与 RSS
- `[sources.ai_cs]`：调整 arXiv 分类（如增加 `cs.CR` 安全、`cs.HC` 人机交互等）
- `[sources.life_med]`：调整 PubMed 监测期刊清单
- `[[sources.custom_topics.topics]]`：自由添加任何你热爱的领域与英文关键词！

---

## 📁 目录结构

```text
├── config.toml                         # 期刊、学科、关键词与免费 AI 配置文件
├── .env.example                        # 密钥与推送渠道环境变量模板
├── run.py                              # 一键运行入口
├── .github/workflows/daily_digest.yml  # GitHub Actions 每日定时云端工作流
├── src/
│   ├── main.py                         # 完整流水线调度
│   ├── config.py                       # TOML & .env 配置读取
│   ├── models.py                       # 文献数据结构与去重指纹
│   ├── http_client.py                  # 标准库重试 HTTP 客户端与摘要清洗
│   ├── dedup.py                        # 跨源合并、180天历史去重与均衡抽样
│   ├── ai_client.py                    # 智谱/硅基流动多引擎自动回退客户端
│   ├── curator.py                      # 两阶段 AI 趣味+权威评选与中文概括
│   ├── renderer.py                     # 静态网站(docs/index.html)、Markdown、RSS 渲染
│   ├── notifier.py                     # 微信/飞书/钉钉/企业微信/邮件/TG/Bark 推送
│   └── sources/                        # 四大权威赛道抓取器
├── archive/                            # 每日 Markdown 归档（运行后自动生成）
├── data/                               # 每日结构化 JSON 与去重历史（运行后自动生成）
├── docs/                               # GitHub Pages 静态文献网站（运行后自动生成）
└── tests/                              # 自动化单元测试
```
