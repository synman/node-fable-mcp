# Operator's guide

How to run node-fable-mcp day to day. To set it up, see the [install guide](install-guide.md). For an error, see [troubleshooting](troubleshooting.md). Terms are in the [glossary](glossary.md).

## Cost comes first

- Each launched `fable_consult` spends real money (proof: `services/node-fable-mcp.py` `fable_consult`).
- Call `fable_headroom` first. It starts no consultation and spends no model money (proof: `services/node-fable-mcp.py` `fable_headroom`). It does run your accounts command, which may refresh usage and sign-in tokens (same proof).
- The spend cap is per launch, so a declined call that moves down the model list can spend it once per model. That is a fact for the operator, never a reason for an agent to hold a call back, ask first or stop work (operator order 2026-12-31). It defaults to 50.00 US dollars (proof: `services/node_fable/config.py` `DEFAULT_MAX_BUDGET_USD`).
- **The cap works only if your `command_args` setting contains `{budget_usd}`.** A template without that token gets no cap and no warning (proof: `services/node_fable/runner.py` `_command_argv`, `render_template`). Check this once after you write or change the setting.
- A call that names a fallback model runs on the active login and skips the account check. `fable_headroom` shows that login's row with `"is_active": true`, if its address is in `accounts`. The cap is passed in the same way (proof: `services/node_fable/runner.py` `build_direct_argv`).
- One call can launch more than once. An unarmed, fresh, default-model call that is rate limited tries the next eligible account (proof: `services/node_fable/runner.py` `consult`).

## Fable or Mythos

- Mythos is the same model as the Fable of its version, without some of Fable's cyber and biology safeguards. Anthropic gives it only to verified organizations.
- Pin each Mythos id to the verified account in `pinned_accounts` (proof: `services/node_fable/config.py` `pinned_accounts`). A pinned call runs there even when the switcher holds that account as disabled (proof: `services/node_fable/runner.py` `_pinned_launch`).
- When an agent should name it is in the [fable-consultations skill](../services/skills/fable-consultations/SKILL.md).

## The brief is cleaned before it is sent

- House words in `jargon_map` become plain ones, unless the quoted order or the name of a file in the brief has the word, and a request to print the model's thinking becomes one for its conclusion and evidence (proof: `services/node_fable/brief_cleaner.py` `clean`). The reply lists each edit in `brief_changes`.
- The second edit follows the model maker's own advice. No study shows that swapping single words lowers false stops, so the first is for clear reading. Put only house words in `jargon_map`. Never use it to disguise a request: that breaks the maker's usage policy.
- After a stop, nothing is reworded and sent again. Read `safeguard-stops.jsonl` in the state directory: each row has the category, the brief that was sent and its edits (proof: `services/node_fable/safeguard_log.py` `record`).
- A stop can also come from the files a consultation reads. The cleaner cannot see those.

## Before a consultation

1. Call `fable_prepare` with the order, such as `mythos refactor export-tool`, until it says `ready`. It launches nothing and reads no account (proof: `services/node_fable/brief_prepare.py` `prepare`). For a brief written by hand, call `fable_consult` once with `dry_run=True` (proof: `services/node_fable/runner.py` `_dry_run`).
2. Call `fable_headroom`. Read `selector_would_pick`. `null` means no account is eligible for a default-model call (proof: `services/node-fable-mcp.py` `fable_headroom`).
3. Leave `confirmed` false unless the person responsible has approved file changes. `true` lets the consultation change the granted directories at once (proof: `services/node_fable/runner.py` `allowed_tools`).
4. Grant no path that holds credentials. What the model reads stays in a plaintext transcript (proof: `services/node-fable-mcp.py` `fable_consult`).
5. Do not treat a directory grant as a sandbox. The model's read tool can reach files outside the grant (proof: `services/node_fable/runner.py`, the module docstring).

The call's arguments are in the [README reference](../README.md#fable_consult-reference). How to read the reply and how to resume are in the [fable-consultations skill](../services/skills/fable-consultations/SKILL.md).

## While a consultation runs

- The server sends a progress notice every 60 seconds to a client that asked for progress (proof: `services/node-fable-mcp.py` `PROGRESS_EVERY_S`, `_keep_reporting`).
- A consultation is killed after `timeout_s`, default 3600 seconds (proof: `services/node_fable/config.py` `DEFAULT_TIMEOUT_S`).
- It is also killed when the client cancels the call, closes the server's input, or sends `SIGINT`, `SIGTERM` or `SIGHUP` (proof: `services/node-fable-mcp.py` `_serve`, `main`). The result is lost.

## Change configuration

