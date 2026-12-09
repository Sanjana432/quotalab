# Engineering walkthrough

## Reproduce the comparison

Use the [README setup](README.md) to start the bundled demo and run the checks.

Replay a family of burst traces with quiet periods and competing clients. Compare decisions exactly around a time-window boundary.

## Verify the result

A configuration should be explainable from its documented budget, burst behavior, and clock rules. Locate one request where two algorithms disagree.

## Explain the tradeoff

Single-process replay makes the limiter semantics inspectable. A distributed policer needs an explicit plan for clock skew, partition behavior, and request key cardinality.
