# Read-only AI supervisor

The supervisor reads an approved [experiment registry](MCP.md#local-setup) and keeps its workflow in a separate SQLite journal. Observe and deterministic diagnosis use base Python. A model selects from supplied interpretations, hypotheses and measurements. Gate outcomes, numbers and citations come from verified artifacts.

## Configure and run

Save `.local/ai.toml` next to the registry. Paths in the policy resolve relative to the policy file.

~~~toml
experiments = "runs.toml"
hosted_enabled = false

[model]
adapter = "local"
model = "qwen2.5-0.5b"
endpoint = "http://127.0.0.1:18116/v1/chat/completions"

[limits]
deadline_seconds = 150
request_seconds = 50
max_attempts = 2
token_budget = 32768
output_tokens = 256
cost_budget_microdollars = 0
~~~

Omit `[model]` for model-free operation. Optional `[knowledge]` uses an index, source registry and context limit. Per-task `[routes.*]` use the same fields as `[model]`. [Knowledge configuration](KNOWLEDGE.md)

~~~sh
eda-flow ai --config .local/ai.toml --journal .local/ai.sqlite3 observe --experiment gcd
eda-flow ai --config .local/ai.toml --journal .local/ai.sqlite3 --json diagnose --experiment ibex --check setup
eda-flow ai --config .local/ai.toml --journal .local/ai.sqlite3 explain \
  --experiment gcd --request-id gcd-review --question 'Why did GCD fail setup?'
eda-flow ai --config .local/ai.toml --journal .local/ai.sqlite3 replay gcd-review
~~~

Place `--json` before the action. Repeat `--filter KEY=VALUE` to constrain retrieval to the experiment's design, platform, corner or run. The supported questions cover timing, verification, equivalence and pinned ORFS options. Missing evidence or an unrelated request can end in abstention. The `diagnose` action exposes the complete deterministic report at `observation.diagnosis`. [Timing diagnosis](TIMING_DIAGNOSIS.md)

## Providers and budgets

- `disabled` retains observation. `mock` returns fixture selections.
- `local` connects directly to an existing server on numeric loopback at `/v1/chat/completions`. The measured setup used llama.cpp `b12361` and a CPU Qwen2.5-0.5B-Instruct Q4_K_M model. [Server schema](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- `openai` uses the fixed Responses API endpoint with `store=false`. Set `hosted_enabled = true`, provide `OPENAI_API_KEY` in the environment, and use `--consent-hosted` for each authorized explanation or diagnosis. Configure input and output rates and a nonzero cost budget. [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)

Time, attempts, output tokens, response bytes and estimated cost are bounded. The gateway reserves request and output capacity before dispatch, then settles against reported token usage. Hosted timeout or an uncertain interrupted hosted response ends without a retry. Keep credentials out of policy text, questions and source material, and protect the journal as private engineering data.

## Workflow state and recovery

A journal binds request, policy, evidence and output digests to a request ID. Identical requests deduplicate. Use `inspect` for state, `replay` for saved output, `resume` to revalidate current evidence, and `cancel` to stop a late selection from committing. After abrupt interruption, wait for the owner lease to expire before resuming. Changed evidence withdraws the current result while retaining historical replay. A new request ID starts a new workflow.

## Validation

Mock and live loopback both completed four answerable reference queries with 19 supported facts and abstained on both negative cases. Local inference took 0.844–4.796 s on those requests. A separate diagnosis evaluation preserved the deterministic measurements and abstained before dispatch on malformed, ambiguous and missing report cases. Hosted behavior was exercised with fixtures. [Recorded supervisor evaluation](https://github.com/wellitsabhinav/eda-flow/blob/e18b0b8d9e1531c6a44a4bb2bbac8f8ae771180c/docs/AI_EVALUATION.md)
