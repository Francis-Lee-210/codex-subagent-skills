# Does delegating to free DeepSeek reduce Codex usage?

**English** · [简体中文](README.zh-CN.md) · [Attempts and prompts](results.json) · [Recalculate](summary.py) · [Generate inputs](fixtures.py)

**Direct execution was faster and used fewer main-model tokens on these three small tasks.** Delegation increased main-model tokens in all eight pairs in which both routes passed. The median increase was 36,843 tokens and the median added time was 127.9 seconds. None of the 27 Codex threads returned a usable credit estimate, so the difference in plan usage and charges remains unknown.

We ran three rounds on one Mac on December 12, 2026. Each pair used identical input files and task text. In A, GPT-6.3 Astra solved the task directly. In B, the same main model delegated to GPT-6 Luna, which launched DeepSeek V4.1 Flash Free through OpenCode and returned its result to the main model.

| All formal attempts | A · Direct | B · Delegated |
| --- | ---: | ---: |
| Passed / attempted | 9 / 9 | 8 / 9 |
| Median time per attempt | 10.9 s | 130.3 s |
| Total Astra tokens | 450,988 | 738,908 |
| Uncached Astra input | 113,202 | 118,008 |
| Total Luna tokens | Unused | 4,363,462 |
| External tokens reported by OpenCode | Unused | 362,711 |
| Astra tokens per accepted delivery | 50,109.8 | 92,363.5 |
| Luna tokens per accepted delivery | Unused | 545,432.8 |

Totals include cache hits. Per-delivery figures divide usage across **all** attempts by the number of passes. Host review declined attempt 3 before the worker launched because permission to send the contents of the fixture files was unclear. Its 66.446 seconds, 54,721 Astra tokens and 248,857 Luna tokens remain in B. It generated no external request and was never retried. We report each model separately because a common savings percentage would require comparable units.

## Where the time went

| Task | A passed | B passed | Pairs | Extra Astra tokens, median [min, max] | Extra seconds, median [min, max] |
| --- | ---: | ---: | ---: | ---: | ---: |
| Filter five rows using a policy file | 3/3 | 2/3 | 2 | 8,525 [1,595, 15,455] | 114.6 [112.4, 116.9] |
| Fix Python ordering and run tests | 3/3 | 3/3 | 3 | 60,859 [30,990, 76,411] | 119.5 [103.5, 141.2] |
| Aggregate 1,440 rows across six CSV files | 3/3 | 3/3 | 3 | 42,696 [1,104, 42,887] | 164.2 [136.3, 190.4] |

Each difference is B minus A for passing attempts on the same task in the same round. We took the median of those differences. Subtracting the two overall medians answers a different question.

B included startup, permission handling, progress checks and retrieval of the final answer. The eight successful Relay runs each recorded 9 to 16 command attempts. Luna had 3,816,064 cache hits by token count across 4,317,664 input tokens. Separating cache hits changes part of the picture. On the CSV aggregation task the median paired change in uncached main input was **12,086 fewer tokens**, even though total main tokens increased.

| Tokens per accepted delivery, including failures | A main | B main | B Luna | B OpenCode |
| --- | ---: | ---: | ---: | ---: |
| Filter | 38,892.7 | 74,825.5 | 520,137.0 | 16,312.5 |
| Repair | 53,246.7 | 109,333.3 | 447,798.3 | 29,222.0 |
| Aggregate | 58,190.0 | 87,085.7 | 659,931.0 | 80,806.7 |

For tasks that need only a few local operations, start directly if the goal is to minimize time or main-model tokens. Longer tasks, parallel work, larger repositories and other model combinations need their own measurements.

## Check the results

Run these commands from this directory with Python 3.11 or later. Both work offline.

```sh
python -B summary.py
python -B fixtures.py
```

The first command recomputes group totals and paired differences from [results.json](results.json). The second creates ten synthetic files in a new temporary directory, verifies the SHA-256 hashes of all inputs and original Chinese prompts, and prints the directory. To repeat the tasks, copy only the current task's files into an empty workspace. Keep the answer key and report out of the model context.

- **Setup.** macOS 15.7.5 arm64, Codex app-server 0.177.1. The main model was `gpt-6.3-astra` with `ultra` effort and `priority` service. Each Relay used `gpt-6-luna` at `medium` effort. Its service tier was unconfirmed. Every attempt started in a new main thread. B allowed one new Relay. Filtering and aggregation used `read-only`, repair used `workspace-write`. Normal host review applied. B requested the permissions needed to launch the sandboxed worker and reach its local controls. We counted the route-specific instructions and coordination in each arm.
- **Order and timing.** In order, round 1 ran repair AB, filter BA, aggregate AB. Round 2 ran aggregate BA, repair BA, filter AB. Round 3 ran filter AB, aggregate AB, repair AB. The turn limit was 660 seconds and the worker limit was 210 seconds. Timing ran from submission to the end of the main turn, including its own checks. Independent grading followed. Order was only partially balanced. We did not warm or flush shared caches.
- **Checks.** Filtering required parseable JSON equal to `["J3","J1"]`. Aggregation required integer totals of 8,751 north, 10,166 south and 8,951 west. Both required identical files before and after. Repair started with a failing test, allowed only `queue_ops.py` to change, required the original tests and separate empty and duplicate checks to pass, and required the final reply `OK`. In attempt 14 the Relay appended status details after the external answer. The main thread delivered just the correct JSON. We verified the stored external answer and acknowledgement on all eight successful runs.
- **Codex accounting.** We matched parent and child threads, turns and runs. For each thread the sum of step counters matched the cumulative total and the final local record. Input includes cache reads and output includes reasoning. The direct main threads recorded 34 usage updates. Delegated main threads recorded 53 and Luna recorded 156. A second `account/usage/read` check still returned no thread credits.
- **External accounting.** All eight OpenCode 2.4.2 launches used `--require-free` with the anonymous route, zero catalog rates and other models disabled. We checked the request text, event hashes, terminal status, acknowledgement and cleanup. We summed each native `session_v2` tree once, covering eight roots with no descendants. OpenCode reported 77,435 uncached input, 280,704 cache reads, zero cache writes, 3,545 visible output and 1,027 reasoning tokens. Its cost estimate was US$0. We could not reconcile provider billing. A reported zero may reflect missing upstream detail.
- **Scope.** Four development pilots preceded the formal run. Both direct pilots returned correct answers, one with an unintended delegation. The two delegated pilots encountered nested dispatch and local socket access problems respectively. We corrected the routing and launch instructions before starting these 18 attempts. We did not run a separate OpenCode-only arm. The data lists the measured source hashes. Windows executable lookup changed subsequently. The published data contains synthetic inputs, hashes and anonymized metrics.
