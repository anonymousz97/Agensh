"""Factory profile for Agensh's existing Codex ACP adapter; transport logic stays upstream."""

import importlib.util
import os
import sys

COMPACT_FEATURES = ("--disable", "apps", "--disable", "plugins")


def load_core(root, name, relative):
    spec = importlib.util.spec_from_file_location(name, root / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def adapter(root, config, *, activity=None):
    core = load_core(root, "factory_core_codex", "core/agent/codex/acp.py")

    class FactoryAdapter(core.Adapter):
        def __init__(self):
            super().__init__()
            self.model = "unknown"
            self.final_text = ""
            self.reroutes = {}
            self.totals = dict.fromkeys(
                (
                    "input_tokens",
                    "output_tokens",
                    "cached_input_tokens",
                    "cache_creation_input_tokens",
                    "reasoning_tokens",
                ),
                0,
            )

        def observe_thread(self, result):
            self.model = result.get("model") or "unknown"
            self.reroutes.clear()

        def turn_options(self, parameters):
            if config.get("effort"):
                return {**parameters, "effort": config["effort"]}
            return parameters

        def process_command(self):
            command = [
                config["codex_binary"],
                "app-server",
                "--disable",
                "multi_agent",
                "--listen",
                "stdio://",
                "--strict-config",
            ]
            if config.get("compact_tools"):
                command.extend([*COMPACT_FEATURES, "-c", 'web_search="disabled"'])
            return command

        def create_process(self):
            class ObservedProcess(core.CodexProcess):
                def request(process, method, parameters, timeout=60):
                    if method == "turn/start":
                        parameters = self.turn_options(parameters)
                    response = super().request(method, parameters, timeout)
                    if method in ("thread/start", "thread/resume"):
                        self.observe_thread(response)
                    return response

            return ObservedProcess(self.on_event, self.on_exit, self.process_command())

        def session_options(self, cwd):
            options = {
                "cwd": cwd,
                "approvalPolicy": "never",
                "sandbox": config.get("permissions", "workspace-write"),
                "ephemeral": True,
            }
            if config.get("model"):
                options["model"] = config["model"]
            if limit := config.get("tool_output_token_limit"):
                options["config"] = {"tool_output_token_limit": limit}
            return options

        def on_event(self, method, parameters):
            current = parameters.get("threadId") == self.session_id
            turn = parameters.get("turnId")
            if activity and current and self.prompt_active and turn and turn == self.turn_id:
                activity.observe(self.session_id, method, parameters)
            # The shared client concatenates all deltas since the last tool. Factory
            # uses a structured last answer, so keep progress on the activity channel.
            if method == "item/agentMessage/delta":
                return
            if current and self.prompt_active:
                if method == "turn/started":
                    self.final_text = ""
                elif method == "item/completed" and turn and turn == self.turn_id:
                    item = parameters.get("item") or {}
                    if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                        text = item.get("text")
                        if isinstance(text, str) and text.strip():
                            self.final_text = text
                elif method == "turn/completed":
                    finished = parameters.get("turn") or {}
                    if not self.turn_id or finished.get("id") != self.turn_id:
                        return
                    if finished.get("status") == "completed" and self.final_text:
                        super().on_event(
                            "item/agentMessage/delta",
                            {"threadId": self.session_id, "delta": self.final_text},
                        )
                    self.final_text = ""
            if current and method == "model/rerouted" and turn and parameters.get("toModel"):
                self.reroutes[turn] = parameters["toModel"]
            if current and method == "thread/tokenUsage/updated":
                raw = (parameters.get("tokenUsage") or {}).get("total") or {}
                total = {
                    "input_tokens": raw.get("inputTokens"),
                    "output_tokens": raw.get("outputTokens"),
                    "cached_input_tokens": raw.get("cachedInputTokens"),
                    "cache_creation_input_tokens": raw.get("cacheWriteInputTokens", 0),
                    "reasoning_tokens": raw.get("reasoningOutputTokens", 0),
                }
                if all(
                    isinstance(v, int) and not isinstance(v, bool) and v >= self.totals[k]
                    for k, v in total.items()
                ):
                    delta = {key: value - self.totals[key] for key, value in total.items()}
                    self.totals = total
                    if any(delta.values()):
                        self.send(
                            {
                                "method": "session/update",
                                "params": {
                                    "sessionId": self.session_id,
                                    "update": {
                                        "sessionUpdate": "usage_update",
                                        "usage": delta,
                                        "model": self.reroutes.get(turn, self.model),
                                    },
                                },
                            }
                        )
                else:
                    self.send(
                        {
                            "method": "session/update",
                            "params": {
                                "sessionId": self.session_id,
                                "update": {"sessionUpdate": "usage_warning"},
                            },
                        }
                    )
            super().on_event(method, parameters)

    return FactoryAdapter()


def serve(root, config, directory):
    from .activity import Recorder

    # The installed version is supplied by preflight; no registry lookup on session initialization.
    os.environ["AGENT_HARNESS"] = "codex"
    os.environ["HARNESS_VERSION"] = config["version"]
    sys.path.insert(0, str(root / "core/agent"))
    adapter(root, config, activity=Recorder(directory, config)).run()
