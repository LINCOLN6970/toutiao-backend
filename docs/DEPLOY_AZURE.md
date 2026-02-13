# 上传到 Azure 部署指南

包含**后端（Azure Functions）**和**前端（Static Web Apps）**两种方式。

---

## 一、后端（toutiao_backend）上传到 Azure Functions

### 方式 A：GitHub Actions 自动部署（推荐）

1. **在 Azure 获取发布配置文件**
   - 打开 [Azure Portal](https://portal.azure.com) → 你的 Function App（如 `toutiao-func-dev`）
   - **配置** → **常规设置** → 将 **SCM 基本验证发布凭据** 设为 **启用** → 保存
   - 回到 **概述** → 点击 **获取发布配置文件**，下载并打开文件，复制全部内容

2. **在 GitHub 添加 Secret**
   - 打开 toutiao_backend 仓库 → **Settings** → **Secrets and variables** → **Actions**
   - **New repository secret**
   - Name: `AZURE_FUNCTIONAPP_PUBLISH_PROFILE`
   - Value: 粘贴刚才复制的发布配置文件内容 → 保存

3. **确认工作流中的函数应用名称**
   - 打开 `.github/workflows/deploy-azure-functions.yml`
   - 将 `AZURE_FUNCTIONAPP_NAME: 'toutiao-func-dev'` 改成你在 Azure 上的函数应用名称（若不同）

4. **推送代码触发部署**
   ```bash
   git add .
   git commit -m "Add Azure deploy workflow"
   git push origin main
   ```
   - 到 GitHub 仓库 **Actions** 页查看运行状态，成功即完成部署。

### 方式 B：本地命令行手动部署

1. 安装 [Azure Functions Core Tools](https://learn.microsoft.com/azure/azure-functions/functions-run-local)
2. 登录 Azure：`az login`
3. 在项目根目录执行：
   ```bash
   cd /Users/lincoln/PycharmProjects/toutiao_backend
   func azure functionapp publish toutiao-func-dev
   ```
   （将 `toutiao-func-dev` 换成你的函数应用名称。）

### 后端在 Azure 上必须配置的环境变量

在 Function App → **配置** → **应用程序设置** 中确保有：

| 名称 | 说明 |
|------|------|
| `ASYNC_DATABASE_URL` | Azure MySQL 连接串，如 `mysql+aiomysql://用户:密码@toutiao-mysql.mysql.database.azure.com:3306/news_app?charset=utf8mb4` |
| Redis 相关 | 若使用 Azure Cache for Redis，配置 `REDIS_URL` 或你代码里读取的变量名 |

部署后接口根地址示例：  
`https://toutiao-func-dev-xxxx.canadacentral-01.azurewebsites.net/api/news/categories`

---

## 二、前端（xwzx-news）上传到 Azure Static Web Apps

### 方式 A：GitHub Actions 自动部署（已配置）

1. **在 GitHub 配置 Static Web Apps 的 Token**
   - Azure Portal → 你的 **Static Web Apps** 资源 → **管理部署令牌**，复制
   - 到 xwzx-news 仓库 → **Settings** → **Secrets and variables** → **Actions**
   - 添加 Secret：Name `AZURE_STATIC_WEB_APPS_API_TOKEN`，Value 为复制的令牌

2. **确认后端地址**
   - 打开 `.env.production`，确认：
     ```bash
     VITE_API_BASE_URL=https://toutiao-func-dev-d2bdehe8d5b6gbf5.canadacentral-01.azurewebsites.net
     ```
   - 若后端地址不同，改成你的 Azure Functions 地址（不要带末尾 `/api`）

3. **推送 main 分支**
   ```bash
   cd "/Users/lincoln/Desktop/Web Development/03-前端项目代码/xwzx-news"
   git add .
   git commit -m "Deploy frontend"
   git push origin main
   ```
   - 推送后 GitHub Actions 会构建并部署到 Azure Static Web Apps。

### 方式 B：本地构建后上传

```bash
cd "/Users/lincoln/Desktop/Web Development/03-前端项目代码/xwzx-news"
npm ci
VITE_API_BASE_URL=https://你的后端地址 npm run build
```

再将 `dist` 目录通过 Azure Portal 的 Static Web Apps **上传** 或 **拖放** 部署。

---

## 三、部署顺序建议

1. 先部署**后端**（Functions + 配置好 MySQL/Redis）并确认接口可访问。
2. 再部署**前端**，并确保 `VITE_API_BASE_URL` 指向该后端地址。
3. 若使用 Azure MySQL，先执行 `scripts/seed_categories.py`（连到 Azure DB）或已在 Azure 上执行过建表/种子数据。

---

## 四、常见问题

- **后端 500 / 无法连接数据库**  
  检查 Function App 的 **应用程序设置** 里 `ASYNC_DATABASE_URL` 是否正确，以及 Azure MySQL 防火墙是否允许 Azure 服务访问。

- **前端请求后端跨域 (CORS)**  
  后端 `main.py` 已配置 `allow_origins=["*"]`，一般无需改；若只允许前端域名，可改为你的 Static Web Apps 地址。

- **GitHub Actions 部署失败**  
  检查 Secret `AZURE_FUNCTIONAPP_PUBLISH_PROFILE` 是否完整粘贴、函数应用名称是否与 workflow 中一致。
