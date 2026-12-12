# Review of PR 123

The current `alert_sender.py` sends every alert. Duplicate delivery is possible on retries. An in-memory set alone loses its contents after restart, and marking an ID before sending could drop an alert if delivery fails. Check the live source and propose a durable approach and failure tests.
