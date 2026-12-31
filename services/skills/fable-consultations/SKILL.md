---
name: fable-consultations
description: Use before calling fable_consult, when choosing between Fable and Mythos, when writing the brief, or when a consultation was refused, failed, ran long or needs resuming. What to check first, which model to name, what each result class means and what to do next.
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

## Choosing a model

| The work | `model` |
|---|---|
| Anything, and the operator named a model, as in "your mythos advisor" | The newest id of that name |
| A review, plan, diagnosis or build on ordinary code or text | Omit it. The default is the newest Fable |
| Defensive security on systems you may test: finding, reproducing or fixing flaws, hardening, auth review, detection rules | The newest Mythos id in `pinned_models` |
| Life-sciences research that the account's organization is verified for | The newest Mythos id in `pinned_models` |
| A second opinion from a cheaper tier | A later id in `models` |

- **What Mythos is.** The same underlying model as the Fable of the same version, at the
  same price. Fable's safeguards block most security and research biology work. Mythos runs
  without some of them. It is not a stronger model for ordinary work.
- **Why it can feel stronger.** On a flagged topic a Fable request can end up answered by a
  weaker model. Mythos is stopped less often there, so its own answer comes back. Read
  `model_used`, `fallback_chain` and `fallback_disclosure` before you compare the two.
- **Who may use it.** Only organizations that Anthropic verified. Stay inside what the
  account was verified for. If you do not know that scope, ask the operator.
- **Never a way round a decline.** When Fable declines, do not send the same brief to Mythos
  unless the work is in that scope. The server never climbs to Mythos by itself.
- **It still declines.** Work on breaking widely used cryptography stays blocked, and so does
  a request to print its reasoning word for word.
- **One account.** A Mythos call runs only on its pinned account, even when another login is
  active or the switcher holds that account as disabled. It has no second account to try, so
  read that account's own row in `fable_headroom`. `selector_would_pick` does not speak for it.
- **If Mythos declines**, a fresh unarmed call walks on to older Mythos versions, then Fable,
  then the rest of `models`. A security answer from a later model is weaker: say which one wrote it.

## Writing the brief

The consultation has the brief, the granted paths and the role text, and nothing else. It cannot
see your conversation and cannot ask. Copy this template and fill every line. Write "none" where
there is nothing, so a gap is a choice and not a slip.

```
THE ORDER, in the words of the person who gave it:
"<copied, not retold, spelling and all>"
THE ANSWER must hold:
A. <a verdict or summary, with its length>
B. <each further part, and the fields of each item: evidence with file and line, the exact
   change, a check that fails today, what it needs, what it depends on>
C. What was not opened or could not be judged.
JUDGED BY: <the file or quotes that hold the requirements. Newest wins. Which ones do not bind>
WHAT IT IS: <two to four sentences: what the work does, for whom, what it must stay apart from>
READ, in this order:
1. <path>: <what it is>
Too large to read whole: <paths, and what to search for>
Not here: <what a reader will miss, such as the live machine or a script that made a number>
BOUNDS from the person who gave the order: <quoted>
BOUNDS from me: <what is closed, must not change, or needs a separate yes, and the cost limit>
BEFORE YOU ANSWER: check your list against itself. No item needs a later one. Each check fails
today and only the change can make it pass.
```

1. **Copy the order.** Your retelling is where a request bends. If the order has several parts,
   check that THE ANSWER has a place for each.
2. **Keep the giver's rules apart from yours.** A reader treats every line as the order. Your own
   reading of a rule, such as "this counts as unmet", goes under BOUNDS from me.
3. **Keep your suspicions out.** Do not list weak points, and do not ask about them: "is any typed
   number unchecked?" is a hint. A file marked "read last" is found early too, and a granted folder
   shows all it holds, so do not grant the folder that keeps your list. Compare your own
   list with the answer after it comes back. What it missed is then a real finding.
4. **Ask for all of it, or say how much.** "All required changes" and "the three worst" give
   different answers. Say which.
5. **For security work**, state the true facts: whose system it is, who approved the test, and the
   defensive goal. Never invent an approval.
6. **Ask for evidence, never for its thinking** word for word, nor for a `reasoning` field or a
   `<thinking>` section. That request is a safeguard stop of its own.
7. **Leave out what the task does not need**: pasted logs, transcripts, rules text. All of it is judged.
8. Leave `effort` at the role's default. Use `xhigh` for the hardest work only. A `low` answer
   looks the same and is shallower.

Then call once with `dry_run=True`. It is free. Read `role_text`: it sits above your brief, so change
the role if the two pull apart. Read `brief_notes` and fix what they name. Then send the same call
without `dry_run`.

When the answer is back, open a sample of its cited lines yourself, check that each part you asked for
is there, and check the order of its items before anyone builds from it.

The server then cleans the brief once. House words become plain ones, and a plain request for the
model's thinking becomes one for its conclusion and evidence. Code, quotes, paths and names stay
as they are. Read `brief_changes` for each edit and `brief_notes` for what it left for you to fix.
Security work is sent as written: the cleaner never softens it, and neither should you. Pass
`clean_brief=False` when the exact words matter, such as a review of the wording itself.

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
| `refused` | Do not resume. A fresh unarmed call has already tried every later model, listed in `fallback_chain`, where `model_unavailable` marks a model the account cannot use: rework the brief. `safeguard_category` names the policy area when the service gave one. For `reasoning_extraction` change the wording, not the model. The walk spends again on each model; that never stops you from calling. An armed call or a resume tried none |
| `timeout` | The reply holds `session_id`. A resume is likely to work but is not proven |
| `subprocess_error`, `malformed_output` | Read `message` before another paid call |

A reply with `armed_stop` true was armed and may have changed files. It is never
retried. Read `git status` and `git diff` in the target before any new call.

## Resuming with `session_id`

- `review_diff` never resumes.
- `adversarial_review` resumes only its own earlier `adversarial_review` session,
  and only when the material changed and the old context helps.
- A session stays with the account that made it. A Mythos session resumes only on its pinned account.
- Handing an unarmed `implement` session back with `confirmed=True` arms it.

The full list of pitfalls is in the server's README, "fable_consult reference".
