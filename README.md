# PerfectInterview

中文 AI 模拟面试工具。上传简历后，可以进行实时语音面试，查看单题评分和整场复盘。

## 面试流程

1. 自我介绍。面试官邀请候选人用 1–2 分钟介绍经历，说完后手动提交。点击「跳过自我介绍」可直接进入正式提问。
2. 技术面试。默认问 3 道技术基础题，优先选择简历和 JD 都明确提到的技术栈，从八股题库选题，缺题时围绕对应技术补题。技术栈待确认时进入项目追问。
3. 项目追问。围绕简历项目的具体做法、技术取舍和验证过程提问。匹配到公开面经时，结合项目细节改写考点。

## 本地启动

需要 Python 3.10 或更新版本、麦克风，以及文本模型与语音生成模型的 API Key。

1. 将根目录的 .env.example 复制为 .env，填入 DASHSCOPE_API_KEY。
2. 在 Windows 上双击 start.bat。启动脚本会准备虚拟环境、安装依赖，并在浏览器中打开面试页面。
3. 默认地址为 http://127.0.0.1:3001/web/。端口占用时，可以在 .env 中调整 APP_PORT。

## Docker 一键启动

先启动 Docker Desktop 的 Linux 容器引擎。将 `.env.example` 复制为 `.env`，填入 `DASHSCOPE_API_KEY`，然后双击 `start-docker.bat`。脚本会构建镜像、创建数据卷、等待健康检查通过，并打开浏览器。

也可以在项目目录运行 `docker compose up -d --build --wait`，然后打开 [面试页面](http://127.0.0.1:3003/web/)。可在 `.env` 中调整 `PERFECTINTERVIEW_DOCKER_PORT` 和采集时区 `PERFECTINTERVIEW_TIMEZONE`。

运行 `docker compose down` 可停止服务。SQLite 题库和面试记录保存在 `interview-data` 数据卷中，容器重建或项目升级后仍会保留。备份或迁移时应一起保留该数据卷。

使用 Docker 版上传旧版 `.doc` 简历前，请先另存为 `.docx` 或 PDF。

## 面试题库与采集

首次启动会在 `data/interview-bank.sqlite3` 初始化题库。旧版题库升级时，原有收录归入面经，八股题中的面试经过叙述会自动清理。网页「题库采集」可用同一组标签更新两类题目，也可以只采集八股。服务运行时的每日同步会按标签采集两类题目。

- 面经采集近一年的公开文章和讨论，使用百炼提炼考点，保存题文、考点、难度和来源链接。
- 八股采集复用牛客、思否、掘金、博客园、CSDN、DEV 的公开索引，并回访题库中已收录的面经。先按标签提取正文里可独立作答的技术题，再用模型改写成简洁、独立的口语题并保留考点和来源链接。经典题可从较早的社区文章中收录。
- 开源题集和官方文档补充八股，包括 JavaGuide、Front End Interview Handbook、Go 和 Python 官方 FAQ、LangChain 文档及微软的 RAG 教程。各题链接指向原文，来源资料遵循各自许可。
- 单独运行 `python apps/server/sync_interview_bank.py --category technical` 可采集八股。每次最多回访 72 个社区候选页面，未处理的来源留到下次，`--limit` 可调整回访上限。

两类采集均只入库题文与来源信息。题库页面可按题型、领域和难度筛选。

面试记录默认写入 `data/interview-sessions.sqlite3`，每次创建会话、提交回答、评分或结束面试时更新。服务重启后会自动恢复已保存的会话。设置 `INTERVIEW_SESSION_PATH` 可调整数据库位置。

站点专用解析未提取到可用片段时，采集器会用 Trafilatura 补读同一份 HTML。文章仍需通过发布日期、标签和面经相关性筛选。

采集器用 Protego 读取 robots.txt，同一站点串行请求，并按响应速度与站点声明的访问频率调节间隔。遇到 HTTP 429 或 503 会遵循 `Retry-After`，缺少有效时间时冷却 30 分钟。站点入口返回 HTTP 403，或收到 Cloudflare、AWS WAF 的明确验证响应时，默认冷却 6 小时。普通单篇文章返回 HTTP 403 时跳过该篇。冷却期限写入本地题库，到期后由后续采集继续处理。网页会显示各站点的补读数量和冷却期限。

真实密钥保存在本地 .env，题库保存在本地 data 目录。Git 会忽略这两个路径。

## 开源许可

本项目采用 MIT 许可证。详见 [LICENSE](LICENSE)。
