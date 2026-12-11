# Security policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's
[private vulnerability reporting](https://github.com/Abdullah-Dawoud/PMC/security/advisories/new) instead.
You will get an answer within a few days.

## Scope notes

- PMC stores memory in a local SQLite file and makes no network calls.
- The optional HTTP transport (`--transport streamable-http` / `sse`) has no authentication. Bind it to
  `127.0.0.1` only.
