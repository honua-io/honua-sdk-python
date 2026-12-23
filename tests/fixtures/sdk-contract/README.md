# SDK Contract Fixtures

These JSON fixtures define cross-SDK semantics for the Honua shared source and
query contract. They are meant to be consumed by JavaScript, Python, and .NET
tests.

The fixtures validate behavior and envelopes, not exact method spelling. Each
SDK should map the same concepts into idiomatic local names.

Current fixtures:

- `semantic-contract.v1.json`: protocol and capability registries, common
  language binding names, result-envelope scenarios, unsupported-capability
  expectations, and degraded-result expectations.
- `behavior.v1.json`: behavior cases, such as paging and agent tools. The
  same file, with the digest in `behavior.v1.sha256`, is used by the other SDKs.
  `agentTools` runs in `tests/test_shared_agent_tool_contract.py`. Metadata names
  are local: `appliedLimit` is `applied_limit` in Python.

When `semantic-contract.v1.json` changes, update:

- The source/query section in `docs/core-client.md`
- The parity notes in `docs/protocol-parity.md`
- The JavaScript and .NET fixture consumers in their SDK repositories
