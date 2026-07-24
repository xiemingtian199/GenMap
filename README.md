# GenMap｜产品机会统一无限画布

本地运行的产品机会分析与 AI 创作无限画布。仓库包含可随项目复制的 Windows 运行时；完整下载后无需预装 Python、无需安装依赖，即可启动。

## Windows 一键启动

1. 下载并完整解压仓库，不要只下载单个 `.cmd` 文件。
2. 保留 `runtime-portable` 文件夹。
3. 双击 [Start-GenMap.cmd](./Start-GenMap.cmd)。
4. 浏览器会自动打开 `http://127.0.0.1:3101/`；使用期间保持命令行窗口开启。

若浏览器没有自动打开，手动访问 `http://127.0.0.1:3101/`。

## 密钥与本地数据

在画布的“API 设置”中填写自己的服务商密钥。密钥只写入本机 `API/.env`，被 Git 忽略；仓库仅提供无密钥的 [API/.env.example](./API/.env.example)。

上传素材、生成图片/视频、画布历史、聊天记录及项目输出也被 Git 忽略。因此拉取更新不会将个人作品或密钥上传到远端。

## 包含内容

- 应用源码、静态资源、工作流与测试。
- Windows 便携 Python 3.13 及已验证运行依赖。
- API 配置模板与使用文档。

完整部署说明见 [GITHUB_DEPLOYMENT.md](./GITHUB_DEPLOYMENT.md)。原项目功能说明保留在 [UPSTREAM_README.md](./UPSTREAM_README.md)。

## 非 Windows / 开发启动

安装 Python 3.11–3.13 后，在项目根目录执行：

```bash
python -m pip install -r requirements.txt
python main.py
```

服务默认运行于 `http://127.0.0.1:3101/`。设置 `PRODUCT_OPPORTUNITY_PORT` 环境变量可改用其他端口。

## 验证

Windows 便携环境可运行：

```powershell
.\runtime-portable\python.exe -m unittest discover -s tests
```
