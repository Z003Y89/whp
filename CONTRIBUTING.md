# Contributing

Implement from the [wire specification](spec/whp-0.1.md). Include a synthetic request or trace, expected transition and compatibility effect for proposed changes. Changes to a wire field belong in its prose, schema, vector and both runtime checks. Explain how an extension relates to [adjacent specifications](spec/related.md).

Use the pinned setup in the README and run `bash scripts/verify.sh` and `python -m conformance.measure`. Report the commit, platform, dependencies, skipped checks and any deviations. Keep credentials, live event content and deployment names outside contributions. See [private reporting](SECURITY.md) for security-sensitive issues.
