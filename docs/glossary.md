# Glossary

Terms used in the [README](../README.md), the [operator's guide](operators-guide.md), the [install guide](install-guide.md) and [troubleshooting](troubleshooting.md).

| Term | Meaning |
|---|---|
| 5h, 7d | The five-hour and seven-day usage windows of an account. |
| account | A sign-in, named by its email address, that a consultation is billed to. |
| account tag | The short code that stands for an account in the log. |
| accounts command | Your program that prints the accounts snapshot. |
| accounts snapshot | JSON that lists accounts, their usage windows and which one is active. |
| active login | The account your consultation command is signed in to now. Also called the current default login. |
| `adversarial_review` | The role that looks for faults in a design or piece of work. |
| alias | A placeholder put in place of a host name or address in the brief, when `alias_internal_names` is true. |
| allowlist | The addresses in the `accounts` setting. Only these can be selected for the default model. |
| argv | The list of arguments a program is started with. |
| armed | A call with `confirmed=True`, which may change files. |
| `armed_stop` | A reply flag: an armed call failed and may have left changes. |
| brief | The task text you send. It reaches the command on stdin. |
| `brief_changes`, `brief_notes` | Reply fields: each edit made to the brief before it was sent, and advice about its wording. |
| canary | A small paid test call, used in the README to show a cost. |
| census | The file that records which tools of each MCP server only read. |
| child | The program the server launches for one consultation. |
| client | The program that starts this server and calls its tools. |
| consultation | One launch of your consultation command for one task. |
| consultation command | Your program that sends the task to a model and prints a JSON result. |
| cooldown, `cooldown_until` | The time a rate-limited account is not selected, and when it ends, in seconds since 1970. |
| default model | The model used when the caller names none. |
| `diagnose` | The role that looks for a root cause. |
| direct launch | Running the consultation command without the switcher, on the active login. |
| dry run | A call with `dry_run=True`: it shows what would be sent and what the brief lacks, and spends nothing. |
| effort | How hard the model works: `low`, `medium`, `high`, `xhigh` or `max`. |
| `error_class` | The field that names why the server refused a call. |
| Fable | The model this server is built to consult. Also the name of its per-model usage window. |
| `fable_consult` | The tool that runs a consultation. It spends money. |
| `fable_prepare` | The free tool that turns a short order into a full brief. |
| `fable_headroom` | The tool that reports which accounts are eligible. |
| `failure_class` | The field that names how a consultation failed. |
| fallback model | Any configured model other than the default. |
| FastMCP | The class of the MCP SDK that the server is built on. |
| forbidden root | A path that is never granted, nor any folder that contains it. |
| gate | The test an account must pass on its 5h and 7d windows. |
| git-write deny | Patterns that stop a consultation from running git commit or push. They match command text only. |
| grant | The folders and tools a consultation is allowed to use. |
| headroom | 100 minus the percent used. |
| hooks | Programs your consultation command runs around its tool calls, if it has that feature. |
| `implement` | The role for a scoped code change. |
| jargon map | The `jargon_map` setting: house words replaced by plain ones, in the server's own role prompt and in the prose of a brief. |
| ladder | The configured models in order. A fresh unarmed call moves down it by itself when a model declines. |
| Mythos | The same model as Fable without some of its cyber and biology safeguards. Only verified organizations may use it. |
| `not_in_cswap` | A `fable_headroom` flag: the accounts command did not list this address. |
| material | The paths you grant for reading. |
| MCP | Model Context Protocol, the way a client calls a server's tools. |
| MCP server | A program that offers tools over MCP. |
| mint | To create a new session id. |
| `plan` | The role that writes a plan. |
| process group | The launched command and its own child processes, killed together. |
| `readOnlyHint` | A tool's declaration that it changes nothing. |
| registration | The entry that tells a client, or the census, how to start a server. |
| resume | To continue an earlier session by its `session_id`. |
| `review_diff` | The role that reviews a set of changes. It never resumes. |
| role | The kind of task: `adversarial_review`, `review_diff`, `plan`, `diagnose` or `implement`. |
| `safeguard_category` | The policy area a safeguard stop named, such as `cyber`. |
| scope | For `plan` only: how detailed the plan should be. |
| scratch directory | The empty folder a consultation starts in. |
| secret-pattern list | The patterns that make the server refuse a brief that looks to hold a secret. |
| selector | The code that picks which account runs a consultation. |
| self-review | A model reviewing its own earlier output. The server refuses it. |
| `server_build` | The commit id of the code the running server loaded. |
| session, `session_id` | One conversation of the model, and its id. It stays with one account. |
| setting | A value from an environment variable, the config file or a default. |
| `SIGINT`, `SIGTERM`, `SIGHUP`, `SIGKILL` | Signals that stop a program. `SIGKILL` cannot be caught. |
| skill | A short guide the server can serve to a client. |
| state directory | The folder that holds sessions, cooldowns, locks and scratch directories. |
| stderr, stdin, stdout | A program's error, input and output streams. |
| stdio server | An MCP server that talks to its client over stdin and stdout. |
| switch file | A file that changes the log level of a running server. |
| switcher command | Your program that runs the consultation command under a chosen account. |
| tier | One step of the model ladder. |
| token | In a template, a `{name}` that the launch fills in. A sign-in token is a credential. |
| unarmed | A call with `confirmed` false, the default. It gets no write tools from this server. |
| utilization | The percent of a window already used. |
| virtualenv | A private folder of Python packages. |
| window | A usage limit over a period: 5h, 7d or Fable. |
| write guard | The rule that only `confirmed=True` adds the write tools. |

## Keeping this current

Stale when a role, class, setting or tool changes in `services/node-fable-mcp.py`, `services/node_fable/prompts.py`, `services/node_fable/errors.py` or `services/node_fable/accounts.py`. Check with `python3 evals/verify_eval.py`, then search this file for each new name.
