# GenMap 完整离线部署包

仓库包含 Windows 便携 Python 3.13、无限画布源代码、Hermes Agent `v0.19.1` 源码、锁定的核心依赖 wheels，以及创建 Hermes 环境的本地安装器。

## 使用

完整下载仓库后，双击 [Start-GenMap.cmd](./Start-GenMap.cmd)。首次启动会在 `hermes-agent/.venv` 创建本机专属虚拟环境，并从 `hermes-agent/wheelhouse/` 离线安装依赖；随后会安装 `dataops`、`visualops`、`productops` 三个画布岗位。

Hermes 的 private state 落在 `data/genmap-local-appdata/hermes/`，这是仓库内被忽略的本地目录。画布与 Agent 均使用该目录，不依赖电脑已有的 Hermes 安装。

## 不随仓库发布的内容

- `API/.env` 及所有实际 API Key；
- Hermes 会话、长期记忆、日志、缓存和运行时 profiles；
- 上传素材、画布历史、生成图片/视频和任务输出；
- Hermes 的 Node modules、桌面构建产物和旧机器创建的虚拟环境。

这些内容均为私有数据、可再生成文件或机器绑定环境。Agent 源码、依赖锁定和可复现安装器均在仓库中。

## 手动安装 Agent

```powershell
.\tools\Install-GenMap-HermesAgent.ps1
```

如需显式删除以前的八个旧岗位，再执行：

```powershell
.\tools\Install-GenMap-HermesProfiles.ps1 -RemoveLegacyProfiles
```
