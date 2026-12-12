# Plan A: prevent duplicate alerts

For PR 123, add a set of alert IDs in memory and skip IDs already seen. This avoids duplicate delivery in a single process. Add a test for repeated IDs.