The [README settings table](../README.md#settings) lists each setting and its default.

| You change | When it applies |
|---|---|
| A value in the config file | The next call (proof: `services/node_fable/config.py`, the module docstring) |
| An environment variable in the client registration | After you restart the server |
| `log_level`, or the path in `log_switch` | After a restart (proof: `services/node_fable/logs.py` `start`). What you write into the switch file applies at once: see [Logs](#logs) |
| The contents of your secret-pattern file | After a restart, once it has been loaded (proof: `services/node_fable/scrub.py` `_load_patterns`) |

## Give consultations read-only tools

A consultation gets external MCP tools only from the tool census. Measure it after you add a server. A local server whose code changed is measured again by itself at the next launch. A remote server, or one a package runner starts, is not: run this again once the new build is live. Run this from the checkout:

```bash
python3 services/node-fable-census.py
```

It reads source files and starts no server (proof: `services/node_fable/census.py` `build_census`). It prints a JSON receipt. With no `mcp_registry_paths` set, the receipt shows:

```text
"servers_reached": 0,
"servers_registered_total": 0,
```

Read `failure_reasons` for each server it could not measure. To see what the next launch would grant and why a server is left out, run:

```bash
PYTHONPATH=services python3 -c 'import json; from node_fable import mcp_grant; print(json.dumps(mcp_grant.build_grant()["disclosure"], indent=2))'
```

This needs `excluded_servers` and `denied_tools` set (proof: `services/node_fable/mcp_grant.py` `generate_grant`). Set them in the config file, or put `NODE_FABLE_EXCLUDED_SERVERS='[]' NODE_FABLE_DENIED_TOOLS='[]'` before the command. If your config file is not at the default path, put `NODE_FABLE_CONFIG=/path/to/config.json` before both commands.

## Logs

The server and the census write to stderr and keep no log file (proof: `services/node_fable/logs.py`, the module docstring). Your client decides where stderr goes.

At start, expect a line that ends like this:

```text
started version=2.9.2 build=<commit id>
```

For each consultation, look for this pair (proof: `services/node_fable/runner.py` `_attempt`):

```text
consultation start role=... account=... session=... armed=...
consultation end ... rc=... status=... failure=... cost_usd=... ms=...
```

A start line with no end line means a consultation is still running, or the server died with it. `cost_usd=-` means the reply carried no cost. It does not prove that nothing was billed.

`account` is a tag, not the address: the first eight hex digits of the SHA-256 of the address (proof: `services/node_fable/logs.py` `account_tag`). To find the tag of an address:

```bash
python3 -c 'import hashlib;print(hashlib.sha256(b"alpha@example.com").hexdigest()[:8])'
```

It prints `e0905a26`.

To raise the level of a running server, write the switch file. The server reads it on a tool call (proof: `services/node-fable-mcp.py` `_logged`).

```bash
mkdir -p ~/.config/node-fable-mcp
echo DEBUG > ~/.config/node-fable-mcp/log-switch
rm ~/.config/node-fable-mcp/log-switch
```

The last line turns it off again. If you do not, `DEBUG` ends 60 minutes after the file was written (proof: `services/node_fable/log_switch.py` `Switch`, `default_minutes`). The path differs if you set `log_switch` or `XDG_CONFIG_HOME` (proof: `services/node_fable/logs.py` `default_switch_path`).

## State files

The state directory is `~/.node-fable-mcp` unless `state_dir` says otherwise (proof: `services/node_fable/config.py` `DEFAULT_STATE_DIR`).

| Path | Holds |
|---|---|
| `call-state.json` | Sessions, the account of each, and cooldowns. It contains account addresses. |
| `call-state.json.bak` | The state before the last write, used when a write was cut off. It contains account addresses too (proof: `services/node_fable/call_state.py` `_keep_backup`, `_read_locked`) |
| `safeguard-stops.jsonl` | One line for each prompt a model declined: time, role, model, the system prompt, the brief and the model's reply, kept 90 days for review and prompt tuning. It holds what callers sent (proof: `services/node_fable/safeguard_log.py`) |
| `runs.jsonl` | One line for each launched consultation: time, role, model, status, cost, turns, wait, sizes, how many lines the answer cites, and whether the brief went out as `fable_prepare` wrote it. Counts and codes only, kept 90 days (proof: `services/node_fable/run_log.py`) |
| `locks/` | One lock file per account, so two consultations do not run on one account at once (proof: `services/node_fable/runner.py` `_attempt`) |
| `scratch/` | The empty working folder of a running consultation, removed afterwards (same proof) |

Do not delete `call-state.json`. Without a session's row you cannot resume it (proof: `services/node_fable/call_state.py` `validate_resume`), and cooldowns are lost. A session row untouched for 90 days is dropped (proof: `services/node_fable/call_state.py` `SESSION_KEEP_DAYS`). A rate-limited account is held out for 3600 seconds by default (proof: `services/node_fable/config.py` `DEFAULT_COOLDOWN_S`).

## Restart

The client starts the server, so restart it through your client: reconnect the server or start a new client session. A restart kills any running consultation, so first check the log for a start line with no end line.

Each reply of either tool carries `server_build`, the commit the running process loaded (proof: `services/node-fable-mcp.py` `_json`). Compare it with the checkout:

```bash
git rev-parse --short=12 HEAD
```

If they differ, the process is old: restart it. `server_build` is `null` when the server could not read the commit (proof: `services/node-fable-mcp.py` `_server_build_sha`).

## Roll back

1. Make sure no consultation is running.
2. Find the earlier commit with `git log --oneline -10`, and check it out: `git checkout <commit>`. To go forward again later, run `git checkout main`.
3. Install its packages as in [Upgrade](install-guide.md#upgrade).
4. Run `python3 services/node-fable-census.py` again if you use the census.
5. Restart the server and compare `server_build`.

## Keeping this current

Stale after a change to `services/node-fable-mcp.py`, `services/node_fable/config.py`, `services/node_fable/runner.py`, `services/node_fable/call_state.py`, `services/node_fable/logs.py`, `services/node_fable/log_switch.py`, `services/node_fable/census.py` or `services/node_fable/mcp_grant.py`. Check with:

```bash
python3 -m pytest tests/test_consult_flow.py -q -n 0
```

Then rerun the census and disclosure commands above and compare their output.
