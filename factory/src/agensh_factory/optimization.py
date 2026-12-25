"""Bounded, advisory tool signals. No commands or outputs leave the observing process."""

import hashlib
import json

WARNINGS = {"repeated_action", "no_file_change"}


class ToolWatch:
    """One observer per native assignment. Warn once per condition, never stop a session."""

    def __init__(self, profile):
        config = profile or {}
        self.repeats = config.get("detect_repeated_actions")
        self.edits = config.get("no_progress_warning") and config.get("permissions") != "read-only"
        self.previous = None
        self.streak = self.commands = 0
        self.sent = set()

    def observe(self, tool):
        if not (self.edits or self.repeats) or not isinstance(tool, dict):
            return []
        kind = tool.get("type")
        if kind not in ("commandExecution", "command_execution"):
            self.previous = None
            if kind in ("fileChange", "file_change") and tool.get("status") == "completed":
                self.commands = 0
            return []

        self.commands += 1
        notices = []
        if self.edits and self.commands >= 12:
            notices.append("no_file_change")
        command = tool.get("command")
        output = tool.get("aggregatedOutput", tool.get("aggregated_output"))
        code = tool.get("exitCode", tool.get("exit_code"))
        if self.repeats and isinstance(command, str) and isinstance(output, str) and type(code) is int:
            value = json.dumps([command, output, code, tool.get("cwd")])
            current = hashlib.sha256(value.encode()).digest()
            self.streak = self.streak + 1 if self.previous == current else 1
            self.previous = current
            if self.streak >= 3:
                notices.append("repeated_action")
        else:
            self.previous = None
        new = [notice for notice in notices if notice not in self.sent]
        self.sent.update(new)
        return new
