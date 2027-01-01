# opstools

A collection of single-file operations tools. Each tool is one standalone
executable script — Python, shell, or whatever language suits the job —
sharing no code with its siblings: no installer, no daemon, no framework.
Copy a tool onto a machine, read it in one sitting, use it. More tools join
over time.

简体中文说明见 [README.zh-CN.md](README.zh-CN.md)。

## Tools

| Tool                | Language     | Description                                                                                                                              |
| ------------------- | ------------ | ---------------------------------------------------------------------------------------------------------------------------------------- |
| [keydist](#keydist) | Python 3.11+ | Push secrets from one central manifest into each consumer's config file (`.env` / JSON / whole file); run post commands when they change |
| [dly](#dly)         | Python 3.8+  | Open, view, and list daily notes and task notes; short date expressions with composable offsets, configurable editor and viewer          |
| [fo](#fo)           | Bash 4+      | Open any file in seconds: fuzzy-pick with fzf, Enter opens it via a mapped or default opener; optional preview, dry-run                  |
| [lsport](#lsport)   | Python 3.8+  | Show which process is listening on a port; TCP/UDP, optional SIGTERM with confirm/dry-run                                                |
| [ding](#ding)       | Python 3.8+  | Event: run a command or wait for a PID/port/file condition to be met, then notify you and log the result and duration; optional `--on-done` runs a custom command |

## Principles

- **Single file, zero dependencies** — one executable per tool, depending
  only on its language's standard library; the language is chosen per tool
  and noted in the table above.
- **Fail closed** — malformed or ambiguous configuration is a hard error,
  never silently downgraded into something unsafe.
- **Idempotent** — repeated runs converge to the same state; side effects
  (file rewrites, hooks, commands) fire only on real change.
- **Local-first** — config under `~/.config/` (machine-wide under `/etc/`),
  executables under `~/.local/bin/`, no network access.

## Install

Tools are independent — install only the ones you need, straight from the
repository into `~/.local/bin`:

```bash
install -m755 keydist.py ~/.local/bin/keydist
install -m755 dly.py ~/.local/bin/dly
install -m755 fo.sh ~/.local/bin/fo
install -m755 lsport.py ~/.local/bin/lsport
install -m755 ding.py ~/.local/bin/ding
```

---

## keydist

`keydist` locates a manifest (see below), resolves the secrets it
references, and incrementally updates each consumer's config file
(`.env` / JSON / whole file) in the format that consumer understands. When
a file's content actually changed, an optional `post` command runs (e.g.
restart the service).

### See it in 10 seconds

The repository ships a demo manifest. One command shows the whole
workflow — diffs of pending changes plus the post commands that would run —
with nothing written and nothing executed:

```bash
keydist -c examples/keydist.example.toml --dry-run
```

```console
keydist: manifest examples/keydist.example.toml (1 target(s))
keydist: DRY-RUN — nothing will be written, no command executed
demo (shell, default)
  would update  examples/demo.env
    --- examples/demo.env (current)
    +++ examples/demo.env (proposed)
    @@ -0,0 +1,2 @@
    +API_KEY='demo-key-12345'
    +DOMAIN='example.com'
  post: would run: echo 'demo.env updated'
dry-run complete: 1 target(s): would update 1, unchanged 0
```

### Use cases

- **One source of truth for API keys** — several local tools (an nvim AI
  plugin, aider, litellm, …) each read their own `.env` yet need the same
  upstream keys. Store each key once in the manifest and let keydist push
  it everywhere, instead of hand-editing a dozen files.
- **Same secret, different formats** — the same value must be `KEY='v'` in
  a shell-sourced file and `KEY="v"` in systemd's `EnvironmentFile=`;
  keydist renders each target's style from one manifest.
- **Rotate once, update everywhere** — change the key in whatever it
  references (env var / dotenv / file), re-run keydist: only affected
  files are rewritten and their `post` commands (e.g. service restarts)
  run automatically.
- **Change with confidence** — `--dry-run` diffs every pending change
  before anything is touched.
- **Compose values in the manifest** — `concat` assembles connection
  strings from several sources, `transform` applies closed-set hashing and
  encoding ops, and `pipe` hands values to `age` or friends — all without
  leaving the manifest.

### Manifest

The manifest is taken from `--config PATH` / `-c PATH` when given (it must
exist); otherwise the first existing file of this lookup order is used:

1. `$XDG_CONFIG_HOME/keydist/keydist.toml` (default `~/.config/keydist/keydist.toml`)
2. `~/.local/etc/keydist.toml` (legacy default)
3. `/etc/keydist/keydist.toml`

```toml
# ~/.config/keydist/keydist.toml   (chmod 600 recommended)

[secrets]
# Bare string / number / boolean -> literal, written verbatim (booleans as true/false):
domain  = "example.com"
retries = 3

# Tables are references, resolved at run time:
api_key = { env = "API_KEY" }                                 # process environment variable
db_pass = { envfile = "~/.config/db.env", key = "password" }  # key in a dotenv file
ssh_key = { file = "~/.ssh/id_ed25519" }                      # whole file, trailing newline stripped

# Inline tables cannot span lines (TOML 1.0); use sub-tables for multi-line
# chains, concats, and pipes:
[secrets.tls_cert]
chain = [                        # fallback chain: first success wins
  { env = "TLS_CERT" },
  { file = "~/.local/etc/tls/cert.pem" },
]

[secrets.db_url]
concat = ["postgresql://", { env = "DB_USER" }, ":", { env = "DB_PASS" },
          "@db.internal/prod"]   # joined in order; any failing element fails all

[secrets.seed_b64]
env = "SEED"
transform = ["trim", "b64"]      # closed op set, applied in order

# Crypto is delegated to external commands (stdin in, stdout out). Encrypting inside
# the pipe would be non-deterministic — age mints a fresh file key per run — so use
# the deterministic direction: encrypt once offline, decrypt on every run. cmd runs
# without a shell, so ~ in cmd must be an absolute path (~ inside "file" IS expanded
# by keydist):
[secrets.seed]
pipe = { cmd = "age -d -i /home/me/.config/age/key.txt", input = { file = "~/secrets/seed.age" } }

[targets."myapp"]
path = "~/srv/myapp/.env"                  # required; ~ expanded, parents created
style = "dotenv"                           # optional; shell / dotenv / systemd / docker (overrides inference)
post = "systemctl --user restart myapp"    # optional; runs only when the file changed

[targets."myapp".vars]                     # consumer key = secret name in [secrets]
API_KEY     = "api_key"
DB_PASSWORD = "db_pass"
DOMAIN      = "domain"
TLS_CERT    = "tls_cert"

# style omitted -> inferred from the target's name/path/post ("systemd" here,
# from the systemctl post); falls back to the default "shell" if nothing matches.
[targets."myapi"]
path = "/etc/myapi/myapi.env"
post = "systemctl restart myapi"

[targets."myapi".vars]
API_KEY = "api_key"
DOMAIN  = "domain"

# format = "json": keys are merged into the top-level JSON object. Inferred
# from the .json suffix (format may be omitted); the existing file must be
# a valid object. Idempotence compares parsed values — reformatting alone
# is not a change and does not fire post. Keys are not env-var-name limited.
[targets."myweb"]
path = "/etc/myweb/config.json"

[targets."myweb".vars]
"api-key" = "api_key"

# format = "raw": a single secret becomes the whole file content (token,
# license, …); must be declared explicitly. The value is written verbatim
# (UTF-8) with no trailing newline added; no vars.
[targets."mytok"]
path = "/etc/mytok/token"
format = "raw"
secret = "api_key"
post = "systemctl restart mytok"
```

### Secret forms

| Form                                  | Meaning                                                                                                                                             |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| bare string / number / boolean        | literal value (booleans render as `true` / `false`)                                                                                                 |
| `{ env = "NAME" }`                    | process environment variable `NAME`                                                                                                                 |
| `{ envfile = "PATH", key = "KEY" }`   | value of `KEY` in a dotenv file; omit `key` when the file holds exactly one pair                                                                    |
| `{ file = "PATH" }`                   | whole file content, trailing newline stripped (handy for private keys)                                                                              |
| `{ chain = [e1, e2, …] }`             | try elements in order, first success wins; elements may be literals or references (a nested `chain` is allowed)                                     |
| `{ concat = [e1, e2, …] }`            | join all elements in order; any failing element fails the whole secret (elements as in `chain`)                                                     |
| `{ pipe = { cmd = "…", input = … } }` | external command: optional `input` (literal or reference) goes to stdin, stdout minus trailing newline is the value; non-zero exit fails the secret |

A reference table must set exactly one of `env` / `envfile` / `file` /
`chain` / `concat` / `pipe`; unknown or conflicting keys are hard errors.
Because a bare string is a literal by type, there is no prefix to mistype —
a misspelled reference such as `{ en = "X" }` fails loudly instead of
leaking a literal into the consumer's file.

Any reference table takes an optional `transform = [op, …]`: a closed set of
deterministic string operations applied in order once the reference resolves
— `trim`, `lower`, `upper`, `b64`, `hex`, `sha256`, `sha512`, `urlenc`;
unknown ops are hard errors. Transforms run before the target style's
checks, so the transformed value is validated like any other. To transform
a bare literal, wrap it once: `{ chain = ["raw"], transform = ["trim"] }`.

`pipe` delegates anything beyond string assembly — encryption, compression,
consulting a secret manager (`{ pipe = { cmd = "op read op://…" } }` with no
`input`) — to external tools you already trust instead of reimplementing
crypto here. Secrets travel through stdin, never argv (visible in `/proc`
and error-prone to quote). Pipe commands execute under `--dry-run` too — the
diff needs the real value — so they must be deterministic and side-effect
free; a secret resolving to different values across targets draws a warning,
since it would make every run look like a change. Mind the direction: tools
like `age` randomize encryption by design, so pipe is best used to _decrypt_
a ciphertext encrypted once offline (or `openssl enc` with a fixed `-S` salt).

### Output formats

Each target is written in one of three formats: set `format = "..."`
explicitly, or let keydist infer it from the path suffix (`.json` → `json`);
raw has no reliable path signature and must be declared explicitly:

| Format          | Written shape                                                                                                   |
| --------------- | --------------------------------------------------------------------------------------------------------------- |
| `env` (default) | key=value lines, quoted per style (see next table)                                                              |
| `json`          | merged into the top-level JSON object; the existing file must be a valid object or the whole target fails       |
| `raw`           | a single secret (`secret = "name"`) becomes the whole file content; written verbatim, no trailing newline added |

`json` idempotence compares parsed values: an existing file that differs
only in layout (indentation / compact) is not rewritten and does not fire
`post`; values are always written as JSON strings. For `raw`, append an
explicit trailing newline via `concat` in the manifest if your consumer
needs one.

### Output styles (format = env)

Targets with format `env` are rendered in one of four styles: set
`style = "..."` explicitly, or let keydist infer it from the target's
name / path / post command (json / raw targets do not take a style):

| Style             | Quoting                                  | Typical consumer                                                      |
| ----------------- | ---------------------------------------- | --------------------------------------------------------------------- |
| `shell` (default) | POSIX single quotes                      | anything that `source`s the file — the maximum-compatibility superset |
| `dotenv`          | double quotes, `\n` expanded to newlines | node/python/Go/Ruby dotenv parsers                                    |
| `systemd`         | double quotes, no `export`               | systemd `EnvironmentFile=`                                            |
| `docker`          | raw value, no escaping at all            | `docker run --env-file`                                               |

Style-aware checks run before writing, on the post-`transform` value:
multi-line values are rejected for `systemd` and `docker`; `docker` warns
where compose and `docker run` disagree about quote semantics.

### Behavior

- Files are rewritten only when content changes; unchanged files keep their
  mtime and skip `post`. For `json` targets, "changed" means parsed values
  differ — layout-only differences are never rewritten. `raw` targets are
  written verbatim with no trailing newline added.
- `--dry-run` / `-n` prints a unified diff of every pending change plus the
  `post` commands that would run — no files are written, chmodded, or
  executed.
- `-v` / `--verbose` prints a unified diff of each changed target while the
  real run applies it — the diff contains secret values in plain text, so
  mind terminal scrollback and logs; `--dry-run` always prints diffs,
  regardless of this flag.
- Target files are always ensured mode `0600`; new files are created `0600`
  from the start.
- `post` is split with `shlex` and capped at 30 s; non-zero exit or timeout
  marks the target as failed.
- `pipe` commands are split with `shlex` and capped at 30 s too, and run
  even under `--dry-run`; they must be deterministic and side-effect free.
- A secret resolving to different values in different targets draws a
  warning — usually a non-deterministic `pipe` — since such targets never
  converge and `post` would fire on every run.
- Stale duplicate keys left behind by earlier runs are cleaned up (with a
  warning).
- The manifest's permissions are checked at startup; group/world-readable
  modes warn (it may contain secret references).
- Output is colored on a TTY; disabled when piped or `NO_COLOR` is set.
- Exit code `0` when every target succeeded, `1` otherwise, with a failure
  summary on stderr.

### Usage

```bash
keydist                 # apply the manifest
keydist -v              # same, printing each target's change diff as it applies
keydist --dry-run       # show unified diffs of pending changes; run nothing
keydist -c ~/alt.toml   # use an explicit manifest
```

### Getting started

Write `~/.config/keydist/keydist.toml` (recommended `chmod 600`), then run
`keydist` (see [Install](#install)).

### Cheatsheet

| Command              | Effect                                         |
| -------------------- | ---------------------------------------------- |
| `keydist`            | apply the manifest found via the lookup order  |
| `keydist -c PATH`    | apply an explicit manifest                     |
| `keydist -v`         | apply and print each target's change diff      |
| `keydist --dry-run`  | preview diffs and post commands; touch nothing |
| `keydist -n -c PATH` | same, with an explicit manifest                |

### FAQ

**Does it run on Windows?**

It targets Linux/macOS: `post` commands are split with `shlex` and run
through a POSIX shell, and the typical use case is `systemctl`. Not
verified on Windows.

**What happens when a secret fails to resolve?**

That whole target is abandoned before anything is written (fail closed);
the run exits `1` with a failure summary on stderr.

**Does it rewrite every file on every run?**

No — a file is written only when its rendered content actually differs;
unchanged targets keep their mtime and skip `post`.

**Why the permission warning about the manifest?**

It may contain secret references; group/world-readable modes warn.
`chmod 600` is recommended.

**Why doesn't keydist encrypt values itself?**

Crypto is delegated: encrypt once offline with `age`, `openssl`, or any tool
you already trust, and let `pipe` feed the ciphertext to it via stdin on every
run. Bundled cryptography would raise key-management
questions a single-file tool cannot answer — and a wrong answer there is
silent exposure.

---

## dly

`dly` is a command-line entry point for daily notes and task notes: it
computes dates, locates files, and invokes your editor or pager — it never
parses or modifies note content. Regular and task notes can share one
directory or live apart; all configuration sits at the top of the script.

### See it in 10 seconds

With a few notes already in the default `NOTES_DIR`
(`~/Documents/notes/daily`), listing and viewing need no editor at all:

```console
$ dly -l -a            # all kinds, reverse lexicographic order
global.task.md
global.md
20261105.task.md
20261105.md
20261001.task.md
20251231.md

$ dly -l 2026          # regular kind, names containing "2026"
20261105.md
```

Try it for real — viewing and listing are read-only, nothing gets edited:

```bash
mkdir -p ~/Documents/notes/daily            # dly never creates directories
printf 'hello dly\n' > ~/Documents/notes/daily/20261105.md
dly -v 20261105                             # view it with the built-in pager
dly -l 2026                                 # list matching file names
```

### Use cases

- **One command for today's diary** — `dly` opens today's `YYYYMMDD.md`
  directly; short expressions like `dly 1105`, `dly +1m`, or
  `dly 2026-11-05` spare you date arithmetic and path typing, and offsets
  compose on top of a base date: `dly 1101 +3m -2d`.
- **Diary and tasks, kept apart** — `dly task` works on `YYYYMMDD.task.md`,
  optionally in its own directory, never mixing with regular notes.
- **Global notes** — `dly global` and `dly g t` open the date-less
  `global.md` and `global.task.md`.
- **Read-only review** — `dly -v` views without editing; `dly -l -a 2026`
  filters file names by substring or glob to survey existing notes.
- **Jump into the notes directory** — `dly cd [task|t]` spawns an
  interactive sub shell inside the regular/task directory; `dly cd -p` just prints the path.

### Configuration

Everything is configured at the top of the script (no env vars, no config
files) — edit and use:

```python
NOTES_DIR  = Path.home() / "Documents/notes/daily"  # regular notes (holds global.md)
TASK_DIR   = None                # None = share NOTES_DIR; or a separate directory
EDITOR_CMD = ["nvim"]            # editor command, args allowed: ["code", "--wait"]
VIEWER_CMD = None                # None = stdlib pydoc.pager; or ["less", "-R"]
```

Directories are never created automatically: a missing directory is a hard
error. In edit mode a missing target file is left for the editor to create;
in view mode a missing file exits with an error.

### File names

| Kind                | File name          | Example            |
| ------------------- | ------------------ | ------------------ |
| Regular daily note  | `YYYYMMDD.md`      | `20261105.md`      |
| Daily task note     | `YYYYMMDD.task.md` | `20261105.task.md` |
| Global regular note | `global.md`        | —                  |
| Global task note    | `global.task.md`   | —                  |

### Date expressions

| Expression                                              | Meaning                                               | Example (today: 2026-11-05) |
| ------------------------------------------------------- | ----------------------------------------------------- | --------------------------- |
| (empty)                                                 | today                                                 | → `20261105.md`             |
| `DD` / `MMDD` / `YYMMDD`                                | day this month / month-day this year / 20YY month-day | `110312` → 2011-03-12       |
| `YYYYMMDD` / `YYYY-MM-DD` / `YYYY/MM/DD` / `YYYY.MM.DD` | full date, any year                                   | `19991231`                  |

### Date offsets

Offsets are auxiliary expressions computed on top of a base date: the first
positional argument may be a base date expression, and every argument after
it must be an offset. With no base date, today is the base — a lone offset
therefore still works (`dly +1m`). Offsets apply left to right, each onto
the previous result, and may be mixed and repeated:

| Offset         | Meaning            |
| -------------- | ------------------ |
| `+N` / `-N[d]` | ±N days            |
| `+Nw` / `-Nw`  | ±N weeks           |
| `+Nm` / `-Nm`  | ±N calendar months |
| `+Ny` / `-Ny`  | ±N calendar years  |

`dly 1101 +3m -2d` is Nov 1 plus 3 months minus 2 days (2027-01-30);
`dly +3m -2d` is the same computed from today.

Month and year arithmetic follow the calendar: a day missing in the target
month is clamped to the month's end (`+1m` from 2026-01-31 gives
2026-02-28); Feb 29 shifted onto a non-leap year becomes Feb 28. Clamping
is per step — each offset first lands on a real, clamped date, so
`2026-01-31 +1m -1d` gives 2026-02-27.

Date expressions and offsets are only parsed in open/view mode; in list
mode (`-l`) such tokens are plain filename patterns.

### Usage

```bash
dly                            # edit today's regular note
dly -v 2026-11-05              # view the note for a given date
dly -p 2026-11-05              # print the note's path instead of opening
dly task                       # edit today's task note
dly t -v +1w                   # view next week's task note
dly 1101 +3m -2d               # edit Nov 1 +3 months -2 days (left to right)
dly +3m -2d                    # offsets computed from today
dly global task                # edit global.task.md (dly task global works too)
dly -l                         # list regular note file names (reverse order)
dly -l -a 2026                 # all kinds, file names containing 2026
dly task -l '*01.task.md'      # task kind, glob pattern
dly cd                         # spawn a sub shell inside NOTES_DIR
dly cd t -p                    # print TASK_DIR instead of spawning a shell
dly -h                         # print the usage text and exit
```

- `-v` / `--view` is read-only: pages with the stdlib `pydoc.pager` by
  default, or the configured `VIEWER_CMD`; a missing file exits with an
  error.
- `-p` / `--print` prints the resolved file path instead of opening it:
  the containing directory must exist, the file itself may not yet.
- `-l` / `--list` prints one file name per line in reverse lexicographic
  order; a pattern without `* ? [` is matched as `*pattern*`, otherwise as
  a glob; no match exits `1`. Date tokens like `+1m` are not parsed here —
  they are plain filename patterns.
- `cd [task|t]` spawns an interactive sub shell (`$SHELL`, on Windows
  `%COMSPEC%`) inside the directory; `exit` returns to the original
  directory and the sub shell's exit code is passed through. With `-p`
  it only prints the directory path instead.
- `-h` / `--help` prints the usage text to stdout and exits `0`, wherever
  it appears among the arguments.
- The editor's and viewer command's exit codes are passed through as the
  script's exit code.

### Cheatsheet

| Command                    | Effect                                                 |
| -------------------------- | ------------------------------------------------------ |
| `dly`                      | edit today's regular note (`YYYYMMDD.md`)              |
| `dly 1105` / `dly +1m`     | edit that date's regular note                          |
| `dly 1101 +3m -2d`         | edit a base date with composed offsets (left to right) |
| `dly task` / `dly t`       | edit today's task note                                 |
| `dly g t`                  | edit `global.task.md` (`task global` works too)        |
| `dly -v …`                 | any of the above, view-only                            |
| `dly -p …`                 | any of the above, print the resolved path              |
| `dly -l [-a] [pattern]`    | list regular / all kinds                               |
| `dly task -l [pattern]`    | list the task kind                                     |
| `dly cd [task\|t]`         | sub shell inside the regular / task directory          |
| `dly task cd` / `dly t cd` | same, with the keyword first                           |
| `dly cd t -p`              | print the directory path instead of spawning a shell   |
| `dly -h` / `dly --help`    | print the usage text and exit                          |

### FAQ

**Why doesn't dly create directories or files?**

Deliberate: a missing directory is a hard error, and edit mode leaves file
creation to your editor — nothing appears behind your back.

**What date is `+1m` relative to?**

Today when given alone; with a base date expression it is relative to that
base (`dly 1105 +1m`). `dly 1105` means November 5 of the current year.

**What exit codes does it use?**

`0` on success; `1` for usage errors, invalid dates, missing
directories/files, and empty listings; the editor's or viewer's exit code
is passed through as-is.

**Does `dly cd` change the current directory?**

No — a child process cannot change its parent shell's working directory.
`dly cd` spawns an interactive sub shell inside the
target directory: work "in" the directory there, and `exit` returns you
to where you were. Use `dly cd -v` to print just the path, e.g.
`cd $(dly cd -v)`.

**Does it work on Windows?**

Yes — pure standard library. Point `EDITOR_CMD` at any editor and
`VIEWER_CMD` at e.g. `["more.com"]`; per-platform examples sit in the
script's comments.

---

## fo

`fo` is built for one thing: getting any file open in seconds. Type a few
characters, hit Enter, and the file opens in the right program — hands
never leave the keyboard and there is no digging through directory trees.
"Find the file, choose the app" collapses into one input, a real boost to
everyday efficiency.

Under the hood, it feeds a candidate list (fd / fdfind / find, tried
in that order) into fzf and hands every picked file to an opener — an
explicit `OPENER` argument, an extension/MIME mapping table, or the desktop
default (`xdg-open` on Linux, `open` on macOS). It never edits files
itself. Requires bash >= 4 and fzf.

### See it in 10 seconds

Dry-run still starts fzf so you can pick a file; afterwards only the
commands that would run are printed — nothing opens, no cache writes:

```bash
fo --dry-run
```

```console
$ fo --dry-run
would run: fd --type f . . | fzf
would run (detach): xdg-open README.md
```

Try it for real — dry-run touches nothing:

```bash
fo --dry-run                                # pick a file; only the command is printed
fo                                          # pick again; this time it opens
```

### Use cases

- **Open files without leaving the keyboard** — run `fo` anywhere, type a
  fuzzy query in fzf, press Enter, and the file opens in the right program.
- **Per-extension and MIME openers** — map `pdf = okular --unique`,
  `txt = kate`, or a catch-all `text/* = !nvim` (covers `.bashrc`,
  `Makefile`, and other extension-less files); everything else falls
  through to `xdg-open` / `open`.
- **TUI and GUI openers each run where they belong** — TUI programs like
  nvim/less run in the foreground; GUI programs run detached and leave the
  terminal free. The mapping table's `!`/`&` prefixes and the `-t`/`-x`
  switches override the auto-detected mode.
- **Stay in a deep tree** — `fo -l` reuses the directory of the previous
  `-d` run, so repeated passes over `~/src` need no retyping.
- **Preview before opening** — `fo -p` renders text with `bat`, images with
  `chafa`/`viu`, PDF first pages with `pdftotext`, degrading to plain
  `head` when none is installed.
- **Check before opening** — `fo -n` prints the exact commands instead of
  running them, without touching the cache.

### Configuration

The opener mapping table lives at
`${XDG_CONFIG_HOME:-~/.config}/fo/opener.conf` (override the path with
`FO_OPENER_CONF`):

```ini
# extension = command with optional args (split on whitespace)
pdf = okular --unique
txt = kate
png = gwenview

# MIME fallback: a key containing "/" glob-matches the type reported by
# file(1); checked only when no extension matched — covers .bashrc, Makefile, …
text/* = !nvim

# a ! / & prefix before the command picks the run mode: ! = foreground, & = detached
md  = !nvim
pdf = &okular
```

- The extension is matched case-insensitively against the picked file's.
- A MIME entry (key containing `/`) is glob-matched, case-insensitively,
  against the MIME type reported by `file(1)`; it is consulted only when no
  extension rule matched, and skipped entirely if `file` is missing. First
  match wins — put specific keys (e.g. `text/x-shellscript`) before
  wildcards like `text/*`.
- The value is split on whitespace into a command plus arguments; arguments
  containing spaces and end-of-line comments are not supported.
- A `!` / `&` prefix may be glued to the command (`!nvim`) or separated by
  whitespace (`! nvim`) — both are equivalent.
- Per-file lookup order: explicit `OPENER` argument → mapping table
  (extensions first, then MIME) → `xdg-open` (Linux) / `open` (macOS).

### Usage

```bash
fo                        # pick in the current directory, open with the default opener
fo kate                   # pick, open explicitly with kate
fo -d ~/src               # search under ~/src instead
fo -l                     # reuse the directory from the last -d
fo -m                     # multi-select; each picked file is opened in turn
fo -p                     # built-in preview (bat/chafa/viu/pdftotext)
fo -H -I                  # hidden files and no .gitignore (fd only)
fo -n                     # dry-run: print the commands, open nothing
fo -t                     # run all openers in the foreground
fo -x                     # run all openers detached
fo -- --multi --height 40%   # args after -- go straight to fzf
```

- `-d DIR` searches under DIR (default `.`); when combined with `-l`, the
  explicit `-d` wins (with a warning).
- `-l` / `--last` reuses the directory recorded by the previous `-d`
  (kept in the cache); with no record yet it is a hard error.
- `-H` / `--hidden` includes hidden files — a no-op under the `find`
  fallback, which never hides them anyway. `-I` / `--no-ignore` skips
  `.gitignore` (fd/fdfind only; under `find` it warns and is ignored).
- `-p` / `--preview` adds an fzf preview pane assembled from whatever is
  installed: `bat` for text, `chafa`/`viu` for images, `pdftotext` for
  PDFs, plain `head` otherwise.
- `-t` / `--foreground` runs every opener in the foreground (blocks until
  exit; multi-select opens them one by one); `-x` / `--detach` runs every
  opener detached (returns the terminal at once; closing it later is
  harmless). When both are given, the later one wins.
- `-n` / `--dry-run` prints the whole pipeline (prefixed `would run:`) and
  each per-file open command (prefixed `would run (fg):` /
  `would run (detach):` per the run mode); fzf still runs for selection,
  but nothing opens and neither the last directory nor history are written.
- `--` passes everything after it to fzf verbatim; a conflicting fzf flag
  (its own `--preview`, say) wins over `-p`.
- Only one positional `OPENER` is accepted, and it may appear anywhere —
  parsing is order-independent.

### Behavior

- Candidates come from `fd`, then `fdfind`, then `find` — the first
  available wins.
- Openers run either in the foreground or detached; the mode is
  auto-detected with this priority: the mapping table's `!` (foreground) /
  `&` (detached) prefix → the `-t` / `-x` switches → the built-in TUI list
  (nvim/vim/less/htop, …) → no display server (SSH / bare TTY) → detached
  by default (GUI programs).
- Foreground openers block until exit; a non-zero exit only draws a
  warning. Detached openers run under `setsid -f` when available,
  otherwise backgrounded with `disown` and with all file descriptors
  redirected, so the opener outlives the script.
- The last directory and a history log (`timestamp \t opener \t file`)
  live in `${XDG_CACHE_HOME:-~/.cache}/fo`; cache writes are best-effort
  and never fatal (read-only FS / no HOME still work, with warnings).
- An extension is only recognized when the file's last `.` sits in the
  name body — dotfiles like `.gitignore` never match extension entries;
  they, and extension-less files like `Makefile`, are covered by the MIME
  layer instead (see Configuration).
- Canceling fzf (Esc / Ctrl-C) or picking nothing exits `0`; a real fzf
  failure exits `1` with a message on stderr.
- History rows are appended on every real open; dry-run appends nothing.

### Cheatsheet

| Command           | Effect                                               |
| ----------------- | ---------------------------------------------------- |
| `fo`              | pick in the current directory, open with the default |
| `fo kate`         | pick, open explicitly with kate                      |
| `fo -d ~/src`     | search under ~/src                                   |
| `fo -l`           | reuse the last searched directory                    |
| `fo -m`           | pick several files, open each in turn                |
| `fo -p`           | built-in preview pane (bat/chafa/viu/pdftotext)      |
| `fo -H` / `fo -I` | hidden files / skip .gitignore (fd only)             |
| `fo -n`           | print what would run instead of opening              |
| `fo -t`           | run all openers in the foreground                    |
| `fo -x`           | run all openers detached                             |
| `fo -- --multi`   | pass extra flags straight to fzf                     |
| `fo -h`           | show the usage text                                  |

### FAQ

**Why bash >= 4?**

The script lowercases extensions with `${var,,}`; macOS's default bash 3.2
cannot run it. Install Homebrew bash or use Linux.

**Why doesn't my mapping entry take arguments with spaces?**

Values are split on whitespace by design — a deliberate trade-off of the
one-file config format. Wrap such a command in a tiny wrapper script, or
pass an explicit `OPENER` instead.

**Why doesn't `.gitignore` match a mapping entry?**

An extension exists only when the last `.` sits in the name body; dotfiles
therefore have no extension at all. Cover them with a MIME entry instead
(`text/* = !nvim`) — `.gitignore`/`.bashrc` are reported as `text/plain`
and match.

**Why does canceling fzf exit 0?**

Abandoning the pick is a normal outcome, not an error — same as fzf's own
conventions; only a real fzf failure (e.g. a bad extra flag) is fatal.

---

## lsport

`lsport` answers one question: who is listening on this port? It lists
listening TCP (or UDP) sockets and resolves each to a PID, user, start time,
and command line — and can optionally send `SIGTERM` to the process that
holds a port, with a confirmation prompt or a dry-run. On Linux it reads
`ss`, elsewhere it uses `lsof`, and process details come from `ps` /
`/proc`. Single file, Python 3.8+, standard library only.

### See it in 10 seconds

```bash
lsport                    # list every listening TCP port
lsport 8080 5432          # only these ports (numbers or service names like http)
lsport -u 5353            # UDP instead of TCP
lsport -k -n 8080         # dry-run: print what would be killed, send nothing
```

```console
$ lsport 8080
PORT        PID  USER       STARTED                  COMMAND
8080/tcp    1234  alice      Mon Dec 28 10:00:00 2026 node server.js
```

### Use cases

- **Find the process behind a port** — `lsport 8080` tells you the PID,
  user, start time, and command line in one line; port numbers and service
  names from `/etc/services` both work.
- **Free a stuck port safely** — `lsport -k 8080` asks before sending
  `SIGTERM`; `-n` shows what would happen and sends nothing, `-y` skips the
  prompt.
- **Inspect, not just list** — `lsport -v 8080` prints the full command line
  when it is truncated, and shows the process working directory when it is
  readable.
- **See UDP listeners too** — `lsport -u` switches to UDP sockets.
- **Check what a service name resolves to** — `lsport http` is the same as
  looking up the port in `/etc/services` yourself.

### Configuration

Everything is configured at the top of the script (no env vars, no config
files) — edit and use:

```python
YES_WORD    = "y"   # word typed at the kill confirmation prompt
CMD_WIDTH   = 60    # command-line display width unless --verbose
CMD_TIMEOUT = 5     # timeout for ss/lsof/ps calls (seconds)
```

### Usage

```bash
lsport                    # all listening TCP ports
lsport 8080               # only port 8080
lsport http 5432          # service names work too
lsport -u 5353            # UDP listeners
lsport -v 8080            # full command line and cwd
lsport -k 8080            # send SIGTERM, with confirmation
lsport -k -y 8080         # send SIGTERM, no confirmation
lsport -k -n 8080         # dry-run: print only what would happen
```

| Option            | Meaning                                                      |
| ----------------- | ------------------------------------------------------------ |
| `-u`, `--udp`     | look at UDP instead of TCP                                   |
| `-v`, `--verbose` | show the full command line (and cwd when available)          |
| `-k`, `--kill`    | send `SIGTERM` to the process holding the port               |
| `-n`, `--dry-run` | only with `-k`; print the action instead of sending a signal |
| `-y`, `--yes`     | skip the kill confirmation prompt                            |

### Behavior

- On Linux the data source is `ss -ltnpH` (TCP) / `ss -lunpH` (UDP); on
  macOS and other systems it is `lsof`. Process details come from `/proc`
  plus `ps`; anything unreadable is simply omitted.
- Rows are sorted by port and PID. With no positional ports, every listening
  port is shown; otherwise only the given ports are listed.
- Without root, other users' processes show `-` for PID and `?` elsewhere —
  the kernel simply does not hand out those details to non-owners.
- `-k` sends `SIGTERM` and nothing else. It refuses `PID 1` and its own PID;
  a process that disappears first or lacks permission is reported instead of
  failing the run.
- `-n` requires `-k`; `-k` requires at least one port. Unknown port/service
  names exit `2`; missing both `ss` and `lsof` exits `3`.

### Cheatsheet

| Command             | Effect                                  |
| ------------------- | --------------------------------------- |
| `lsport`            | list all listening TCP ports            |
| `lsport 8080`       | only port 8080                          |
| `lsport http`       | resolve a service name to its port      |
| `lsport -u 5353`    | UDP instead of TCP                      |
| `lsport -v 8080`    | full command line and cwd               |
| `lsport -k 8080`    | send `SIGTERM`, asking first            |
| `lsport -k -y 8080` | send `SIGTERM` without asking           |
| `lsport -k -n 8080` | dry-run: print the action, send nothing |

### FAQ

**Why can't I see other users' PIDs?**

The kernel only exposes PID and process details to the process owner (or
root). `lsport` shows what the kernel allows and marks the rest as unknown.

**What does `-k` actually send?**

Only `SIGTERM`, one prompt per target PID unless `-y` is given, and never to
`PID 1` or to `lsport` itself. Use `-n` first if you want to see what would
happen.

**What if neither `ss` nor `lsof` is installed?**

The tool exits `3` with a message; it does not guess.

---

## ding

`ding` waits for something to finish and then tells you: run a command, wait
for a PID to exit, wait for a port to start listening, or wait for a file to
appear — then log the outcome and duration and send a notification, and
optionally run a custom command via `-d` / `--on-done`. Waiting modes probe
at a fixed interval, and every mode shares the same timeout, quiet, logging,
notification, and exit-code behavior. Single file, Python 3.8+, standard
library only.

### See it in 10 seconds

```bash
ding -- true                       # run a quick command; logs and notifies
ding -t 5 -w 8080                  # wait up to 5 s for local port 8080
ding -l 5                          # show the last 5 log entries
```

```console
$ ding -- true
ding: 成功，用时 0s · true
$ ding -l 2
2026-12-28T12:00:00  ok               0s  true
```

The per-run summary goes to stderr; the log line goes to
`~/.local/state/ding.log`; the notification is sent unless `-q` is given.
Command stdout/stderr is inherited untouched — `ding` records only the
outcome and elapsed time, not the command's output.

### Use cases

- **Stop watching long builds and tests** — prefix or wrap the command:
  `ding -- make test`; walk away and get a desktop notification with the
  result and duration when it finishes.
- **Wait for a service before testing** — `ding -t 60 -w 5432` blocks until
  the database accepts TCP connections, or exits `124` after a minute.
- **Wait for a background process** — `ding -p 12345` waits until that PID
  is gone; useful after detaching a daemon or a long-running job.
- **Wait for a lock or marker file** — `ding -f /tmp/x.lock` waits until the
  path exists (either a file or a directory); `~` is expanded.
- **Run a custom command on completion** — `ding -d 'say done' -p 12345`
  executes `CMD` through a shell after logging and notifying; this run's
  outcome is passed via `DING_*` environment variables.
- **Keep a history, skip the popup** — each completed command or wait run is
  appended to `~/.local/state/ding.log`; `-q` suppresses only the notification.

### Modes

Exactly one mode may be selected per invocation. With no mode, `ding` prints
the help text and exits `2`; combining modes is a usage error and also exits
`2`.

| Mode    | Invocation             | Waits until / does                                                   |
| ------- | ---------------------- | -------------------------------------------------------------------- |
| Command | `ding [--] CMD [ARG…]` | command exits; its exit code is passed through                       |
| PID     | `ding -p PID`          | process `PID` no longer exists                                       |
| Port    | `ding -w [HOST:]PORT`  | a TCP connection to `HOST:PORT` succeeds                             |
| File    | `ding -f PATH`         | `PATH` exists (`~` expanded)                                         |
| Log     | `ding -l [N]`          | does not wait; prints the most recent `N` log entries (default `20`) |

- Command mode runs the command without a shell, so shell syntax needs an
  explicit shell (`ding -- sh -c 'make test | tail'`). When the command does
  not start with `-`, `ding cmd args` works too; use `--` whenever command
  arguments could look like `ding` flags.
- PID mode requires a positive integer; liveness is checked with
  `os.kill(PID, 0)` — a permission error still counts as alive.
- Port mode defaults the host to `127.0.0.1`; `HOST:PORT` and bracketed IPv6
  such as `[::1]:5432` are accepted. Each probe attempts a TCP connection with
  a 1-second timeout.
- File mode checks `os.path.exists` (no globbing); waiting for a directory
  works the same as waiting for a file.
- Log mode prints one formatted line per entry and exits `0`; if no log file
  exists yet it prints `ding: 还没有日志` on stderr and still exits `0`.

### Configuration

Everything is configured at the top of the script (no env vars, no config
files) — edit and use:

```python
LOG_PATH  = os.path.expanduser("~/.local/state/ding.log")  # TSV log file
INTERVAL  = 2.0    # default probe interval in seconds
NOTIFY_APP = "ding"  # application name shown by notify-send
NOTIFY_MS  = 8000    # notify-send display duration in milliseconds
```

The log directory is created on demand. Log write failures are reported on
stderr but never abort the run; notification failures are ignored.

### Notifications and logging

Notifications are attempted in this order:

1. `notify-send` on Linux/desktops that provide it (`-u normal` on success,
   `-u critical` on failure/timeout/interrupt, `-t 8000` display time);
2. `osascript` on macOS (`display notification`), when running on Darwin;
3. fallback: writes `ding: <title>` into the terminal title (OSC sequence)
   and rings the terminal bell.

Unless `-q` / `--quiet` is given, the notification title is the outcome
(`成功`, `失败 (退出码 N)`, `超时`, `中断`, or the wait-mode success label) and
the body is the formatted duration plus the command/description truncated to
80 characters. The summary printed to stderr is always emitted, quiet or not.

Each run except an unknown command appends one tab-separated line to the log:

```text
2026-12-28T12:00:00<TAB>ok<TAB>0<TAB>true
```

Columns are: local timestamp (`%Y-%m-%dT%H:%M:%S`), status (`ok`, `rc=N`,
`timeout`, `interrupt`), integer elapsed seconds, and the command (joined with
`shlex` quoting) or wait description such as `PID 123 退出`,
`端口 127.0.0.1:8080 开放`, or `文件 /tmp/x.lock 出现`. `-l [N]` parses the
four columns and prints a readable table; malformed lines are printed raw.

### Run a custom command when done

`-d CMD` / `--on-done CMD` runs `CMD` through a shell at the end of a run
(after logging, the stderr summary, and the notification). Pipelines,
redirections, and `&&` all work; the command's stdout/stderr is inherited
untouched.

```bash
ding -d 'say done' -p 12345                      # voice note when a PID exits
ding -d 'cp build/out.bin ~/tmp/' -f build/done  # fetch results when a marker appears
ding -d '[ "$DING_STATUS" = ok ] && say passed' -- make test
```

The command reads this run's outcome from the environment:

| Variable       | Content                                                          |
| -------------- | ---------------------------------------------------------------- |
| `$DING_STATUS` | `ok` / `rc=N` / `timeout` / `interrupt`                          |
| `$DING_RC`     | numeric exit code (`124` on timeout, `130` on interrupt)         |
| `$DING_SECS`   | human-readable duration (e.g. `1m30s`)                           |
| `$DING_WHAT`   | description text, same as the log's fourth column                |
| `$DING_LABEL`  | notification title text (`成功`, `失败 (退出码 N)`, `超时`, `中断`) |

Behavior: all four outcomes trigger the command (filter on `$DING_STATUS`
yourself if you only want success); the command's exit code never changes
`ding`'s own — a non-zero code only prints `ding: --on-done 退出码 N` on
stderr; `-q` suppresses notifications but not the command; `-l` ignores the
option; `CMD` must appear before the child command (everything after `--`
belongs to it).

### Usage

```bash
ding -- make test                  # run a command; notify result + duration
ding make test                     # same; `--` optional if command starts with no `-`
ding -- sh -c 'make test | tail'   # shell pipelines need an explicit shell
ding -p 12345                      # wait for PID 12345 to exit
ding -w 8080                       # wait for 127.0.0.1:8080 to listen
ding -w localhost:5432             # wait for a specific host
ding -w '[::1]:5432'               # bracketed IPv6 host
ding -f /tmp/x.lock                # wait for a path to appear
ding -t 600 -w 8080                # timeout after 600 s (exit 124)
ding -i 0.5 -f build/done          # probe every 0.5 s
ding -d 'say done' -p 12345        # run a custom command on completion
ding -d 'say passed' -- make test  # voice note on success only ($DING_STATUS)
ding -q -- make test               # log only, no popup
ding -l                            # show the last 20 log entries
ding -l 10                         # show the last 10
```

| Option                     | Meaning                                                    |
| -------------------------- | ---------------------------------------------------------- |
| `-p`, `--pid PID`          | wait for PID to exit                                       |
| `-w`, `--wait-port TARGET` | wait for `[HOST:]PORT` to accept TCP connections           |
| `-f`, `--wait-file PATH`   | wait for PATH to appear                                    |
| `-i`, `--interval SEC`     | probe interval for wait modes (default `2.0`)              |
| `-t`, `--timeout SEC`      | maximum wait/run time; timeout exits `124`                 |
| `-d`, `--on-done CMD`      | custom command run through a shell on completion           |
| `-q`, `--quiet`            | do not send notifications; still log and print the summary |
| `-l`, `--log [N]`          | show the last `N` log entries (default `20`)               |

### Behavior

- The five modes are mutually exclusive; exactly one must be selected. No
  arguments prints help and exits `2`; conflicting modes, a non-positive PID,
  or a malformed `-w` target trigger an argparse error and exit `2`.
- Command mode uses `subprocess.run` with inherited stdout/stderr. If `-t`
  expires, the child is killed and reaped, and `ding` exits `124`; a missing
  executable prints `ding: 找不到命令: …` on stderr and exits `127` without
  logging or notifying; Ctrl-C exits `130`.
- Wait modes print `ding: 等待 <what> …（Ctrl-C 取消）` on stderr, probe once
  immediately, then sleep `--interval` between probes. A probe that succeeds
  exits `0`; exceeding `--timeout` exits `124`; Ctrl-C exits `130` and logs
  `interrupt`. Timeout only stops waiting — it does not kill the watched PID
  or remove the watched file.
- A command's own exit code is propagated as-is (including non-zero values);
  notification/log status distinguishes successful (`ok`) from failed
  (`rc=N`) runs.
- `-d` / `--on-done` runs its command at the end of a run (after logging,
  the summary, and the notification): all outcomes trigger it, its exit code
  never changes `ding`'s, `-q` does not suppress it, and `-l` ignores it;
  when the command is missing (exit `127`) nothing ran, so it is not
  triggered.
- `-l` is read-only and exits `0` even when the log is missing or empty.
- `__main__` catches a top-level KeyboardInterrupt and exits `130`.

### Cheatsheet

| Command                  | Effect                                        |
| ------------------------ | --------------------------------------------- |
| `ding -- make test`      | run command, notify + log on finish           |
| `ding -p 12345`          | wait for PID 12345 to exit                    |
| `ding -w 8080`           | wait for local port 8080                      |
| `ding -w host:5432`      | wait for host:5432                            |
| `ding -f path`           | wait for a file/directory to appear           |
| `ding -t 600 -w 8080`    | wait at most 600 seconds (timeout exit `124`) |
| `ding -i 0.5 -w 8080`    | probe every 0.5 seconds                       |
| `ding -d 'say done' …`   | run a custom command on completion            |
| `ding -q -- make test`   | log only; suppress notifications              |
| `ding -l` / `ding -l 10` | show recent log entries (default 20)          |
| `ding -h`                | show usage text                               |

### FAQ

**Why does `ding` need `--` before the command?**

Options before `--` are parsed by `ding`; without the separator, a command
argument that matches one of `ding`'s own flags (e.g. `-p` or `-t`) can be
consumed by `ding` instead of reaching the program. `ding make test` works
when nothing looks like a flag; `ding -- make -j4` is the unambiguous form.

**Does it capture the command's output?**

No. The child inherits stdout and stderr, so output streams to your terminal
as usual; the log records only status, elapsed seconds, and the quoted
command. Redirect the command's output yourself if you need it later.

**What happens on timeout?**

Command mode kills and reaps the child and exits `124`. Wait modes stop
polling and exit `124`, leaving the watched process/file untouched.

**What exit codes does it use?**

The child command's exit code in command mode; `124` on timeout; `127` when
the command cannot be found; `130` on Ctrl-C; `2` for argument/usage errors;
`0` for successful waits and for `-l`. The `-d` command's exit code is not
among these — it only prints a stderr note and never changes `ding`'s exit
code.

**What if there is no desktop notification daemon?**

`notify-send` is tried first, then `osascript` on macOS, then the terminal
title plus bell fallback. The result is still printed on stderr and written to
the log, so `ding -l` always shows what happened.
