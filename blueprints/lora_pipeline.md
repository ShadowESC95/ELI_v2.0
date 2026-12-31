# LoRA fine-tuning — the pipeline

How ELI trains an adapter from its own reviewed conversations: which files do it, in which order, what
starts it, and what stays manual. The step-by-step guide for a person is `finetuning_guide.md`; the learning
package as a whole is `learning.md`.

## The stages

`eli/learning/lora_pipeline.py::run_pipeline` runs a fixed sequence (it does not use the `eli/core/dag`
engine): **preflight → build_job → [train] → eval (inspect)**. It is a **dry run by default**: every gate
runs, no GPU is touched and no adapter is written. Real training needs `execute=True`.

| Stage | Module | What it does |
|---|---|---|
| Guard plan | `lora_trainer_guard.py` | the declared targets and the safety checks on each |
| Preflight | `training_preflight.py` | is the target's base, dataset, adapter folder and device ready |
| Data | `dataset_builder.py`, `export_trainable_dataset.py`, `merge_reviewed_datasets.py`, `review_queue.py` | candidates from logged turns, a person's review, the reviewed rows as one dataset |
| Training | `lora_trainer.py` | the PEFT LoRA run |
| Check | `lora_eval.py` | inspects the adapter afterwards |

The training run itself (`lora_trainer.run_training`): tokenise (cut and padded, `labels=input_ids`) →
`AutoModelForCausalLM` → `LoraConfig` → `get_peft_model` → `Trainer` with
`DataCollatorForLanguageModeling(mlm=False)` → `trainer.train()` → `save_pretrained` (adapter and
tokeniser). Only reviewed rows are used, a GGUF is **never** trained directly, and an adapter is never
overwritten unless asked.

**Which layers are trained** (`lora_trainer._resolve_target_modules`) is read from the loaded architecture:
the known projection layers it has (q/k/v/o_proj, qkv_proj, gate/up/down_proj, c_attn, query_key_value, …),
an explicit adapter setting first, and PEFT's `"all-linear"` when none is recognised.

## What starts it

- `LORA_STATUS` ("lora status", "is lora ready"): read only; preflight for each declared target, the
  built-ins and the operator's own (`training_preflight.preflight_all`).
- `LORA_TRAIN` ("train a lora", "fine-tune yourself", "run lora training"): the pipeline as a **dry run**.
  Chat has no way to ask for the real run. The target is chosen as the scheduled job's is
  (`training_preflight.targets_to_train`): the declared target the request names, else the first one
  preflight reports ready; with none ready it says so, with each target's problems, and runs nothing.
- "Train a lora overnight [N steps]" → `SCHEDULE_TASK` with the `lora` kind (`_worker_lora`): runs
  `run_pipeline(execute=True)` unattended on the target chosen the same way, for N steps (50 when the
  request names none, at most 2000). In the `goal_driven` operator mode the autonomy scheduler queues this
  job itself, at most once a week, for a declared target that passes preflight, and names it in the job.
- **Labs ▸ 🎓 Training**: four steps, Hardware → Target → Data → Train, with live step and loss on a worker
  thread, a dry-run readiness check, and cancel. See `gui.md`.

## Targets are declared by the operator (`target_registry.py`)

Nothing trains unless it was declared. Two targets come built in (`eli_phi`, `eli_phi_ultra`); any other
Hugging Face causal language model folder is declared at runtime and written to `targets.json` in
`paths.learning_dir()` (`training/` in a source checkout, `<data dir>/training` in a packaged install). The
model family is **read** from the base model's own `config.json` and checked against the declaration.

## Rows are approved by a person (`review_queue.py`)

The trainer uses only rows a person approved for that target. `ReviewQueue` sorts the candidates first: what
is provably unusable is rejected, what needs a look is flagged. It **never approves** by itself; approving,
editing and rejecting are the person's acts, and a test holds it to that.

## The device

The memory needed is estimated from the model, not a fixed floor. The accelerator is named by vendor
(NVIDIA, AMD through ROCm, Apple MPS, Intel XPU), and falling back to the CPU is said, with what would
fix it. QLoRA (4-bit nf4 with a paged optimiser, on NVIDIA with `bitsandbytes`) lets a small card train the
adapter.

## The prompt format follows the base

`_format_example` uses the tokeniser's own `chat_template`, so a model is trained on the turn markers it will
see in use. A plain fallback format serves a tokeniser that has none.

## Where files go

Plans and reports are in `learning_dir()/runs` (`lora_trainer_guard.runs_dir()`), the registry and the
targets' datasets under `paths.learning_dir()`, and the adapters in the models folder
(`paths.lora_adapters_dir()`). None of them is written into the program's own folder in a packaged install.
A dataset that cannot be built is named in the job's problems.

## Still manual

Merging the adapter and converting the result to GGUF. `training/merge_and_convert.py` does it but depends
on `unsloth`, which is in no requirements file and not in the `training` extra of `pyproject.toml`. The
Training tab says so when a run finishes, rather than implying that the model in use has changed.

Tests: `tests/test_lora_pipeline.py` (layer choice, stage order, a dry run trains nothing, both actions,
routing, the scheduled kind) and the `tests/test_learning_*.py` files.
