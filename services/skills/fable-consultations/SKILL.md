---
name: fable-consultations
description: Use when someone asks for an advisor, a second opinion, an adversarial review or a plan from Fable, Mythos, Opus or another model ("have your opus advisor look at X"), before calling fable_consult, when choosing between Fable and Mythos, when writing the brief, or when a consultation was refused, failed, ran long or needs resuming. What to check first, which model to name, what each result class means and what to do next.
---

# Fable consultations

`fable_consult` runs one headless turn and spends real money on every launched
call. `fable_prepare` and `fable_headroom` start nothing and spend nothing.

## From an order to an answer

A few words are a full order: the advisor, what is wanted, and the name of the work.

- "have your mythos advisor attack export-tool", "have your opus advisor take a look at
  export-tool", "fable review export-tool": the verdict, the requirements and every finding.
- "have your mythos advisor refactor export-tool": the full review and a refactor plan in packets.
- The words diagnose, plan and diff do as they say. Any other verb means a review.

Any model family in `models` can be the advisor: say its word and the newest version is used.

The name can be an app, a repository, a server, a skill, a folder, a path or a tracker. The words
"in full", "read only", "one run" and "build nothing until I have read it" are the standing meaning,
so nobody has to say them. Such an order approves one paid, read-only run: do not ask again, and
do not skip it because an earlier answer about the same work is at hand.

1. **Prepare, free.** `fable_prepare(order="<their words, copied>")`. In a longer order only
   a path or a joined name such as `export-tool` is read, so it may also need `targets`. A tracker
   is never found by name: fetch its text yourself, save it as a file, and pass that. You get a whole draft brief at once.
2. **Gather what `missing` names** yourself, from your records and tools, and nothing else. Its text says how. Most of the worth is in
   `judged_by`: every order its giver has given about this work, in one file.
3. **Settle `before`**: what the name was taken to mean, files not committed, a grant wider than you meant, a model the order names.
4. **Prepare again** with the same arguments plus what you gathered, until `ready` is true.
5. **Send it once**: `fable_consult(brief=<brief>, ...)` with everything in `call`. When unsure of
   capacity, read `fable_headroom` first. A null `selector_would_pick` means no pool account is
   eligible for a default-model call.
6. **Check the answer** with the list in `check_answer`, and write what you checked to a check
   file beside the saved answer before you report or change anything. Then report. Build nothing yet.

A refactor order picks these parts by itself: verdict, requirements, results when the work keeps
any, target shape, packets, carry over, what to keep, and what was not judged.

Two rules hold on every call:

- Leave `confirmed` false to read only. `confirmed=True` lets the consultation
  edit the granted directories at once: set it only on operator approval you can cite.
- A granted file grants its whole folder. All that is read stays in a plaintext transcript, so
  never grant credentials. A secret in the brief refuses the call.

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
  read that account's own row in `fable_headroom`. One consultation runs on an account at a time,
  so a second Mythos call waits for the first. `waited_s` in the reply says how long. `selector_would_pick` does not speak for it.
- **If Mythos declines**, a fresh unarmed call walks on to older Mythos versions, then Fable,
  then the rest of `models`. A security answer from a later model is weaker: say which one wrote it.

## What makes a brief sound

The consultation has the brief, the granted paths and the role text, and nothing else. It cannot
see your conversation and cannot ask. `fable_prepare` holds the form. These are yours to get right:

1. **Copy the order.** Your retelling is where a request bends. If the order has several parts,
   check that `parts` has a place for each.
2. **Keep the giver's rules apart from yours.** A reader treats every line as the order. Your own
   reading of a rule, such as "this counts as unmet", goes in `my_bounds`.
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

A brief you wrote or changed by hand gets one call with `dry_run=True` first. It is free. Read
`role_text`: it sits above your brief, so change the role if the two pull apart. Fix what
`brief_notes` names. Then send the same call without `dry_run`.

The server then cleans the brief once. House words become plain ones, unless the quoted order or a file's own name has the word, and a plain request for the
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

- On a resume `cost_usd` is the running total of the session, not the price of the resume alone.
- `review_diff` never resumes.
- `adversarial_review` resumes only its own earlier `adversarial_review` session,
  and only when the material changed and the old context helps.
- A session stays with the account that made it. A Mythos session resumes only on its pinned account.
- Handing an unarmed `implement` session back with `confirmed=True` arms it.

The full list of pitfalls is in the server's README, "fable_consult reference".
