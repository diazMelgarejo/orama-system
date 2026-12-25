# Cost Guard Behavior (Raise on Deny, Never Silent)

**Non-negotiable:** Cost gates NEVER silently reroute. When budget is insufficient,
raise an exception and let the caller decide whether to proceed.

**Foundation:** [`orchestrator/cost_guard.py`](https://github.com/diazMelgarejo/Perpetua-Tools/blob/main/orchestrator/cost_guard.py) (CostGuard class, lines 16–90)

## Real CostGuard API

```python
from orchestrator.cost_guard import CostGuard

guard = CostGuard(state_dir=".state", budget_file="budget.json")

# Check if a request fits in remaining budget (daily)
if not guard.can_spend(estimated_cost=0.003):
    raise FrugalityPolicyError(
        f"cost_gate_denied: daily budget exceeded; "
        f"snapshot: {guard.snapshot()}"
    )

# Record actual spend after successful inference
guard.record_spend(amount=0.002)

# Check alert threshold (80% of daily budget)
if guard.alert_approaching():
    log_warning(f"Cost alert: {guard.snapshot()}")

# Inspect current state (daily_spend, remaining, alert flag)
state = guard.snapshot()
# Returns: {
#     "daily_budget": 25.0,
#     "daily_spend": 12.345,
#     "remaining": 12.655,
#     "alert": False,
#     "last_reset": 1719926400.0
# }
```

**Key constants:**

- `daily_budget = $25.00` (default, settable via `set_budget()`)
- `ALERT_RATIO = 0.80` (80% triggers warning)
- Auto-resets every 24h (based on `last_reset` timestamp)

## Cost Escalation Workflow

1. **Tier 0–2 attempts:** $0 (all local/in-context)
   - No cost gate check needed
2. **Escalate to Tier 3+ (first paid tier):**
   - Estimate cost: `tier >= 3: est_cost = 0.001 * max(est_tokens, 1)`
   - Call `guard.can_spend(est_cost)`
   - If **False:** raise `FrugalityPolicyError` (fail-closed, no escalation)
   - If **True:** proceed to tier, record spend when done
3. **Track high-spend conditions:**
   - Check `guard.alert_approaching()` before Tier 5+ escalation
   - Log audit event with escalation_reason for compliance

## Integration Example

```python
from orchestrator.frugality_router import ToolCallSpec, resolve_route
from orchestrator.cost_guard import CostGuard

def escalate_with_cost_guard(spec: ToolCallSpec, target_tier: int):
    """Escalate to target_tier only if CostGuard approves."""
    guard = CostGuard()
    
    # Estimate cost for this tier
    est_cost = 0.0 if target_tier <= 2 else 0.001 * max(spec.est_tokens, 1)
    
    # Check budget
    if not guard.can_spend(est_cost):
        raise FrugalityPolicyError(
            f"cost_gate_denied: tier {target_tier} costs ${est_cost}; "
            f"remaining ${guard.snapshot()['remaining']}; "
            f"escalation_reason={spec.escalation_reason}"
        )
    
    # Budget approved; resolve route
    route = resolve_route(spec, escalation_tier=target_tier)
    
    # After inference succeeds, record actual spend
    actual_cost = 0.0 if route.tier <= 2 else route.est_cost_usd
    guard.record_spend(actual_cost)
    
    return route
```

**Policy enforcement (frugality_router.py line 94–102):**

- `_enforce_tier_policy()` checks ORAMASYS_OFFLINE and privacy_critical flags
  (NOT cost gates — that's CostGuard's job)
- Raises FrugalityPolicyError if policy violated
- Cost guard is a separate layer called by the orchestrator

## Reserve instead of check-then-record

`CostGuard` also offers `reserve` / `commit` / `rollback` (and `reserve_sync` and the other sync
forms). A reservation holds the amount while the call runs; prefer it to `can_spend` followed by
`record_spend`.
