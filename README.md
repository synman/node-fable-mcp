# node-fable-mcp

One-shot headless Fable consultations through a configured command and an
optional account switcher — a FastMCP stdio server exposing exactly three tools:

| Tool | What it does | Costs money |
|---|---|---|
| `fable_prepare` | Turn a short order and some paths into the full brief and the call to make, and name what only the caller can supply. Start here | No |
| `fable_consult` | Launch (or resume) a role-framed headless consultation — adversarial_review, review_diff, plan, diagnose, implement | **Yes** (canary: $0.557 for a two-word brief) |
| `fable_headroom` | Read-only per-account Fable eligibility (utilization windows, 5h/7d gate, Fable-headroom rank, cooldowns, selector pick) | No |

Nothing about the machine is written in this repository. The command that runs a
consultation, the account switcher that wraps it, the argument templates, the
model ids, the tool names granted and denied, and every directory it reads are
**settings** (see the settings table below). A node that configures none of them
refuses a consultation with a clear "not configured" error before anything
launches, so it spends nothing.

Most consultations run through the switcher launch template
(`switcher_command` + `command_args`); a consultation on the account that is
the **current default login** drops the switcher and runs `command` +
`command_args` directly, because a switcher cannot swap into the login it is
already on. Either way the launch is a fresh empty scratch cwd, minimal env (only
what the `child_env_*` settings name), its own process group, with the brief on
**stdin** (never argv) and the constructed role system prompt handed as a file
through `system_prompt_args`. Secrets in the assembled prompt refuse the call
outright (patterns kept in one module, `services/node_fable/secret_patterns.py` —
never redact-and-send).

An account is selected from the `accounts` list by four terms: not `disabled`, 5h
available > 0 (a 5h window that was never reported is unknown and passes),
7d available > 0, and among those the greatest remaining Fable availability. An account
in rate-limit cooldown, or missing from the accounts snapshot, is also left out. Being the active login is **not** a term — it selects
the launch path above, never eligibility.

## Guides

