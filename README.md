# GenMap 产品机会统一无限画布

本仓库包含可直接运行的无限画布，以及画布背后实际调用的 Hermes Agent：源码、锁文件、Windows 核心离线依赖和三类岗位配置均已纳入。

## Windows 一键启动

1. 完整下载或克隆仓库，不要遗漏 `runtime-portable`、`hermes-agent` 和 `tools`。
2. 双击 [Start-GenMap.cmd](./Start-GenMap.cmd)。
3. 首次启动会离线创建 Hermes 运行环境并安装数据运营、视觉运营、产品运营三个岗位。
4. 浏览器打开 `http://127.0.0.1:3101/`。

无需预装 Python、Node.js 或全局 Hermes。首次安装完成后，画布会通过仓库内的 Hermes CLI 运行 Agent。

## 密钥与本地数据

API Key 不包含在仓库中。请在画布的 API 设置中填写自己的密钥；它只会写入本机 `API/.env`。Hermes 的会话、记忆、日志、profiles 和上传素材保存在 `data/genmap-local-appdata/hermes/`，不会被 Git 跟踪。

详细组成和 Hermes 上游许可见 [HERMES_AGENT.md](./HERMES_AGENT.md)。部署说明见 [GITHUB_DEPLOYMENT.md](./GITHUB_DEPLOYMENT.md)。
