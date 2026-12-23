"""Factory profile for Agensh's existing Codex ACP adapter; transport logic stays upstream."""

import importlib.util
import os
import sys


def load_core(root, name, relative):
    spec = importlib.util.spec_from_file_location(name, root / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def adapter(root, config):
    core = load_core(root, "factory_core_codex", "core/agent/codex/acp.py")

    class FactoryAdapter(core.Adapter):
        def __init__(self):
            super().__init__()
            self.totals = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}

        def create_process(self):
            return core.CodexProcess(
                self.on_event,
                self.on_exit,
                [
                    config["codex_binary"],
                    "app-server",
                    "--disable",
                    "multi_agent",
                    "--listen",
                    "stdio://",
                    "--strict-config",
                ],
            )

        def session_options(self, cwd):
            options = {"cwd": cwd, "approvalPolicy": "never", "sandbox": "workspace-write", "ephemeral": True}
            if config.get("model"):
                options["model"] = config["model"]
            return options

        def on_event(self, method, parameters):
            if method == "thread/tokenUsage/updated" and parameters.get("threadId") == self.session_id:
                raw = (parameters.get("tokenUsage") or {}).get("total") or {}
                total = {
                    "input_tokens": raw.get("inputTokens"),
                    "output_tokens": raw.get("outputTokens"),
                    "cached_input_tokens": raw.get("cachedInputTokens"),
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
                                        "model": config.get("model") or "unknown",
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


def serve(root, config):
    # The installed version is supplied by preflight; no registry lookup on session initialization.
    os.environ["AGENT_HARNESS"] = "codex"
    os.environ["HARNESS_VERSION"] = config["version"]
    sys.path.insert(0, str(root / "core/agent"))
    adapter(root, config).run()
