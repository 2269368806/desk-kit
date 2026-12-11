# 变更记录

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号按 [语义化版本](https://semver.org/lang/zh-CN/) 走。

## [0.1.0] - 2026-12-12

第一个能用的版本。四个子命令，一套约定。

### 新增

- `desk-kit port` — 查端口占用。Windows 走 `GetExtendedTcpTable`，
  Linux 读 `/proc/net/tcp`，macOS 用 `lsof`。`--kill --apply` 可结束进程。
- `desk-kit path` — 找出 PATH 里的重复条目、已不存在的目录、
  指向文件的条目。`--apply` 可写回用户级或系统级持久 PATH。
- `desk-kit git` — 四项目检：暂存区大文件、遗留标记、跑题改动、混合换行。
  `--intent` 传入给 AI 的原话，用来判断改动有没有跑题。
- `desk-kit env` — 对照 `.env.example` 和 `.env` 列出缺项；
  从 `.env` 生成可提交的示例；检查 hosts 冲突、端口占用、超大日志。
- 统一 `--json` 输出，统一退出码（0 干净 / 1 有问题 / 2 跑不动）。
- 所有写入操作前自动留 `.bak`，不覆盖已有备份。

### 已知限制

- macOS 上查端口依赖 `lsof`，系统自带但不是所有精简环境都有。
- `path --scope machine` 需要管理员权限，非管理员会报权限错误。
- `--intent` 是关键词比对，不理解语义，只用来发现"我没让它改这里"。
- `machine` 级 PATH 在 Linux/macOS 上暂不支持自动写回。

[0.1.0]: https://github.com/2269368806/desk-kit/releases/tag/v0.1.0
