# Security policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please do not post details of a security problem in a public issue. Instead, open an issue titled
"Security contact request" without any details, and you will be given a private way to send the report.
You will get an answer within a few days.

## Scope notes

- PMC stores memory in a local SQLite file and makes no network calls.
- The optional HTTP transport (`--transport streamable-http` / `sse`) has no authentication. Bind it to
  `127.0.0.1` only.
