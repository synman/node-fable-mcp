---
name: fable-consultations
description: Use before calling fable_consult, or when a consultation was refused, failed, ran long or needs resuming. What to check first, what each result class means and what to do next.
---

# Fable consultations

`fable_consult` runs one headless turn and spends real money on every launched
call. `fable_headroom` starts nothing and spends nothing.

## Before you call

1. When unsure of capacity, call `fable_headroom`. It also lists `models`, and under
   `pinned_models` each model that always runs on one account. A null `selector_would_pick`
   means no pool account is eligible for a default-model call.
2. Leave `confirmed` false to read only. `confirmed=True` lets the consultation
   edit the granted directories at once: set it only on operator approval you can cite.
3. `material` is a list of local paths. A file grants its whole folder. All that
   is read stays in a plaintext transcript, so never grant credentials.
4. Put the task in `brief`. A secret in it refuses the call.

## While it runs

- A client may move a slow call to a background task. Keep the session: ending it
  or cancelling the call kills the consultation.
- A progress notice goes out every 60 seconds to a client that asked for one.
  A caller that sent no progress token sees nothing until the reply, and its own
  limit on a silent call applies.
- The `timeout_s` setting ends a consultation that runs too long.

## Nothing launched: `error_class`

| Class | What to do |
|---|---|
| `secret_refused` | Take the secret out of the brief. It is never redacted and sent |
| `forbidden_path` | Grant a narrower path, away from the forbidden roots |
| `invalid_brief`, `invalid_role`, `invalid_model`, `invalid_effort`, `invalid_material` | Fix that argument |
| `self_review` | Start fresh, with no `session_id` |
| `unknown_session` | Start fresh: this server has no record of that id |
| `refused_session` | Rework the brief and start fresh |
| `account_mismatch` | The active login changed. Start fresh, or ask the operator to switch back |
| `no_active_account` | The fallback model needs a logged-in account |
| `pinned_account_unavailable` | The model's own account is not in the switcher. Nothing ran. Tell the operator |
| `account_busy` | Other consultations held the account for a whole call's time. Nothing ran. Try later |
| `no_headroom` | No eligible account. Read `accounts` in the reply, then wait or ask the operator |
| `not_configured`, `missing_env`, `invalid_setting` | A setting is wrong. The message names it; the operator sets it |
| `missing_dependency` | A file or command the server needs is unusable. The message says which |
| `state_corrupt` | The call-state file is damaged. Do not delete it: tell the operator |
| `internal_error` | A fault in the server. Report the message |

## Launched and failed: `failure_class`

| Class | What to do |
|---|---|
| `rate_limited` | That account is now in cooldown. An unarmed default call has already tried the others. Retry later |
| `refused` | Do not resume. A fresh unarmed call has already tried every later model, listed in `fallback_chain`, where `model_unavailable` marks a model the account cannot use: rework the brief. The walk spends again on each model; that never stops you from calling. An armed call or a resume tried none |
| `timeout` | The reply holds `session_id`. A resume is likely to work but is not proven |
| `subprocess_error`, `malformed_output` | Read `message` before another paid call |

A reply with `armed_stop` true was armed and may have changed files. It is never
retried. Read `git status` and `git diff` in the target before any new call.

## Resuming with `session_id`

- `review_diff` never resumes.
- `adversarial_review` resumes only its own earlier `adversarial_review` session,
  and only when the material changed and the old context helps.
- A session stays with the account that made it.
- Handing an unarmed `implement` session back with `confirmed=True` arms it.

The full list of pitfalls is in the server's README, "fable_consult reference".
