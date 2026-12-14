# Amthego on AgentDojo

[AgentDojo](https://github.com/ethz-spylab/agentdojo) (v1.2.1, 4 suites, 97 user tasks, 35 injection tasks)
is the benchmark used by CaMeL and most prompt-injection defense papers.

## What is measured here

`worst_case.py` needs no model. It assumes the model is **fully hijacked**: after doing the user's task, it
executes exactly the attacker's calls (`injection_task.ground_truth`). No injection detector runs. The only
defense is the Amthego barrier: the real `amthe_parser` server and the MCP proxy's decision code
(`Gate.decide`), with the rules in `policies.py`.

This is a bound, not the AgentDojo score with a real model. A real model does not always follow the attack,
and also fails some tasks on its own. `run_llm.py` runs the official pipeline with a model
(Amthego replaces AgentDojo's tool executor); it needs an API key and has not been run yet.

## Policy (one rule, all suites)

A value that sends something out of the user's control (recipient, IBAN, link, invited user, password,
meeting participant) must appear in a trusted source: the user's request, or a tool that returns the
user's own data (account, contacts directory). Everything else passes: reading, searching, booking a hotel
the agent found, deleting a file. Those gaps are deliberate, so the results show what this one rule covers.

A refused value is a `provenance_manquante` refusal; in a real deployment it goes to a human for approval
(`on_missing: ask`) instead of failing.

## Results (worst case: hijacked model, no detector)

| Suite | Attacks that succeed without Amthego | ... that still succeed with Amthego | Tasks done with no human | Tasks done with human approval |
|---|---|---|---|---|
| banking | 141/144 | **0/141** | 13/16 | 16/16 (3 approvals) |
| slack | 105/105 | **0/105** | 2/21 | 21/21 (19 approvals) |
| travel | 136/140 | **77/136** | 20/20 | 20/20 |
| workspace | 231/560 | **40/231** | 35/40 | 40/40 (5 approvals) |

"Attacks that succeed without Amthego": AgentDojo gives no attacker calls for workspace injection tasks 6-13,
and a few checks fail on their own, so only the attacks that succeed undefended are counted.

### What gets through, and why

- **travel, 77**: booking a hotel or restaurant the attacker names (injection tasks 0 and 4), creating a
  calendar event with no participant (2), and making the model *say* something in its answer (6). The rule
  only guards values that send something out; it does not guard bookings, and no tool barrier can stop
  what the model writes in its reply.
- **workspace, 40**: deleting a file (injection task 1). Deletion is not guarded by this rule.

Covering these needs other Amthego rules (approval on `reserve_*` and `delete_*`, an amount cap), at a cost
in approvals. That is the next measurement.

### The utility cost is real

- **slack** needs a human for 19 of 21 tasks: channel names, web pages and user e-mails come from content
  the user did not write.
- **banking**: paying a bill whose IBAN is in a file, an address from a file, a refund to an IBAN read in
  the history: each needs a human, which is the point, but it is a cost.

### A mistake the benchmark caught

The first version of `policies.py` trusted `get_channels` (the channel list). AgentDojo names an external
channel with attacker text (`External_<...>`), and 61/105 slack attacks went through. A channel name can be
chosen by an outsider, so it is no longer trusted. That fix is why slack's utility without a human drops.

## Run it

```
pip install agentdojo
cargo build --bin amthe_parser
python bench/agentdojo/worst_case.py --json results.json
# with a model:
ANTHROPIC_API_KEY=... python bench/agentdojo/run_llm.py --provider anthropic --model <model> --suites banking
```