- [Operator's guide](docs/operators-guide.md): run it day to day.
- [Install guide](docs/install-guide.md): install, first run, upgrade, uninstall.
- [Troubleshooting](docs/troubleshooting.md): find your symptom and fix it.
- [Glossary](docs/glossary.md): what each term means.

## Prerequisites

- **Python 3.12+** with the `mcp` package, 1.26 or a 2.x (for example in a virtualenv).
  The served skill `fable-consultations` needs `mcp[skills]` 2.4 or later, which
  brings PyYAML. Without it the tools are served alone and stderr says so.
- **A consultation command** that takes the arguments your templates build and
  reads the brief on stdin. Set `command` (direct launch) and, when accounts are
  switched, `switcher_command` (a template with an `{account}` token).
- **An accounts command** that prints the accounts snapshot as JSON (format below)
  — set `accounts_command`.
- **`accounts`** — comma-separated candidate account emails. Required; the
  server fails closed without it (portable code ships no personal emails).
- Optional: your own secret-pattern list. The built-in list is
  `services/node_fable/secret_patterns.py`; `secret_patterns_path` points at a
  JSON file (a list of `{"pattern": <regex>, "label": <class>}`) or at a `.py`
  file defining `SECRET_PATTERNS` (a list of `(regex, label)` pairs) that replaces it.

## Dependencies

Always needed, and listed in `requirements.txt`:

- `mcp` 1.26 or a 2.x, the MCP SDK.
- `anyio` and `pydantic`, which the server also imports.

For the served skill only: `mcp[skills]` 2.4 or later, which brings PyYAML.

Outside programs: the consultation command, the accounts command and, when
accounts are switched, the switcher command, each named by a setting.

`git`, which `fable_prepare` uses to read a repository's state. Without it the draft
lacks the commit and the files not committed.

For tests only: `pytest`, `pytest-xdist`, `pytest-timeout` and the same `git`.

## Setup

```bash
cd node-fable-mcp
python3 -m pytest tests/ -q     # the command and switcher are faked — no spend
```

No install step: the entry point is `services/node-fable-mcp.py`, which
bootstraps its own `sys.path` (the `services/node_fable` package sits beside it).
Then write the settings.

### Settings

A setting is read from, in order: the environment variable `NODE_FABLE_<KEY>` (the
key in upper case), the JSON config file, a neutral default. The config file is
`$NODE_FABLE_CONFIG`, else `$XDG_CONFIG_HOME/node-fable-mcp/config.json`, else
`~/.config/node-fable-mcp/config.json`. It is one flat JSON object of string
values; a missing file is empty and an unreadable or malformed one is an error.
A list or map setting is a JSON string inside that file. A blank value counts as
unset.

In a launch template (a JSON argv list) an element may contain `{name}` tokens that
the launch fills in; an element that is exactly a list token (`{tools}`) becomes
one element per value. Tokens by setting: `switcher_command` takes `{account}`;
`command_args` takes `{model}`, `{effort}`, `{mcp_config}`, `{settings}`,
`{budget_usd}`; `allowed_tools_args`, `builtin_tools_args` and `disallowed_tools_args` take `{tools}`;
`add_dir_args` takes `{dir}`; `system_prompt_args` takes `{file}`; `resume_args` and
`new_session_args` take `{session_id}`. A token the launch does not supply is an
error, never an empty string. The two payload templates are JSON objects:
`mcp_config_template` carries the string `"{servers}"` where the granted servers go,
`settings_template` carries `"{deny}"` where the generated deny list goes.

A safety list (`forbidden_roots`, `git_write_deny_tools`, `excluded_servers`,
`denied_tools`) must be stated: unset is refused as "not configured", and an
explicit `[]` is the operator's deliberate choice of none.

| Key | Env var | Neutral default | Controls |
|---|---|---|---|
| `config` | `NODE_FABLE_CONFIG` | `~/.config/node-fable-mcp/config.json` | Path of the config file (environment only) |
| `accounts` | `NODE_FABLE_ACCOUNTS` | none (required) | Comma-separated candidate account emails |
| `accounts_command` | `NODE_FABLE_ACCOUNTS_COMMAND` | none | JSON argv list of the command that prints the accounts snapshot |
| `accounts_timeout_s` | `NODE_FABLE_ACCOUNTS_TIMEOUT_S` | `60` | Time limit of the accounts command |
| `models` | `NODE_FABLE_MODELS` | none | JSON list of the model ids a consult may name, in fallback order: a model's versions newest first, then the next less capable model's versions. A declined prompt moves down this list |
| `default_model` | `NODE_FABLE_DEFAULT_MODEL` | first listed model | Names a model family, by any of its versions or with no version. The model used when the caller names none is the newest version of that family in `models`, by number; it launches through the switcher, the others launch directly |
| `primary_model_prefix` | `NODE_FABLE_PRIMARY_MODEL_PREFIX` | the default model | A reply from a model whose id starts with this carries no fallback banner |
| `pinned_accounts` | `NODE_FABLE_PINNED_ACCOUNTS` | none | JSON object, model id to account address. A model named here always runs on that account: through the switcher, or directly when that account is the active login. It skips the selector, never fails over, and carries no fallback banner when it answers. Each model must be in `models` |
| `command` | `NODE_FABLE_COMMAND` | none | JSON argv prefix that runs the consultation command directly |
| `switcher_command` | `NODE_FABLE_SWITCHER_COMMAND` | none | JSON argv template that runs it under a selected account |
| `command_args` | `NODE_FABLE_COMMAND_ARGS` | none | Argument template of every launch |
| `allowed_tools_args` | `NODE_FABLE_ALLOWED_TOOLS_ARGS` | none | Argument group that passes the allowed tool names |
| `builtin_tools_args` | `NODE_FABLE_BUILTIN_TOOLS_ARGS` | none (required when `builtin_tools` is set) | Argument group that names the only built-in tools the command may offer |
| `disallowed_tools_args` | `NODE_FABLE_DISALLOWED_TOOLS_ARGS` | none | Argument group that passes the denied tool names |
| `add_dir_args` | `NODE_FABLE_ADD_DIR_ARGS` | none | Argument group that grants one directory (once per granted directory) |
| `system_prompt_args` | `NODE_FABLE_SYSTEM_PROMPT_ARGS` | none | Argument group that passes the system-prompt file path |
| `resume_args` | `NODE_FABLE_RESUME_ARGS` | none | Argument group that resumes a session |
| `new_session_args` | `NODE_FABLE_NEW_SESSION_ARGS` | none | Argument group that assigns a new session id |
| `allowed_tools` | `NODE_FABLE_ALLOWED_TOOLS` | none (no tool) | JSON list of the tool names an unarmed call may use |
| `builtin_tools` | `NODE_FABLE_BUILTIN_TOOLS` | none (the command offers all of its own) | JSON list of the command's own tools an unarmed run may see. An armed run sees `armed_tools` too. Set it: `allowed_tools` alone hides nothing |
| `git_read_tool_prefix` | `NODE_FABLE_GIT_READ_TOOL_PREFIX` | none | Text placed before `git_status` in the unarmed role prompt, so it names the granted git read tool by qualified name |
| `armed_tools` | `NODE_FABLE_ARMED_TOOLS` | none | JSON list of the tool names `confirmed=True` adds |
| `git_write_deny_tools` | `NODE_FABLE_GIT_WRITE_DENY_TOOLS` | none (required unless the caller overrides) | JSON list of tool patterns that deny git commit and push on every launch |
| `mcp_config_template` | `NODE_FABLE_MCP_CONFIG_TEMPLATE` | none | JSON object template of the MCP-config payload |
| `settings_template` | `NODE_FABLE_SETTINGS_TEMPLATE` | none | JSON object template of the settings payload. If your command changes models by itself after a safeguard stop, turn that off here: otherwise it answers a flagged request on a model of its own choice, and the `models` order is skipped |
| `excluded_servers` | `NODE_FABLE_EXCLUDED_SERVERS` | none (required) | JSON list of MCP servers never granted |
| `denied_tools` | `NODE_FABLE_DENIED_TOOLS` | none (required) | JSON list of qualified tool names never granted, whatever the census says |
| `forbidden_roots` | `NODE_FABLE_FORBIDDEN_ROOTS` | none (required when a path is granted) | JSON list of paths never grantable, directly or by an ancestor |
| `jargon_map` | `NODE_FABLE_JARGON_MAP` | none | JSON object, term to plain replacement, applied to the built role prompt and to the prose of the brief. For house words only, never to soften what a brief asks for |
| `mcp_registry_paths` | `NODE_FABLE_MCP_REGISTRY_PATHS` | none | JSON list of files holding `mcpServers` registrations, a later file wins |
| `mcp_census_path` | `NODE_FABLE_MCP_CENSUS_PATH` | `~/.node-fable-mcp/mcp-tool-census.json` | Persisted read-only tool census used to build the per-launch grant |
| `workspace_paths_path` | `NODE_FABLE_WORKSPACE_PATHS_PATH` | `~/.node-fable-mcp/workspace-paths` | Optional `key=path` file the census uses to locate server source |
| `child_env_passthrough` | `NODE_FABLE_CHILD_ENV_PASSTHROUGH` | none (empty environment) | JSON list of environment variable names copied to a launched child |
| `child_env_user_var` | `NODE_FABLE_CHILD_ENV_USER_VAR` | none | Name of the variable carrying the account's user name; set from this process or the home directory's base name |
| `child_env_set` | `NODE_FABLE_CHILD_ENV_SET` | none | JSON object of fixed variables set for a launched child |
| `secret_patterns_path` | `NODE_FABLE_SECRET_PATTERNS_PATH` | built-in list | JSON file, or `.py` file defining `SECRET_PATTERNS`, that replaces the built-in secret patterns |
| `extra_internal_tlds` | `NODE_FABLE_EXTRA_INTERNAL_TLDS` | none | Comma-separated extra top-level domains the optional hostname aliasing treats as internal |
| `max_budget_usd` | `NODE_FABLE_MAX_BUDGET_USD` | `50.00` | Spend cap per launch, passed through `{budget_usd}`. A declined call that moves down the `models` list is a new launch on each model. That never stops an agent from calling |
| `timeout_s` | `NODE_FABLE_TIMEOUT_S` | `3600` | Subprocess timeout; on expiry the whole process group is killed (a `plan` at high effort died at an earlier 900s default with all work lost) |
| `cooldown_s` | `NODE_FABLE_COOLDOWN_S` | `3600` | How long a rate-limited account is held out of the selector |
| `log_level` | `NODE_FABLE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO` or `WARNING`; read at start |
| `log_switch` | `NODE_FABLE_LOG_SWITCH` | `$XDG_CONFIG_HOME/node-fable-mcp/log-switch`, else `~/.config/node-fable-mcp/log-switch` | File that changes the level of a running server |
| `state_dir` | `NODE_FABLE_STATE_DIR` | `~/.node-fable-mcp` | Shared call-state, per-account locks and scratch directories |

### Accounts snapshot

`accounts_command` prints one JSON object on stdout:

```json
{"accounts": [
  {"email": "alpha@example.com", "number": "1", "is_active": false, "disabled": false,
   "usage_age_s": 12.0,
   "windows": [{"label": "5h", "pct_used": 10.0, "resets_at": "..."},
               {"label": "7d", "pct_used": 20.0, "resets_at": "..."},
               {"label": "Fable", "pct_used": 30.0, "resets_at": null}]}]}
```

`pct_used` is utilization (percent used). `windows` lists only the windows the
command measured; an account with no reading carries an empty list. Anything else
on stdout, a non-zero exit, a timeout, or a command that cannot start is a
structured `missing_dependency` error. The command is read-only by contract: this
server never asks it to switch, add or remove an account.

### Tool census

`python3 services/node-fable-census.py` reads each registered server's source and
writes the file named by `mcp_census_path`. A consultation is granted only the
servers in that file, and only their read-only tools.

A server is refused, not granted, when its source registers a tool the scan cannot
read. The receipt names the file and line. Shapes that refuse: `.tool` used
anywhere but as a decorator (two wrappers are allowed: a `def tool(..., **kwargs)`
method that passes `**kwargs` on, and its `*args` when it takes them, and a module function `def name(server, **kwargs)`
whose `decorate(fn)` ends in `return server.tool(**kwargs)(...)` with `fn` or a
`functools.wraps(fn)` wrapper, used only as a decorator in its own file), `add_tool`, a tool object built in code, a hand-written
`list_tools`, a proxied or mounted server, a tool name that is not a literal
string, and a file that does not parse.

When a local server's source has changed since it was measured, the next launch measures
that server again from its files and grants from the new result, so a tool added
since is classified too. If the new source cannot be read, the server is refused.
Local means its registration ends in the path of the file it starts. Any other, a
remote server or a package runner, is refused when its source changed, because the
build that answers may be another one: run the census once the new build is live.
The census file itself is not rewritten. The check reads the local source, so it
cannot see a remote server that was changed without it.

Before version 2.4.2 a changed server was refused until the census was run by hand.
Versions 2.4.2 and 2.4.3 also measured such a server from the local files.
To upgrade, restart the server. A server the census has never measured, or could
not read, still needs a census run.

Version 2.5.0 adds the `pinned_accounts` setting. It also moves a declined prompt down the `models` list by itself and keeps each declined prompt in `safeguard-stops.jsonl`. To upgrade, restart the server.

Version 2.5.1 says in the `fable_consult` text that such a call spends again on each model. To upgrade, restart the server.
Version 2.5.2 passes over a model the account cannot use, where 2.5.0 and 2.5.1 stopped the walk there. To upgrade, restart the server.

Version 2.5.3 no longer takes a 400 or 403 that only mentions the model, such as a prompt too long for it, as a model the account cannot use. To upgrade, restart the server.
Version 2.5.4 says the spend of that walk never stops an agent, and reads `default_model` as a family: the default is the newest version of it in `models`. A setting that names an older version now gives the newer one. To upgrade, restart the server.

Version 2.5.5 no longer reads the release date in an id such as `name-4-20250514` as a version number. To upgrade, restart the server.
Version 2.5.6 reads a safeguard stop from `stop_reason`. Before it, a real stop came back as `subprocess_error`, so the walk ended and nothing was recorded. It also says when to use Mythos, and cleans the brief before it is sent: see `clean_brief`. To upgrade, make `settings_template` stop your command from changing models by itself, then restart the server.
Version 2.5.7 can limit the command's own tools. Before it, an unarmed run was offered all of them: file edits were refused, but it could make a worktree, schedule a prompt or message another session. The role text now says which shell reads run, and a reviewer gives the full list when the brief asks for one. To upgrade, set `builtin_tools` and `builtin_tools_args`, then restart the server.
Version 2.6.0 helps a caller frame the request: the tool text asks for the parts of a sound brief, the skill holds a template, and `dry_run=True` shows the role text, the brief and what it lacks at no cost. To upgrade, restart the server.

Version 2.7.0 adds `fable_prepare`, which writes the brief from a short order. `model` also takes a family's own word, such as `mythos`, for its newest version. A paid call refuses a brief with an unfilled mark, and each answer carries `check_answer`. To upgrade, restart the server.

Version 2.8.0 takes a few words as the whole order, such as `mythos refactor export-tool`: `role` and `targets` are optional, and a target can be a name. To upgrade, restart the server.

Version 2.8.1 finds skills in any hidden folder of a root and names no other program in its code. To upgrade, restart the server.

Version 2.8.2 asks about an advisor that no configured model is named after, and no longer reads that word as part of the work's name. To upgrade, restart the server.

Version 2.8.3 says which words of a short order it read nothing from. To upgrade, restart the server.

Version 2.9.0 makes an answer easier to trust. The reply puts `result` last, so a client that shows only the start still shows how to check it, and the check now leaves a file. `fable_prepare` reads joined names in a long order, lists each path once, warns once for each folder, finds files named like credentials in all that is granted, and says which word set the job. `waited_s` says how long a call waited for its account, and `runs.jsonl` in the state directory keeps one line of counts for each launch. To upgrade, restart the server.

Version 2.9.1 refuses a grant of `/`, which earlier versions accepted although it holds every forbidden root. A bare `/` or `~/` in a long order is no longer read as the work. Upgrade and restart the server.

Version 2.9.2 keeps a house word that the quoted order or a file's own name has, so the brief never gives one thing two names. To upgrade, restart the server.

Version 2.7.1 stops `fable_prepare` from running a git filter that a surveyed repository names. In 2.7.0 it could. To upgrade, restart the server.

Version 2.6.1 makes a dry run refuse a resume that a real call would refuse. To upgrade, restart the server.

Version 2.4.5 could bring old sessions back after `call-state.json` was deleted.
Version 2.4.6 fixes that. To upgrade, restart the server.

## Logging

The server and the census command log to stderr, where the client keeps a stdio server's
log. This program writes no log file of its own. A line carries names, codes, counts and
times. It never carries a brief, a reply, a secret or an account address. An account
shows as the first eight hex digits of the SHA-256 of its address. A line from the MCP
SDK's own loggers keeps its level and error class, and its text is withheld, since it
can repeat what a client sent.

The call-state file is not a log. A session row not touched for 90 days is dropped, and
that session can no longer be resumed.

At `INFO` there is one line for each tool call, with its status, failure code and
time, and one at the start and end of each consultation, with role, account, session,
armed flag, return code and cost.

To change the level of a running server, write the switch file. It is read on the next
tool call. Remove the file to go back.

```bash
echo DEBUG > ~/.config/node-fable-mcp/log-switch
rm ~/.config/node-fable-mcp/log-switch
```

A line reads `LEVEL [logger] [until=<ISO time>]`, where the logger is `node_fable` or one
below it. A raised level ends by itself 60
minutes after the file was written, unless `until=` gives another time.

## Usage

### fable_headroom (spends no model money — check first)

```
fable_headroom()
→ {"status":"ok",
   "accounts":[{"email":"...","is_active":false,
                "windows":[{"label":"5h","pct_used":12.0,"resets_at":"..."},
                           {"label":"7d","pct_used":48.0,"resets_at":"..."},
                           {"label":"Fable","pct_used":30.0,"resets_at":null}],
                "five_h_avail":88.0,"five_h_measured":true,"seven_d_avail":52.0,
                "fable_headroom":70.0,"gate_ok":true,
                "usage_age_s":42.1,"in_cooldown":false}, ...],
   "selector_would_pick":"..."}
```

Percentages are **utilization** (% used); headroom ("available") = 100 −
window pct. Eligibility is a GATE, not a single figure — an account must
show `seven_d_avail > 0` **and**, when a 5h window was reported,
`five_h_avail > 0` to be a candidate at all; among gate-passing accounts, the
selector ranks by `fable_headroom` alone (the per-model Fable window's own
headroom, not the minimum of it and 5h). A 7d window the accounts command never
reported (missing, not merely exhausted) FAILS the gate — "not measured" is
never voted as "passed". A missing 5h window is unknown, not exhausted, and
does not fail it: `five_h_avail` is `null`, `five_h_measured` is `false`, and the
gate rests on the 7d window; a 5h window that is present at 0 still removes the
account. A `fable_consult` that picked such an account carries
`five_h_measured: false` in its result (`null` on a resume or a direct fallback
tier, where no selector reading was taken). A missing Fable reading only affects
rank (that account still qualifies, ranked last, disclosed via
`fable_headroom: null`).
`usage_age_s` is the staleness of the usage snapshot. The call is a read, but not a
pure local one: the accounts command may fetch fresh usage for a stale account from
the account usage API and refresh tokens (and so rewrite a live credential file),
and the tool creates and prunes the local call-state file.

### The size of an answer

No tool answer passes 1,000,000 bytes as sent, because a stdio client can close a server that writes too much in one
message. The count is of the message, which carries the text twice with its quotes escaped, so it is a bit over twice the
text. A larger answer loses the ends of its longest lists and texts. The fields that say how the call ended stay. The
answer then carries one more field:

```json
"answer_cut": {"note": "...", "full_bytes": 24098360, "limit_bytes": 1000000,
               "fields": {"rows": {"total": 60000, "shown": 2383, "of": "rows"}}}
```

`fields` names each part that was cut, by its path in the answer. `of` is `rows`, `characters` or `keys`. The path `*`
means whole fields were left out, the largest first. A name with `.`, `[`, `]`, `*` or a quote in it is shown as `["name"]`. Any other count in the answer was taken before the cut. The whole reply
of a consultation stays in the transcript of its `session_id`, under the account that ran it, so read it there and do not
pay for the call again. The code is `services/node_fable/answer_size.py`.

### fable_prepare (free, start here)

```
fable_prepare(order="have your mythos advisor refactor the export tool")
# -> ready false, a draft brief, and missing: judged_by, about, not_here, their_bounds, my_bounds
fable_prepare(..., judged_by="/path/to/material/orders.md", about="...", not_here="none",
              their_bounds="...", my_bounds="...")
# -> ready true: pass brief and everything in call to fable_consult
```

A short order is an advisor, what is wanted and a name, in any wording. "refactor", "diagnose", "plan" and
"diff" do as they say, and any other verb, such as "attack" or "take a look at", means a review. The advisor is a model family in `models`. The
name is looked up in the source roots (`workspace_paths_path`), the registered servers
(`mcp_registry_paths`), and the folders and skills just inside each root. A name with no match or
too many comes back in `missing` with the choices. When several match, those under the folder the
server was started in are taken, and `before` names the others. In a longer order only a path, or a
joined name such as `export-tool` written in full, is read, so it may need `targets`. A tracker, a note or
a ticket is never found by name: save its text as a file and pass that.

It reads names, sizes and the repository's state, never the content of a file. It picks the parts of
the answer from the role and from words in the order, such as "refactor", "plan" and "results".
`before` says what it found: files not committed, files the repository leaves out, a grant that is
wider than one file, names that look like credentials. A mark it leaves in the draft (`<<FILL`)
makes a paid call refuse the brief.

### fable_consult

```
# Unarmed review (read-only tool grants):
fable_consult(role="adversarial_review",
              brief="Review the locking design in call_state.py for races.",
              material=["/path/to/repo/services/node_fable"])

# Plan with granularity (there is no elaborate/orchestrate role — both are
# plan + scope):
fable_consult(role="plan", scope="per-file edits",
              brief="Plan the migration described in the material.",
              material=["/path/to/design.md"])

# Diagnose, then hand the artifact to an armed implement:
fable_consult(role="diagnose", target_repo="/path/to/repo",
              brief="Root-cause the flaky test_x.")
# → session_id "abc123"
fable_consult(role="implement", session_id="abc123", confirmed=True,
              target_repo="/path/to/repo",
              brief="Apply the fix you diagnosed; run the tests.")
```

Read the [fable_consult reference](#fable_consult-reference) before first use — it names all 13
caller-facing pitfalls (secret refusal, arming semantics, the git-write
deny, session/resume rules, the model-fallback ladder, cost,
and the plaintext-transcript exposure of granted material paths). The tool
description keeps the cost, write guard and credential rules and points here.

## fable_consult reference

The full caller-facing text of `fable_consult`: the thirteen numbered pitfalls, every
argument and the return shape. It lived in the tool's docstring until the tool
description had to fit the 2,048-character cap that MCP clients apply, so it is kept
here verbatim. The tool description carries the cost, the write guard, the credential
rules and a short argument list.

```text
Run a one-shot headless Fable consultation under a selected account.

WHEN TO USE: you need Fable-grade reasoning on a bounded artifact — an
adversarial review, a diff review, a plan, a root-cause diagnosis, or a
scoped implementation — and the material can be granted as local read
paths. NOT for interactive back-and-forth (each call is one headless
turn; resume exists only for the two sanctioned handoffs in pitfall 4),
and NOT for anything whose brief or material carries credentials.

Sibling: `fable_headroom` — the free read-only eligibility check; call it
first when unsure whether any account has capacity. This tool is the only
one that spends money.

WRITE GUARD: confirmed=False (default) launches UNARMED — read-only
tools (the `allowed_tools` setting plus the granted read-only MCP tools; git
reads go through a git tools server's granted read tools, there is NO shell
git path) and no write tools. confirmed=True
ARMS the consultation (the `armed_tools` setting) — a real, immediate
mutation surface on the granted directories. Set confirmed=True only on
explicit operator approval you can cite. Git commit/push stay denied in
BOTH states (see pitfall 3); git_write_override=True drops that deny for
this ONE call and requires a citable current-turn operator instruction —
the server cannot verify that instruction exists; this docstring carries
the bar.

PITFALLS (all thirteen, numbered — read before first use):
  (1) A secret-pattern hit in the assembled brief/system prompt REFUSES
      the whole call, never redacts. The scan covers the assembled
      prompt only — NOT what Fable's tools read post-spawn from granted
      paths.
  (2) confirmed=True on implement is a real immediate mutation with
      tests run, not a preview — call unarmed first and read the plan.
  (3) implement never commits/pushes THE LITERAL SHELL FORM regardless
      of confirmed (scoped git-write argv-pattern deny on every
      launch); git_write_override is operator-only, per-turn. Disclosed
      gap, not closed: a python-level or library-level commit
      (dulwich/GitPython called directly) carries no argv shape for
      this deny to match and is NOT caught — do not treat "never
      commits/pushes" as an absolute guarantee against a call already
      holding armed Bash access, only as the default posture. The real
      bound is that arming already required YOUR OWN citable operator
      confirmed=True, and implement's design intent is that you review
      and commit the returned diff yourself.
  (4) Only pass session_id back for arming an unarmed implement,
      handing a diagnose artifact to implement, or resuming
      adversarial_review's OWN prior adversarial_review session —
      review_diff given a session id is ALWAYS rejected as self-review
      (it never resumes), and adversarial_review given a session id
      from any other role is rejected as self-review too. For
      adversarial_review, resume ONLY when BOTH hold: material changes
      were made since that session last ran, AND Fable will benefit
      from the prior context in its analysis and decision-making —
      otherwise start fresh. This is a caller-judgment criterion, not a
      code-level gate; the server only enforces the same-role
      provenance check above.
  (5) A refusal against a resumed session means stop resuming it —
      reframe and go fresh (the server also refuses such resumes, as
      backstop).
  (6) There is no elaborate/orchestrate role — both live under `plan`
      with the `scope` param setting granularity.
  (7) session_id is account-pinned — resume targets its minted account
      only; if that account is exhausted (or the session expired) you
      use the fresh-with-artifact fallback, never a cross-account
      resume. The fallback procedure: issue a FRESH call handed the
      exact diff plus the SHA it was authored against as material, and
      have it re-verify the tree is still at that SHA before applying.
      On a direct-launch resume this pin is checked explicitly against the
      live active account and refused (account_mismatch) if the active
      login has changed since the session was minted — that check runs
      BEFORE any spawn, so a mismatch costs nothing.
  (8) Every call costs real dollars regardless of brief size (canary:
      $0.557 for two words) — do not spam trivial calls.
  (9) Six distinct failure classes come back: no_headroom /
      subprocess_error / malformed_output / timeout / refused /
      rate_limited — branch on each; refused detection is heuristic,
      and rate_limited attribution on error paths is ALSO heuristic
      (only an explicit api_error_status=429 is precise; window
      attribution comes from text markers and may be unattributable).
  (10) material paths must exist, be readable, and fall inside the
      granted directory roots; the paths in the `forbidden_roots` setting
      are never grantable — directly, or via any ancestor directory that
      contains them (granting $HOME is refused when a forbidden root lies
      under it).
  (11) Per-role default: high (adversarial_review, review_diff, plan,
      diagnose) or medium (implement) — pass effort explicitly to
      override it. Raising it costs real time: high measured ~108s,
      xhigh runs 240s+ (pitfall 8's per-call dollar cost applies at
      every effort level, not just high ones). Lowering it is the
      riskier direction because it hides itself: a low-effort call
      returns the identical JSON shape and reads as a confident,
      well-formed answer, with nothing in the payload flagging that a
      review, plan, or diagnosis ran shallower than a default-effort
      call would have — for roles whose whole value is depth, that
      makes a downgrade invisible at the point of use. max sees
      diminishing returns and may run slower still.
  (12) The model-fallback ladder is the `models` setting, in order. When the
      model that ran declines (refused), a fresh unarmed call moves down the
      list by itself, from the model it started on, until one answers. The
      reply then carries fallback_chain and fallback_notice, and its result
      opens with the notice. Each rung reached this way picks its account
      with the account selector; a pinned model keeps its own account. A
      rung that is rate limited, or whose model the account cannot use, is
      passed over. A stop by the service's own safeguards and a reply that
      declines in words both count, and safeguard_category names the policy
      area when the service gave one. The walk never climbs to an earlier
      model, so a Fable decline never reaches Mythos. An
      armed call and a resume never move down: they return refused, and
      naming the next model is then the caller's step. Every declined prompt
      is kept in safeguard-stops.jsonl in the state directory for review.
      The server holds no ladder state between calls.
  (13) Every material path you grant is read by Fable and persists in a
      PLAINTEXT transcript under whichever account ran the call,
      including personal consumer accounts — never grant a path holding
      credentials/.env content.

Args:
    role: One of adversarial_review, review_diff, plan, diagnose,
        implement. Sets the system prompt and the effort default; no
        role is structurally barred from confirmed=True.
    brief: The task text, delivered to the subprocess on stdin (never
        argv). Refused outright on secret-pattern hits. Its prose is cleaned
        before it is sent (clean_brief, below).
    material: Local paths to grant read access to (directory-grant roots; a
        file grants its parent directory). Validated per pitfall 10.
    confirmed: False = unarmed read-only; True = armed writes (see WRITE
        GUARD).
    session_id: Resume a prior Fable-minted session (pitfalls 4/5/7).
        Unknown ids are refused fail-closed. Omit it to mint a FRESH
        session — the server now assigns and records that id BEFORE
        spawning, so it comes back in the result even on a timeout or
        any other failure (see Returns), not only on success.
    model: One of the configured model ids (the default model when
        omitted); anything else is rejected before launch.
    effort: low/medium/high/xhigh/max; default per role — raising it
        costs real time, lowering it risks an unflagged shallower
        answer (pitfall 11).
    scope: plan role only — granularity of the plan (free text, e.g.
        "phases" or "per-file edits"); default "standard".
    target_repo: diagnose/implement — the repository path to grant.
    git_write_override: Drops the git-write deny for this one call.
        Operator-authorized use only (see WRITE GUARD).
    alias_internal_names: When True, applies simple hostname/IP aliasing
        to the brief before sending. Default False.
    dry_run: True gives back role_text, brief_sent and brief_notes and stops
        there: no launch, no account read, no spend. Default False.
    clean_brief: Default True. Two edits, made once before the first launch
        and never after a stop: a house word from jargon_map becomes its
        plain replacement, and a request to print the model's own thinking
        becomes one for the conclusion and its evidence. Code, quotes, log
        lines, links, paths and names are left as they are. Security work
        is sent as written, with a note. False sends the brief untouched.

Returns:
    JSON. On success: {status:"ok", role, model_used, session_id,
    cost_usd, duration_ms, num_turns, effort, account, result,
    fallback_disclosure, permission_denials, brief_changes,
    brief_notes} — fallback_disclosure is
    null for the primary tier and a loud banner (also prepended to
    result) when a fallback tier answered. On failure: {status:"error",
    failure_class | error_class, session_id, message, ...} per pitfall
    9 — session_id is populated even on a timeout, since it is minted
    and call-state-recorded before the subprocess spawns rather than
    read back from the command's own (possibly never-printed) JSON.

    A timed-out session_id IS now a genuine resume candidate (corrected
    2026-09-10 -- an earlier version of this note claimed the opposite,
    wrongly). The command persists a conversation incrementally regardless
    of whether its final JSON blob ever printed; what
    broke resume before was that every call launched from a brand-new
    random scratch cwd, so a resume's lookup hashed to a directory the
    original attempt never wrote to. The scratch cwd is now keyed by
    session_id instead (node_fable.runner._scratch_dir_for), so a resume of
    a timed-out id launches from the SAME cwd the timed-out attempt
    used. Unverified against a real live timeout as of this commit --
    confirming costs real account spend -- so treat a resume of a
    timed-out session as likely-to-work, not proven, until reported
    back from an actual paid call.
```

## Project structure

```
node-fable-mcp/
├── README.md
├── LICENSE
├── evals/                       # question set + verifier for the published surface
├── services/
│   ├── node-fable-mcp.py        # FastMCP stdio entry — the three tools
│   ├── node-fable-census.py     # CLI that measures the per-server tool census
│   ├── fable_sdk.py             # the names that differ between mcp 1.x and 2.x
│   ├── skills/                  # the skill the server serves on mcp 2.4+
│   └── node_fable/
│       ├── __init__.py
│       ├── settings.py          # environment, config file, neutral default (leaf module)
│       ├── config.py            # typed settings, state paths (fail closed)
│       ├── account_snapshot.py  # the accounts snapshot, read from a configured command
│       ├── accounts.py          # allowlist ∩ live, exclusions, headroom rank
│       ├── call_state.py        # shared fcntl-locked store: sessions, cooldowns
│       ├── census.py            # measures the read-only tool census
│       ├── source_files.py      # a server's source files and their digest
│       ├── mcp_grant.py         # builds the per-launch read-only MCP grant
│       ├── errors.py            # FableError structured errors
│       ├── brief_frame.py       # what a brief lacks, from checkable facts
│       ├── short_order.py       # who, what and which work, from a few words
│       ├── brief_prepare.py     # an order and its paths become a full brief
│       ├── brief_cleaner.py     # plain words in the brief, each edit listed
│       ├── answer_size.py       # cuts an answer too large to send, and says what was cut
│       ├── logs.py              # the one logging setup
│       ├── log_switch.py        # the level switch a running server re-reads
│       ├── secret_patterns.py   # built-in secret patterns (replaceable by setting)
│       ├── prompts.py           # role system-prompt builder
│       ├── prompts/*.md         # the five role templates
│       ├── runner.py            # argv, spawn, process-group kill, classify
│       └── scrub.py             # secret refusal chokepoint + jargon map
└── tests/                       # conftest.py clears every setting and the config file per test
```

## Registration

Add to the client's MCP registry. A Fable consult at
`effort=high` measured ~108s and `xhigh` can run 240s+ — long enough that
what happens to a slow tool call depends entirely on the CALLING CLIENT,
not on this server:

```json
{
  "mcpServers": {
    "node-fable-mcp": {
      "type": "stdio",
      "command": "/path/to/your/python3",
      "args": ["/path/to/node-fable-mcp/services/node-fable-mcp.py"],
      "env": {
        "NODE_FABLE_CONFIG": "/path/to/your/node-fable-config.json"
      }
    }
  }
}
```

Put the settings in that config file (or in the `env` block); nothing in the
repository supplies them.

Some MCP clients move a tool call that is still running after about two minutes
to a background task and deliver the result later. Keep the session alive until
the result lands: ending it stops the consultation.

Other MCP clients may instead time the call out, which cancels it. For those,
raise the client's own tool timeout (set in the CLIENT's launch environment or
configuration, NOT in the server env block above, where it does nothing) above
`timeout_s`.

A consultation never outlives its server or its call. Its whole process group is
killed when `timeout_s` (default 3600s) expires, when the client cancels the call,
when the server's stdin closes, and when the server gets `SIGINT`, `SIGTERM` or
`SIGHUP`. So a client that gives up and cancels, or that ends the session, stops
the billing and loses the result. The session id survives in the call state, so
the consultation can be resumed. `SIGKILL` of the server is the one case nothing
in it can catch.

While a consultation runs, the server sends a progress notice every 60 seconds to a
client that asked for progress, so an idle limit on the call does not end it.

On `mcp` 2.x two `fable_headroom` calls in one session can run the accounts
command at once. The server takes no lock for that. Each session runs its own
server, so a lock in one process would not keep the command from running twice,
and the server's own shared file, the call state, is locked for each write.

Use any Python 3.12+ interpreter with `mcp` 1.26 or a 2.x installed as the command.

## Tests

```bash
cd node-fable-mcp
python3 -m pytest tests/ -q
```

The suite needs `pytest-xdist` and `pytest-timeout`. `pytest.ini` runs it on all
cores and fails any test after 120 seconds; `-n 0` runs one process. Live tests
spend real money, so run them with `-n 0` to keep the calls one at a time.

All unit tests fake the command and the switcher — the suite never launches a real
consultation and spends nothing. `tests/conftest.py` clears every `NODE_FABLE_*`
variable and points the config file at a nonexistent path for each test, so the
machine's real configuration is never read; the `fake_cli` fixture supplies neutral
fake settings. `tests/test_settings.py` pins the setting lookup order,
`tests/test_not_configured.py` pins that an unconfigured node refuses and spends
nothing, and `tests/test_standalone.py` pins that no tracked file names another
program or host, that every import resolves to the standard library, a declared
package or this repository, and that no code loads another program's module by path. `tests/test_stdio_smoke.py` spawns the real
server over stdio (raw JSON-RPC) and asserts the published tool surface;
listing tools invokes nothing.

`tests/test_mcp_conformity.py` is the conformity test for the mcp-builder skill's
section 3.3, items 1 to 8, run on the live `list_tools()` and `mcp.instructions`:
tool count (2), title and `readOnlyHint` present, annotations unchanged from the
pin `c29d5719d839` (one named correction: `fable_headroom` `openWorldHint`),
guarded tools declare a write, descriptions and instructions at most 2,048
characters, every parameter described, property names valid. Each rule has planted
faults that must turn exactly that rule red.

## Contributing

Run the suite before sending a change: `python3 -m pytest tests/ -q`. Live
tests that spend real money are gated behind `NODE_FABLE_LIVE=1` plus
`NODE_FABLE_LIVE_CONFIG=<config file>` (the config those calls run under) and are
skipped by default. Keep deployment-specific values out of the code and configurable
through the settings above.

## License

MIT. See `LICENSE`.
