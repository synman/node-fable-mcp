# Install guide

Install node-fable-mcp, a stdio MCP server, and prove it runs. No step before "First paid consultation" spends model money. Terms are in the [glossary](glossary.md).

**Cost:** once it is configured, each `fable_consult` call spends real money (proof: `services/node-fable-mcp.py` `fable_consult`). Run `fable_headroom` before you consult.

## What you need

- Python 3.12 or later, as the [README prerequisites](../README.md#prerequisites) ask.
- The packages in `requirements.txt`: `mcp` 1.26 or a 2.x, `anyio` and `pydantic`.
- For the served skill only: `mcp[skills]` 2.4 or later (see [Dependencies](../README.md#dependencies)).
- A consultation command that reads the task on stdin and prints one JSON object (proof: `services/node_fable/runner.py` `_spawn`, `classify`).
- An accounts command that prints the [accounts snapshot](../README.md#accounts-snapshot).
- Optional: an account switcher command.
- For the tests only: `pytest`, `pytest-xdist`, `pytest-timeout` and `git`. They are not in `requirements.txt`, so install them yourself.

## Install

From the folder that holds your copy of the repository:

```bash
cd node-fable-mcp
python3 -m venv ~/.venvs/node-fable-mcp
~/.venvs/node-fable-mcp/bin/pip install -r requirements.txt
```

There is nothing to build. The entry point is `services/node-fable-mcp.py`.

## Check the code, with no settings and no spend

```bash
~/.venvs/node-fable-mcp/bin/python3 evals/verify_eval.py
```

It starts the real server, lists its tools and launches no consultation (proof: `evals/verify_eval.py`, the module docstring). The sign that it worked is the last line:

```text
10/10 verified
```

## Write the config file

The default path is `~/.config/node-fable-mcp/config.json` (proof: `services/node_fable/settings.py` `config_path`). It is one flat JSON object. Each value is a string, so a list or an object is written as JSON inside a string (same file, `_file_values`).

The command names and flags below are examples. Replace them with the ones your programs take.

```json
{
  "accounts": "alpha@example.com,beta@example.com",
  "accounts_command": "[\"accounts-json\"]",
  "models": "[\"model-primary\", \"model-fallback\"]",
  "command": "[\"consult-cli\"]",
  "switcher_command": "[\"account-switcher\", \"run\", \"{account}\", \"--\"]",
  "command_args": "[\"-p\", \"--model\", \"{model}\", \"--effort\", \"{effort}\", \"--mcp-config\", \"{mcp_config}\", \"--settings\", \"{settings}\", \"--max-budget-usd\", \"{budget_usd}\"]",
  "allowed_tools_args": "[\"--allowed-tools\", \"{tools}\"]",
  "builtin_tools_args": "[\"--tools\", \"{tools}\"]",
  "builtin_tools": "[\"Read\", \"Grep\", \"Glob\"]",
  "disallowed_tools_args": "[\"--disallowed-tools\", \"{tools}\"]",
  "add_dir_args": "[\"--add-dir\", \"{dir}\"]",
  "system_prompt_args": "[\"--system-prompt-file\", \"{file}\"]",
  "new_session_args": "[\"--session-id\", \"{session_id}\"]",
  "resume_args": "[\"--resume\", \"{session_id}\"]",
  "allowed_tools": "[\"Read\", \"Grep\", \"Glob\"]",
  "armed_tools": "[\"Edit\", \"Write\", \"Bash\"]",
  "git_write_deny_tools": "[\"Bash(git commit:*)\", \"Bash(git push:*)\", \"Bash(git * commit)\", \"Bash(git * commit *)\", \"Bash(git * push)\", \"Bash(git * push *)\", \"Bash(*sh -*c *git *commit*)\", \"Bash(*sh -*c *git *push*)\"]",
  "mcp_config_template": "{\"mcpServers\": \"{servers}\"}",
  "settings_template": "{\"switchModelsOnFlag\": false, \"permissions\": {\"deny\": \"{deny}\"}}",
  "excluded_servers": "[]",
  "denied_tools": "[]",
  "forbidden_roots": "[\"~/.ssh\", \"~/.config\"]",
  "child_env_passthrough": "[\"HOME\", \"PATH\"]"
}
```

Check these before you spend money:

- Keep `{budget_usd}` in `command_args`. Without it there is no spend cap (proof: `services/node_fable/runner.py` `_command_argv`).
- Keep `{settings}` and `{mcp_config}` in `command_args`. Without them the generated deny list and server grant never reach your command (same proof).
- Try each `git_write_deny_tools` pattern on your command. One that matches nothing fails in silence. On the command measured 2026-12-26, a pattern with a `*` in the middle and `:*` at the end stopped nothing, so an option before the verb, as in `git -C <dir> commit`, needs both `git * commit` and `git * commit *`. The same holds inside a shell call. On the command measured 2026-12-31, `sh -c *git commit*` did not stop `sh -c "git -C <dir> commit"`. `*sh -*c *git *commit*` did, and it also stopped `bash -c`, `bash -lc` and `zsh -c`. A read whose last word is the verb, as in `git log --grep commit`, is stopped too.
- Set `builtin_tools` and `builtin_tools_args`. `allowed_tools` only says what runs without asking. Without this pair an unarmed run is offered every tool of your command, and on the command measured 2026-12-31 it could make a worktree, schedule a prompt and message another session. File edits were refused (proof: `services/node_fable/runner.py` `builtin_tools`). Name the shell too if reads need it, and your command's tool finder if it has one.
- Make `settings_template` stop your command from changing models after a safeguard stop. Look for its switch in its own settings reference. Without it the `models` order is skipped (proof: `services/node_fable/runner.py` `_command_switched_models`).
- Make `settings_template` switch your command's hooks off, if it has them (proof: `services/node_fable/mcp_grant.py` `settings_json`).
- If your command loads the user's own rules, skills or settings by itself, put its option that turns those sources off in `command_args`. The direct launch path runs with the real home directory, so without that option every consultation carries them and pays for them, and the user's own allow rules join the grant. Pick an option that keeps the stored login working.
- A launched command gets only the environment variables you name (proof: `services/node_fable/config.py` `child_env`).

## Check the settings, with no spend

This builds the launch argument lists and starts nothing (proof: `services/node_fable/runner.py` `build_argv`, `build_direct_argv`). Run it from the checkout. If your config file is not at the default path, put `NODE_FABLE_CONFIG=/path/to/config.json` before the command.

```bash
PYTHONPATH=services ~/.venvs/node-fable-mcp/bin/python3 - <<'EOF'
from node_fable import config, runner
config.accounts_allowlist(); config.accounts_command(); config.forbidden_roots()
common = dict(model=config.default_model(), effort="low", budget_usd=config.max_budget_usd(),
              confirmed=True, add_dirs=["."], system_prompt_file="prompt.md")
runner.require_launch_configured(False)
runner.require_launch_configured(True)
runner.build_argv(account="alpha@example.com", mint_session_id="x", **common)
runner.build_direct_argv(session_id="x", **common)
print("settings complete")
EOF
```

The sign that it worked is `settings complete`. Otherwise the last line names the setting at fault. It does not run your commands, so it cannot prove that their flags are right.

## Register it with your client

Add the server as the [README registration section](../README.md#registration) shows. Use `~/.venvs/node-fable-mcp/bin/python3`, written as a full path, as `command`.

## First run

1. Restart your client session so that it starts the server.
2. Look for `started version=` in the server's log. The server writes it to stderr, so look where your client keeps the stderr of its MCP servers.
3. Call `fable_headroom`. It spends no model money.

The sign that it worked is `"status":"ok"` and a `selector_would_pick` that is not `null`. A `null` pick means no account is eligible: see [troubleshooting](troubleshooting.md#no-account-is-eligible).

## First paid consultation

This step spends money. Call `fable_headroom` first. Then send a short unarmed `plan` call, and lower `max_budget_usd` while you try your templates.

## Upgrade

```bash
git pull
~/.venvs/node-fable-mcp/bin/pip install -r requirements.txt
~/.venvs/node-fable-mcp/bin/python3 evals/verify_eval.py
python3 services/node-fable-census.py
```

Then restart the client session. A local server whose source changed since the last census is measured again at the next launch. A remote one, or one a package runner starts, is refused until you run the census again, after its new build is live (proof: `services/node_fable/mcp_grant.py` `_remeasure_changed`).

## Uninstall

1. Remove the `node-fable-mcp` entry from your client's MCP registry.
2. Delete the config folder, `~/.config/node-fable-mcp`.
3. Delete the state folder, `~/.node-fable-mcp`, or your `state_dir` (proof: `services/node_fable/config.py` `DEFAULT_STATE_DIR`).
4. Delete the virtualenv and the checkout.

Transcripts that your consultation command wrote are its own files. Remove them by its rules.

## Keeping this current

Stale after a change to `requirements.txt`, `services/node_fable/settings.py`, `services/node_fable/config.py`, `services/node_fable/runner.py` or `evals/`. Check with `python3 evals/verify_eval.py`, then run the settings check above against the example in [Write the config file](#write-the-config-file).
