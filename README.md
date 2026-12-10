# diff-brief

AI 改完代码，先别全收。

这个脚本把一次改动收成一页：改了哪些文件，哪几处看不出和你的要求有关，还没推送时怎么退回去。

它不审查代码对不对，也不调用模型。人还是要看这一页，再决定收不收。

```powershell
python diff_brief.py D:\你的仓库 --intent "只改登录失败的提示"
python diff_brief.py D:\你的仓库 --staged --intent "补一个导出按钮"
```

不加 `--staged` 时，看的是最近一次提交。加了就看暂存区，适合 AI 还没 commit 的时候。

`--intent` 用你原来让它做的那句话。脚本拿这句话里的词，去对文件名和改动附近的字。对不上的块会单独列出来，比如你没提测试，它改了测试；你没提文档，它改了 README。

没写 `--intent` 时，第二栏会空着，避免瞎猜。

## 退回

还没提交：

```powershell
git restore --staged --worktree -- 文件
```

这条会丢掉该文件上还没提交的改动。

已经提交但还没推：

```powershell
git reset --soft HEAD~1
```

已经推上去就不要 reset。脚本会给出 `git revert`。

## 它看不出来的

改动本身写错了、逻辑反了、删了一段不该删的业务，只要文件名和附近的字还能对上你的要求，这里不会报警。那是审查的事，不是这一页的事。

## 许可

MIT
