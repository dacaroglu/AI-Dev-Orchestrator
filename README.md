# AI Dev Orchestrator

**What happens when two reviewers pass a pull request, but someone pushes another commit while they’re reviewing it?**

This Python example holds the change for a fresh review. It runs two independent checks concurrently, ties each result to the repository and both Git revisions, then reads the branch tips again before making a recommendation.

[Review policy](review_gate/core.py) · [Runnable example](review_gate/__main__.py) · [Tests](tests/test_gate.py)

## Try the race condition

Run from the repository root with Python 3.11 or later. Everything uses the standard library and runs offline.

```sh
python -m review_gate stale
```

The code reviewer and QA reviewer both return `pass`. While they work, the simulated head changes. The decision includes these fields.

```json
{
  "result": "HOLD",
  "reasons": ["repository, base or head changed during review"]
}
```

| Command | Scenario | Expected result | Exit |
| --- | --- | --- | ---: |
| `python -m review_gate pass` | Both reports match the current change | Ready for human review | 0 |
| `python -m review_gate block` | A retry creates a duplicate ticket | Hold | 1 |
| `python -m review_gate stale` | The branch moves during review | Hold | 1 |
| `python -m review_gate timeout` | One reviewer misses the shared deadline | Hold | 1 |

## How the decision works

```mermaid
flowchart LR
    C[Repository + base + head] --> S[Sentinel · code review]
    C --> Q[Chaos · QA]
    S --> G[Atlas · check both reports]
    Q --> G
    G --> R{Same refs and two passes?}
    R -->|Yes| H[Human review]
    R -->|No| B[Hold]
```

The reviewers are asynchronous Python callables. The coordinator uses an `asyncio.TaskGroup` and one deadline for both checks and the final ref read. Results retain a stable order regardless of which reviewer finishes first.

- If one reviewer throws an exception, the other can still report its findings. The coordinator records the exception type and omits the provider's raw error text.
- A missing explanation, unexpected role or stale report counts as incomplete. A second review cannot stand in for QA.
- An expired deadline stops the work. A caller cancelling the operation receives the cancellation.

## Scope

The coordinator and its tests run locally. Sentinel, Chaos and Atlas describe roles in a workflow. The CLI uses **simulated reviewer responses and Git refs** so anyone can reproduce the failure cases without credentials. It makes no model calls, pushes or merges.

A live integration would need to authenticate each provider, validate and redact its output, and bind the final write to the reviewed revision. A branch could move again after the last read. The recommendation alone cannot authorize a merge.

## Tests

```sh
python -m unittest discover -s tests -v
```

The tests use a synchronization barrier to check concurrency and cover duplicate roles, changed refs, missing evidence, provider errors, timeouts and cancellation.

[Deniz Acaroglu](https://github.com/dacaroglu) · [OrderFlow product walkthrough](https://github.com/dacaroglu/OrderFlow-Showcase)
