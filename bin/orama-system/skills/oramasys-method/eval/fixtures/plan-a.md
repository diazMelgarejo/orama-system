# Plan A: prevent duplicate alerts

For PR 123, add a set of alert IDs in memory and skip IDs already seen. The current `alert_sender.py` already logs each delivered ID, so seed the set from that log at start-up. This avoids duplicate delivery in a single process. Add a test for repeated IDs.
