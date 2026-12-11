# desk-kit

排查开发环境里那些说不清的小毛病。

项目起不来、端口被人占着、PATH 里有几条指向已经不存在的目录、AI 改完代码之后你没空一行行看 —— 这些事都不值得单开一个会议，但也确实要花掉你半小时。desk-kit 把这半小时压缩成一条命令。

```bash
desk-kit port 3000
```

```
desk-kit port  ·  3000

  建议处理  (1)
    3000 ← node.exe (pid 24188)，只监听 127.0.0.1
       [port-taken]

  怎么修
    · 3000 ← node.exe (pid 24188)，只监听 127.0.0.1
      确认是它之后再结束：desk-kit port 3000 --kill --apply

  没有改动任何东西。确认上面的内容后，加 --apply 再跑一次。
```

## 五个命令

| 命令 | 什么时候用 |
|---|---|
| `desk-kit port` | 端口被占，不知道是谁 |
| `desk-kit path` | 命令明明装了却提示找不到 |
| `desk-kit git` | 提交前，或者 AI 刚改完代码 |
| `desk-kit env` | 项目起不来，怀疑是配置没填 |

## 安装

```bash
pipx install desk-kit
```

或者不装，直接跑：

```bash
uvx desk-kit port 3000
```

从源码：

```bash
git clone https://github.com/2269368806/desk-kit
cd desk-kit/pkg
pip install -e .
```

要求 Python 3.10 以上。没有第三方依赖，装完不会多出二十个包。

## 约定

这些约定在五个命令上都成立，不用分别记。

**默认只看不改。** 输出会告诉你要改什么、怎么改，但不动手。确认之后再补 `--apply`。

**写入前先备份。** 会改文件的操作一律在动手前留一份 `.bak`，已经存在同名备份就顺延成 `.bak1`、`.bak2`，不会盖掉上一份。

**`--json` 给脚本用。** 人看的是清单，程序拿到的是结构。CI 里可以 `| jq`。

**退出码一致。**

| 码 | 含义 |
|---|---|
| `0` | 没发现问题 |
| `1` | 发现了问题（或者已经修好） |
| `2` | 命令跑不动：路径不对、参数有问题、系统调用被拒绝 |

`0` 只代表这几项检查通过了，不代表项目一定能跑起来。

## port：谁占着这个端口

```bash
desk-kit port                 # 列出全部监听端口
desk-kit port 3000            # 只看一个
desk-kit port 3000 5432       # 看两个
desk-kit port 3000 --kill --apply
```

不写端口就列出全部。写了的端口如果空着，会单独说一句"没有人在听"——这比什么都不显示有用，因为你本来就是要确认它空着。

结束进程分两步：`--kill` 表示"我想结束它"，`--apply` 表示"现在就做"。只写 `--kill` 会打印出准备结束哪些进程，不会真的动。

pid 小于等于 4 的进程一律拒绝，那是系统进程。

### 为什么不直接用 `lsof` / `netstat`

三个平台查端口的方式完全不同：Windows 要用 `GetExtendedTcpTable`，Linux 要读 `/proc/net/tcp` 再反查 socket inode，macOS 才用 `lsof`。包装一个 `netstat` 解析输出，换台机器就会因为格式差异出错。

desk-kit 在 Windows 上直接调 `iphlpapi.dll`，一次系统调用拿到整张表，不启子进程。在你机器上 49 个监听端口，耗时不到 100 毫秒。

## path：命令明明装了却说找不到

```bash
desk-kit path               # 当前进程的 PATH
desk-kit path --scope user  # 用户级持久 PATH（注册表 / shell 配置）
desk-kit path --scope user --apply
```

会挑出三类条目：

- **重复**：同一路径出现两次，排在后面的那份永远不生效
- **目录不在了**：卸载软件之后残留下来的
- **指向文件**：PATH 只认目录，指向文件等于没用

`--apply` 只对 `user` 和 `machine` 生效。改当前进程的 PATH 没有意义——进程退出就没了。

Windows 上写回注册表时，原值会先存进 `DESKKIT_PATH_BACKUP` 环境变量，改坏了可以从那里找回。改完要新开一个终端才生效。

## git：提交前该看的那几眼

```bash
desk-kit git                              # 四项都看
desk-kit git --only size --only todo      # 只看两项
desk-kit git --intent "改登录失败的提示"    # AI 改完之后
```

四项检查：

**大文件。** 暂存区里新增的文件超过 10 MB（可调），会标出来。这类文件一旦提交，之后想从历史里删掉很麻烦。

**遗留标记。** 扫 `TODO`、`FIXME`、`XXX`、`HACK`。会跳过 `node_modules`、`dist`、`__pycache__` 这些目录。

**跑题改动。** 这个需要 `--intent`。把你让 AI 做的那句话传进去，它会对比这次改动的文件名和代码内容，把对不上的块单独列出来。

```bash
desk-kit git --intent "只改登录失败的提示"
```

```
  建议处理  (2)
    文件名和改动里都没对上你的要求：marketing.md
       [off-intent]
    文件名和改动里都没对上你的要求：scripts/deploy.sh
       [off-intent]
```

这是关键词比对，不是语义理解。它的用处是**发现"我没让它改这里"**，而不是判断改得对不对。判断对不对仍然要你自己看。

**换行符。** 找出同时混着 CRLF 和 LF 的文件。加 `--apply` 统一成 LF，改之前留 `.bak`。

## env：配置是不是漏了

```bash
desk-kit env                          # 对照 .env.example 和 .env
desk-kit env --port 8080 --port 5432  # 顺便确认端口空着
desk-kit env --log app.log            # 顺便看日志是不是太大了
desk-kit env --emit-sample --apply    # 从 .env 生成 .env.example
```

对照 `.env.example`（也认 `.env.sample`、`.env.template`）和 `.env`，列出没填的键，以及 `.env` 里有但示例没写的键——后者通常是拼错了。

`--emit-sample` 从真实的 `.env` 生成能提交的示例：键留着，值换成占位。密码类的换成 `your-db-password`，端口换成 `5432`，URL 换成 `https://example.com`。

生成之后会再检查一遍：如果占位后的内容里还能找到原来的值（长度 ≥6 的），整件事停下，不写文件。这比"大概不会泄漏"可靠。

还会顺带看一眼 hosts 文件：同一个域名被指到两个不同地址时，只有第一条真正生效——这是"改了 hosts 却没用"最常见的原因。

## boot：项目起不来时先查这个

项目启动前看缺什么。不安装，不改文件。

```bash
desk-kit boot --help
```

## 它不做的事

**不装东西。** 说 `go` 不在，就只是说不在，不会帮你 `brew install`。

**不猜。** 没给 `--intent` 就不猜哪处改动跑题，那一栏会空着并说明原因。

**不替你判断。** 大文件该不该提交、这段改动对不对、要不要结束那个进程——这些它只列事实，决定权在你。

**没有后台常驻。** 不装服务、不留计划任务、不联网。

## 平台

Windows、macOS、Linux。三个平台的端口、PATH、进程查询都各自实现，不是靠解析同一份文本。

CI 在 Python 3.10 / 3.11 / 3.12 / 3.13 上跑三个系统，一共 12 个组合。

## 许可

MIT
