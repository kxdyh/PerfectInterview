# PerfectInterview

中文 AI 模拟面试工具。上传简历后，可以进行实时语音面试，查看单题评分和整场复盘。系统会从公开面经中提炼考点，并结合简历里的项目模块、做法和技术取舍生成追问。

## 本地启动

需要 Python 3.10 或更新版本、麦克风，以及文本模型与语音生成模型的 API Key。

1. 将根目录的 .env.example 复制为 .env，填入 DASHSCOPE_API_KEY。
2. 在 Windows 上双击 start.bat。启动脚本会准备虚拟环境、安装依赖，并在浏览器中打开面试页面。
3. 默认地址为 http://127.0.0.1:3001/web/。端口占用时，可以在 .env 中调整 APP_PORT。

## Docker 一键启动

先启动 Docker Desktop 的 Linux 容器引擎。将 `.env.example` 复制为 `.env`，填入 `DASHSCOPE_API_KEY`，然后双击 `start-docker.bat`。脚本会构建镜像、创建数据卷、等待健康检查通过，并打开浏览器。

也可以在项目目录运行 `docker compose up -d --build --wait`，然后打开 [面试页面](http://127.0.0.1:3003/web/)。可在 `.env` 中调整 `PERFECTINTERVIEW_DOCKER_PORT` 和采集时区 `PERFECTINTERVIEW_TIMEZONE`。

运行 `docker compose down` 可停止服务。SQLite 题库保存在 `interview-data` 数据卷中，下次启动会继续使用。

使用 Docker 版上传旧版 `.doc` 简历前，请先另存为 `.docx` 或 PDF。

## 面经题库

首次启动会在 data/interview-bank.sqlite3 初始化题库。在网页的「面经采集」页可以设置采集标签并手动同步。同步从公开文章提炼口语题，保存题文、考点、难度和来源链接。文章片段用于提炼，原帖全文不写入数据库。

站点专用解析未提取到可用片段时，采集器会用 Trafilatura 补读同一份 HTML。文章仍需通过发布日期、标签和面经相关性筛选。

采集器用 Protego 读取 robots.txt，同一站点串行请求，并按响应速度与站点声明的访问频率调节间隔。遇到 HTTP 429 或 503 会遵循 `Retry-After`，缺少有效时间时冷却 30 分钟。站点入口返回 HTTP 403，或收到 Cloudflare、AWS WAF 的明确验证响应时，默认冷却 6 小时。普通单篇文章返回 HTTP 403 时跳过该篇。冷却期限写入本地题库，到期后由后续采集继续处理。网页会显示各站点的补读数量和冷却期限。

真实密钥保存在本地 .env，题库保存在本地 data 目录。Git 会忽略这两个路径。

## 开源许可

本项目采用 MIT 许可证。详见 [LICENSE](LICENSE)。
