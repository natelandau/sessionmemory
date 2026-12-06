---
title: Cluster tests start peer nodes with the peer module and run only with mix test --only cluster
uuid: a9969a36-66e2-4a36-ad80-fab1096dfc41
summary: Tests tagged cluster boot two or three extra BEAM nodes through Parley.ClusterCase
  and :peer, take about 40 seconds, and are excluded by default; they need epmd running
  and PARLEY_TEST_DATABASE_URL like every database test.
created: '2026-01-29T14:02:51Z'
updated: '2026-01-29T14:02:51Z'
---
`test/test_helper.exs` calls `ExUnit.start(exclude: [:cluster])`. Run them with:

```
mix test --only cluster
```

`Parley.ClusterCase` starts peers with `:peer.start_link(%{name: ..., args:
["-setcookie", cookie]})`, loads the code paths of the test node, and starts the
`:parley` application on each with a test config that sets `cluster.dns_name` to
nothing and joins nodes by name instead.

Requirements:

- the test node must be distributed: `mix test` is run through
  `elixir --sname parley_test -S mix test`, which the `test.cluster` alias does;
- `epmd` running, which `--sname` starts by itself on a dev machine but not in the CI
  container, where the job runs `epmd -daemon` first;
- `PARLEY_TEST_DATABASE_URL`, shared by all peers. Each test gets its own schema
  (`parley_test_<n>`), since the SQL sandbox cannot span nodes.

They are slow (about 40 seconds for the suite) and CI runs them in a separate job.
The netsplit tests use `Parley.ClusterCase.partition/2`, which disconnects nodes and
sets `dist_auto_connect` to `never` so they stay apart.

## Read when

- writing a test that needs more than one node
- cluster tests fail with nodedown at start
