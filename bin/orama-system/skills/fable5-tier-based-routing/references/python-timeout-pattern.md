# Python Monitor Until-Loop Timeout Pattern

> Extracted from `fable5-tier-based-routing/SKILL.md`'s Timeout Enforcement
> section during the 2026-07-22 skill-trimming pass. The curl time-limit
> pattern in `SKILL.md` covers the same hard invariant (10s
> timeout, no `timeout N && cmd`); this is the Python equivalent for
> callers already in a Python process.

```python
import subprocess
import time

def tier_call_with_timeout(tier_endpoint, timeout_secs=10):
    """Call inference endpoint with a hard timeout."""
    start = time.time()
    try:
        # run() drains both pipes while waiting, and kills curl when the time is up.
        done = subprocess.run(
            ["curl", "-X", "POST", tier_endpoint, "--data", "..."],
            capture_output=True,
            timeout=timeout_secs,
        )
    except subprocess.TimeoutExpired:
        pass
    else:
        return {"result": done.stdout.decode("utf-8", "replace"), "elapsed": time.time() - start}
    raise TimeoutError(f"Tier call exceeded {timeout_secs}s; escalate to next tier")
```
