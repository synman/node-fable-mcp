# Troubleshooting

One section per symptom. Terms are in the [glossary](glossary.md).

**Cost:** do not test a fix with `fable_consult`. It spends real money. Use `fable_headroom` or the [settings check](install-guide.md#check-the-settings-with-no-spend).

A failed reply has `"status":"error"` and one or both of these fields:

- `error_class`: the server refused the call (proof: `services/node_fable/errors.py` `FableError`).
- `failure_class`: a consultation ran, or no account could take it (proof: `services/node_fable/runner.py` `classify`). A launched consultation may have cost money.

## A setting is not set

You see:

```text
NODE_FABLE_MODELS (setting 'models') is not set — the list of model ids a consult may use. The call is refused before anything launches and spends nothing.
```

The class is `not_configured`. The name in the message differs by setting.

Cause: a required setting is missing (proof: `services/node_fable/config.py` `_not_configured`). The lists `forbidden_roots`, `git_write_deny_tools`, `excluded_servers` and `denied_tools` must be stated, and `[]` means none (same file, `_explicit_list`).

Fix: set it in the config file or as `NODE_FABLE_<KEY>`. Check that the server reads the file you edited (`NODE_FABLE_CONFIG`).

Check: the [settings check](install-guide.md#check-the-settings-with-no-spend) prints `settings complete`.

## No accounts are listed

You see:

```text
NODE_FABLE_ACCOUNTS is unset or empty — set it to a comma-separated list of account emails eligible for Fable consultations (deployment registration supplies these; the code ships none).
```

The class is `missing_env`. The same class reports a bad number, such as `NODE_FABLE_TIMEOUT_S='abc' is not a number` or `... must be > 0` (proof: `services/node_fable/config.py` `accounts_allowlist`, `_positive_number`).

Fix: set `accounts`, or correct the number.

Check: `fable_headroom` returns `"status":"ok"`.

## A setting or the config file is unreadable

You see one of these, with class `invalid_setting`:

```text
config file <path> is not valid JSON
config file <path> must be one flat object of string values
setting 'command_args' is not valid JSON
setting 'command_args' must be a JSON list of strings
setting 'command_args' uses the token {name}, which this launch does not supply.
setting 'mcp_config_template' must contain the string "{servers}" where the generated value goes.
```

Cause: the file or a value has the wrong shape (proof: `services/node_fable/settings.py` `_file_values`, `get_json_list`; `services/node_fable/runner.py` `render_template`; `services/node_fable/mcp_grant.py` `_payload`).

Fix: write every value as a string, with lists as JSON inside it. See the [example config](install-guide.md#write-the-config-file) and the [token rules](../README.md#settings).

Check: the settings check prints `settings complete`.

## The accounts command fails

You see one of these, with class `missing_dependency`:

```text
the accounts command exited 1
the accounts command timed out
the accounts command could not start: FileNotFoundError
the accounts command output is unusable: stdout is not JSON
```

Cause: `accounts_command` failed, ran past `accounts_timeout_s` (default 60 seconds) or printed something else (proof: `services/node_fable/account_snapshot.py` `accounts_snapshot`, `parse_snapshot`; `services/node_fable/config.py` `DEFAULT_ACCOUNTS_TIMEOUT_S`).

Fix: run that command yourself and compare its output with the [accounts snapshot](../README.md#accounts-snapshot).

Check: `fable_headroom` returns `"status":"ok"`.

## The secret-pattern source fails

Messages start with `secret-pattern file not found at`, `failed to read the secret-pattern file`, `failed to load the secret-pattern source` or `the secret-pattern list is empty`. The class is `missing_dependency` (proof: `services/node_fable/scrub.py` `_load_patterns`).

Fix: correct the file that `secret_patterns_path` names, or unset the setting to use the built-in list. Then restart the server.

Check: the message is gone on the next call.

## No account is eligible

You see:

```text
no eligible account: after allowlist ∩ live accounts, excluding accounts in rate-limit cooldown, accounts the snapshot marks disabled, and accounts failing the 5h/7d availability gate, zero candidates remain.
```

Or `fable_headroom` shows `"selector_would_pick": null`.

Cause: each listed account is ruled out (proof: `services/node_fable/accounts.py` `select`). Read each row:

| In the row | Meaning |
|---|---|
| `"not_in_cswap": true` | The accounts command did not list this address |
| `"disabled": true` | The accounts command marks it disabled |
| `"in_cooldown": true` | It was rate limited. Wait until `cooldown_until` (seconds since 1970) |
| `"gate_ok": false` | The 7d window is missing or used up, or the 5h window is used up |

Fix: correct the address in `accounts`, or wait for the window to reset. Do not delete the call-state file to clear a cooldown.

Check: `fable_headroom` names an account.

## The account is rate limited

You see `failure_class` `rate_limited` with one of these:

```text
consultation hit a rate limit on this account
all 2 candidate account(s) rate-limited; each is now in cooldown — retry later or check fable_headroom.
```

Cause: the consultation command reported a rate limit (proof: `services/node_fable/runner.py` `classify`). Detection partly reads the error text, so it can be wrong. The account then cools down (same file, `consult`).

Fix: wait. An unarmed default-model call has already tried the other accounts.

Check: `fable_headroom` shows `"in_cooldown": false`.

## The consultation timed out

You see `failure_class` `timeout`:

```text
timeout after 3600.0s
```

Cause: it ran past `timeout_s` and was killed (proof: `services/node_fable/runner.py` `_spawn`). The work may have been billed.

Fix: ask a narrower question, or raise `timeout_s`. The reply holds `session_id`. A resume is likely to work but has not been proven (proof: `services/node_fable/runner.py` `_attempt`).

Check: the log's `consultation end` line shows `status=ok`.

## The client gave up before the reply

The call ends at the client and the log has no `status=ok`.

Cause: the client's tool timeout is shorter than the consultation. A cancel kills it (proof: `services/node-fable-mcp.py` `fable_consult`).

Fix: raise the tool timeout in the client's own settings, above `timeout_s`. See [Registration](../README.md#registration).

Check: a long call returns a reply.

## The consultation command does not launch

You see `failure_class` `subprocess_error` with `returncode` 127:

```text
failed to launch the consultation command: ...
```

Cause: the first element of `command` or `switcher_command` cannot run (proof: `services/node_fable/runner.py` `_spawn`). The command gets only the environment you name, so a bare name needs `PATH` in `child_env_passthrough`.

Fix: use a full path, or pass `PATH`.

Check: the settings check does not run the command. Run the path yourself with its help flag.

## The command says you are not logged in

You see `subprocess_error` with your command's own sign-in message, often with no cost.

Cause: the command lacks an environment variable that it needs to find its stored sign-in (proof: `services/node_fable/runner.py` `_minimal_env`).

Fix: add the variable to `child_env_passthrough`, or name the user-name variable in `child_env_user_var`.

Check: the next consultation you need anyway returns `status=ok`.

## The command's output cannot be read

You see `failure_class` `malformed_output`:

```text
stdout is not a JSON object
```

Cause: the command exited 0 but did not print one JSON object (proof: `services/node_fable/runner.py` `classify`). `stdout_prefix` shows the start of what it printed.

Fix: add your command's JSON output flag to `command_args`.

Check: read `stdout_prefix` against your command's documentation before you spend again.

## An armed call failed

The reply has `"armed_stop": true` and this text:

```text
ARMED Stop — not retried anywhere: the target tree may carry a partial mutation. Inspect it (git status / git diff) before any further implement attempt, armed or unarmed.
```

Cause: a `confirmed` call ended `rate_limited`, `timeout` or `subprocess_error` (proof: `services/node_fable/runner.py` `_apply_armed_stop`).

Fix: run `git status` and `git diff` in the target. Do the same after an armed `malformed_output`, which does not carry this flag (same proof).

Check: the tree holds only changes you accept.

## The brief is refused for a secret

You see class `secret_refused`:

```text
assembled prompt matches secret pattern class '<class>' — the call is refused outright ...
MCP server '<name>' registration matches secret pattern class '<class>' — ...
```

Cause: the prompt, or a granted server's registration, matches a secret pattern (proof: `services/node_fable/scrub.py` `scan_or_refuse`, `scan_mcp_servers_or_refuse`). Nothing was sent.

Fix: take the secret out of the brief, or write `***` in its place. For a registration, remove the literal credential from it.

Check: the same call no longer returns `secret_refused`.

## A path is refused

You see one of these:

```text
material path does not exist: <path>
material path is not readable: <path>
material path <path> resolves to <path>, which is, falls under, or CONTAINS a forbidden root (<root>) ...
```

The classes are `invalid_material` and `forbidden_path` (proof: `services/node_fable/runner.py` `validate_grant_path`, `_assert_not_forbidden`). A file grants its parent folder, so a file directly in your home folder grants the whole home folder (same file, `add_dir_roots`).

Fix: grant a narrower folder away from the forbidden roots.

Check: the call passes this step.

## A resume is refused

| Message starts | Class | Fix |
|---|---|---|
| `role 'review_diff' may not resume` | `self_review` | Start fresh |
| `role 'adversarial_review' may not resume session` | `self_review` | Start fresh |
| `session_id '...' is not in the call-state store` | `unknown_session` | Start fresh, or check `state_dir` |
| `session '...' ended in a refusal` | `refused_session` | Rewrite the brief and start fresh |
| `session '...' is pinned to account` | `account_mismatch` | Switch the active login back, or start fresh |
| `session '...' ran on another account than the one model` | `account_mismatch` | Resume with the model the session ran on, or start fresh |
| `another consultation held this account` | `account_busy` | Nothing was launched. Try again later, or pick another account with `fable_headroom` |

A `self_review` reply also carries `failure_class` `refused`, although nothing launched (proof: `services/node_fable/call_state.py` `validate_resume`).

Check: the next call returns no resume error.

## A pinned model's account is missing

You see class `pinned_account_unavailable`:

```text
model '...' is pinned to an account the accounts snapshot does not hold.
```

Cause: the `pinned_accounts` setting names an account the accounts command does not report (proof: `services/node_fable/runner.py` `_pinned_launch`). Nothing was launched.

Fix: add the account to your switcher, or correct the address in `pinned_accounts`.

Check: `fable_headroom` shows the model under `pinned_models`, and a consultation on it launches.

## No account is active

You see class `no_active_account`:

```text
the accounts snapshot reports no account as the active default login — the direct-invoke path has no account to run the consultation against.
```

Cause: a fallback model, or a resume, needs to know the active login, and no account has `is_active` true (proof: `services/node_fable/runner.py` `_active_account_email`, `consult`).

Fix: sign in with your consultation command, or check what the accounts command reports.

Check: a `fable_headroom` row shows `"is_active": true`. Rows cover only the addresses in `accounts`.

## The model declined

You see `failure_class` `refused`:

```text
the <model> tier declined the request (heuristic classification — see pitfall 9). ...
```

Cause: a short reply opened like a refusal (proof: `services/node_fable/runner.py` `_looks_refused`). This is a guess from the text. Read `result`.

Fix: do not resume. Rewrite the brief and follow the [skill](../services/skills/fable-consultations/SKILL.md).

## An argument is rejected

Messages: `unknown role '...'`, `brief must be a non-empty string`, `model '...' is not a valid Fable-consult model`, `effort '...' invalid`. Classes: `invalid_role`, `invalid_brief`, `invalid_model`, `invalid_effort` (proof: `services/node_fable/runner.py` `consult`, `validate_model`, `validate_effort`). Each message lists the accepted values where there is a list. Correct the argument and call again.

## The call-state file is damaged

You see class `state_corrupt`:

```text
call-state file <path> holds invalid JSON (...) — refusing to guess; repair or move the file aside.
```

Cause: the file is not valid and neither is its backup, `call-state.json.bak` (proof: `services/node_fable/call_state.py` `_read_locked`). A write that was cut off does not cause this by itself: the server then reads the backup, which holds the state before that write, and the log says `last good copy used`.

Fix: stop consultations, copy both files, then repair `call-state.json`. If you move it aside, you lose all resumable sessions and cooldowns: a file that is not there starts empty and the backup is not read.

Check: `fable_headroom` returns `"status":"ok"`.

## A consultation has no external tools

Cause: the tool census does not grant the server (proof: `services/node_fable/mcp_grant.py` `generate_grant`). Nothing in the reply says so.

Fix: run the [census and the disclosure command](operators-guide.md#give-consultations-read-only-tools). Read the lists:

| List | Meaning |
|---|---|
| `census_present: false` | Run the census |
| `servers_failed` | The census could not read it. See `failure_reasons` in the receipt |
| `servers_missing_config` | No registration in `mcp_registry_paths` |
| `servers_source_changed` | Its code changed, and it is not started from a local file or the new code cannot be read. For a remote server or a package runner, run the census once the new build is live. For a local one, the census names the file and line |
| `servers_scan_unverified`, `servers_tools_total_unavailable`, `servers_incomplete_classification` | Run the census again |
| `servers_excluded_by_spec` | You excluded it |

Check: the server appears in `servers_included`.

## The skill is not served

The log shows:

```text
skills not served (ModuleNotFoundError: No module named 'mcp.extensions')
```

Cause: your `mcp` package cannot serve skills. Both tools still work (proof: `services/fable_sdk.py` `skills_extension`).

Fix: install `mcp[skills]` 2.4 or later, or read the [skill file](../services/skills/fable-consultations/SKILL.md) directly.

Check: the warning is gone at the next start.

## An internal error

You see class `internal_error`, with the exception type and text. The log line reads:

```text
tool fable_consult internal error type=<type> at=<file>:<line>
```

Cause: a fault in the server, or a file problem it did not expect (proof: `services/node-fable-mcp.py` `fable_consult`). Read the file and line. Report it. Check `consultation start` in the log before you call again, since a launch may already have been billed.

## Keeping this current

Stale after a change to any message in `services/node_fable/` or `services/node-fable-mcp.py`. Check with:

```bash
python3 -m pytest tests/test_not_configured.py -q -n 0
grep -rn "FableError(" services/node_fable
```

Compare the second command's messages with the text above.
