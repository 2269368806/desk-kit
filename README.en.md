# desk-kit

Diagnose the small dev-environment problems that are too boring to debug properly.

Port taken by something you can't identify. PATH entries pointing at directories that no longer exist. A commit that quietly picked up a 400 MB binary. An AI agent that "fixed your login bug" and also rewrote three unrelated files. Each of those costs half an hour. `desk-kit` turns each into one command.

```bash
desk-kit port 3000
```

## The four commands

| Command | Use it when |
|---|---|
| `desk-kit port` | A port is in use and you don't know by what |
| `desk-kit path` | A command is installed but "not found" |
| `desk-kit git` | Before committing, or after an AI agent edited your code |
| `desk-kit env` | The project won't start and you suspect config |

## Install

```bash
pipx install desk-kit
```

Or run it without installing:

```bash
uvx desk-kit port 3000
```

Python 3.10+. No third-party dependencies.

## Conventions

These hold across all four commands.

**Read-only by default.** Every command reports what it would change, then stops. Add `--apply` to actually do it.

**Backups before writes.** Any operation that touches a file copies it to `.bak` first. If `.bak` exists, it becomes `.bak1`, `.bak2`, and so on — existing backups are never overwritten.

**`--json` for scripts.** Same data, structured. Pipe it into `jq` in CI.

**Consistent exit codes.**

| Code | Meaning |
|---|---|
| `0` | Nothing found |
| `1` | Problems found (or fixed) |
| `2` | Couldn't run: bad path, bad argument, system call denied |

`0` means these checks passed. It does not mean your project is healthy.

## port

```bash
desk-kit port                 # every listening port
desk-kit port 3000            # just one
desk-kit port 3000 5432       # just two
desk-kit port 3000 --kill --apply
```

Killing is two-step: `--kill` says "I probably want this gone", `--apply` says "do it now". With only `--kill` you get a list of what would be killed.

PIDs ≤ 4 are refused — those are system processes.

Under the hood this doesn't parse `netstat` output. Windows calls `GetExtendedTcpTable` via ctypes, Linux reads `/proc/net/tcp` and resolves socket inodes, macOS uses `lsof`. Parsing one tool's text output breaks the moment you change platform or locale.

## path

```bash
desk-kit path               # current process PATH
desk-kit path --scope user  # persisted user PATH
desk-kit path --scope user --apply
```

Three kinds of dead weight:

- **Duplicates** — later copies never take effect
- **Missing directories** — leftovers from uninstalled software
- **Files** — PATH only means directories

`--apply` only works with `user` and `machine`. Editing the current process PATH is pointless; it dies with the process.

On Windows the original registry value is saved to a `DESKKIT_PATH_BACKUP` environment variable before writing. Open a new terminal for changes to take effect.

## git

```bash
desk-kit git
desk-kit git --only size --only todo
desk-kit git --intent "only change the login failure message"
```

**Large files.** New files in the staging area over 10 MB (configurable).

**Leftover markers.** `TODO`, `FIXME`, `XXX`, `HACK`, skipping `node_modules`, `dist`, `__pycache__`.

**Off-intent changes.** Requires `--intent`. Pass the sentence you gave the AI agent; it compares that against filenames and changed code, and lists the parts that don't match.

```
  建议处理  (2)
    文件名和改动里都没对上你的要求：marketing.md
       [off-intent]
```

This is keyword matching, not semantic understanding. Its job is to surface _"I didn't ask for this"_ — deciding whether the change is correct is still on you.

**Line endings.** Finds files mixing CRLF and LF. `--apply` normalizes to LF with a `.bak`.

## env

```bash
desk-kit env
desk-kit env --port 8080 --port 5432
desk-kit env --log app.log
desk-kit env --emit-sample --apply
```

Compares `.env.example` (also `.env.sample`, `.env.template`) against `.env`: keys that are empty, keys present in `.env` but missing from the example (usually typos).

`--emit-sample` generates a committable example from the real `.env` — keys kept, values replaced with placeholders. Afterwards it re-checks: if any original value (length ≥ 6) is still findable in the output, it refuses to write the file.

Also checks the hosts file for one domain mapped to two different addresses — only the first line takes effect, which is the usual reason "I edited hosts and nothing happened."

## What it won't do

- **Install things.** If `go` is missing, it says so.
- **Guess.** No `--intent` means no guessing which changes are off-topic; that section stays empty and says why.
- **Decide for you.** Whether that file should be committed, whether that process should die — it lists facts.
- **Run in the background.** No daemon, no scheduled task, no network calls.

## Platforms

Windows, macOS, Linux. Port, PATH, and process lookups are implemented per-platform rather than by parsing one tool's output.

CI covers Python 3.10–3.13 across all three systems.

## License

MIT
