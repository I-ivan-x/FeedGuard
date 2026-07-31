# ADR-002: Human-feedback cascade over Router/LLM expansion

## Status

Accepted for FeedGuard v2.

## Context

FeedGuard v1 already demonstrates a complete product-matching and safe-repair system. Adding a
natural-language router, LLM agent, or real merchant integration would introduce a second product
problem without improving the evidence behind the existing matching decisions. The most visible
gaps are instead human review, feedback lineage, model deployment beyond a linear classifier,
drift monitoring, and recoverable schema evolution.

## Decision

FeedGuard v2 keeps one vertical product-quality service and adds:

- an E1 champion plus bounded ONNX Cross-Encoder challenger;
- an explicit human review queue and append-only decisions;
- server-rendered review and monitoring pages;
- offline feedback export, drift windows, migration, backup, audit chaining, and signed releases.

The challenger starts in shadow mode and can enter the decision cascade only through fixed
offline quality, calibration, latency, and artifact gates. It never creates merge/delete actions.

## Consequences

- The final project has a coherent human-in-the-loop ML Systems story.
- CPU deployment can demonstrate a neural model without shipping Torch or CUDA.
- A failed challenger experiment does not force unsafe promotion or prevent v2 completion.
- Static local authentication and single-instance SQLite remain explicit limitations.
- Router, LLM, external merchant writes, online learning, and distributed infrastructure remain
  out of scope and will not become a v3 backlog.
