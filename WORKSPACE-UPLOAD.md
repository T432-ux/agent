# LZF workspace 备份

源目录：`/home/lzf/workspace`。仓库可见性：私有。

按照上传要求，`data/` 整个目录不包含在仓库和归档中。

仓库主分支提供代码、配置、文档、机器人资源、SDK 和 vendor 依赖，便于直接浏览。完整工作区的其余内容，包括运行记录、观测记录、虚拟环境、缓存、日志和嵌套 Git 工作区元数据，保存在同一仓库的 Release `workspace-backup-20261201` 中。分卷归档也包含主分支上的原始项目文件，保留原始相对路径、权限和符号链接。

## 完整恢复

需要 GitHub CLI、GNU tar 和 zstd。以下命令在一个空目录中运行：

```bash
gh release download workspace-backup-20261201 --repo T432-ux/agent --pattern 'workspace-except-data.tar.zst.part*' --pattern 'SHA256SUMS' --pattern 'WORKSPACE-MANIFEST.json'
sha256sum -c SHA256SUMS
cat workspace-except-data.tar.zst.part* | zstd -d -c | tar -xpf -
```

恢复后的目录为 `workspace/`，不含 `data/`。`WORKSPACE-MANIFEST.json` 记录归档文件的路径、大小和 SHA-256，以及符号链接的目标。环境和嵌套 Git 工作区来自本机快照，部分绝对路径仍指向原机器；在另一台机器上运行时应按项目说明重建环境，并修正路径。
