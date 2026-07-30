# ADR-001: Product matching is the v1 ML task

- Status: Accepted
- Date: 2026-07-31

## Context

The original concept mixed routing, extraction, classification, matching, agent orchestration,
and external merchant writes. That scope would make it difficult to produce strong evidence for
any one ML or reliability claim.

## Decision

FeedGuard v1 has one learned task: matching an incoming product against a frozen, read-only
catalog. Deterministic validators diagnose feed fields. The only writable field is `brand`, and
only exact internal master data can support that proposal.

## Consequences

- E0–E3 can be compared on identical blocked candidate pairs.
- Calibration, review budgets, hard negatives, and unseen products have meaningful evaluation.
- The system can demonstrate approval, idempotency, optimistic locking, audit, verification,
  and rollback without connecting to a real merchant account.
- Natural-language routing, automatic merge/delete, online catalog updates, and external writes
  are explicitly outside v1.
