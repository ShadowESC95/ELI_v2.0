# Code mode: a small program that calls ELI's own actions

Instead of choosing one action at a time, the model writes a short program against a small API, and
ELI runs that program inside its own process. One request can then take several steps, use the result
of one in the next, and cost far fewer tokens than a round trip per step.

**Reach.** Code mode runs only with **Full Control on**, and only when it is asked for by name:
`CODE_SOLVE` with `args.code_mode` (or `args.execute_via_eli`) set. The router never chooses it by
itself for a request in chat. `CODE_SOLVE` without it is the coding agent (`coding_agent.md`), which
writes a script and tests it in a separate process.

## The parts

| Part | File | What it does |
|---|---|---|
| Runner | `eli/coding/code_mode.py` | `run_code_mode(request, generate, max_attempts=2)`: the model writes the program, it is checked and run, and on an error the model gets the error and one more try |
| Checker and executor | `eli/coding/restricted_exec.py` | refuses unless Full Control is on (`is_full_control()`), checks the program's syntax tree, then runs it with a cut-down set of built-ins |
| The API the program sees | `eli/tools/api.py` | `api.call("ACTION", **args)`, a few named helpers over it, and `api.actions()`, the list of what may be called |

## What a program may do

- **Language.** Assignments, conditions, loops, comprehensions, arithmetic, f-strings, calls. No
  `import`, no `def`, `lambda`, `class`, `with`, `try`, `eval`, `exec`, `open`, `getattr`, no
  attribute that starts with an underscore and no name that starts with two. Anything outside the list is refused before it
  runs, and the names that could escape are not there at run time either.
- **Actions.** Only what a model may choose on its own (`llm_intent.model_may_choose`: 166 of the
  executor's 208 actions) and what the caller's role allows (`authority_gate.check`). The shell,
  forgetting, plugin installs, ELI's own settings and confirmations need the person's own words, so
  a call to one raises `PermissionError` and the program stops there.
- **Result.** What the program leaves in its result or prints comes back with the program itself, so
  the reply can be written from what really happened.

## Why it does not use the coding sandbox

`eli/coding/sandbox.py` runs code in a separate process with a scrubbed environment and a CPU limit. That
is right for a script that stands alone, and useless here: the program has to reach the running ELI,
its loaded model and its memory. So the protection is a check of the program before it runs and a
namespace with nothing dangerous in it, behind the Full Control switch. It is weaker than a separate
process, which is why it is never on by default.

## Not built

- The router choosing code mode by itself for a request with several steps.
- Picking the few actions that fit a request: the model is shown the first forty names of
  `api.actions()`, in alphabetical order, whatever was asked.

Tests: `tests/test_code_mode.py`.
