import { lazy, Suspense, useState } from "react";
import QuotaPanel from "./QuotaPanel";
import type { AgentSettings, Policy, Scope } from "./agents";
import { api } from "./api";
import { date, unavailableSection } from "./components";
import type { Project, RunRecord } from "./types";
import { profileLabel, runtimeName } from "./agents";
import { AgentEditor, type EditTarget } from "./AgentEditor";
import { Profiles, Rules } from "./AgentTables";
import { AntigravityAccounts } from "./Antigravity";
import { ModelRegistry, registryState } from "./ModelRegistry";

const sections = [
  "Hồ sơ agent",
  "Quy tắc định tuyến",
  "Model Registry",
  "Quỹ token",
];
const lessonTab = sections.length + 1;
const LessonLibrary = lazy(() =>
  import("./Lessons").catch(() => unavailableSection("bài học dự án")),
);

export function AgentsView({
  settings,
  inspect,
  project,
  run,
  refresh,
  observed,
  stale,
}: {
  settings: AgentSettings;
  inspect: (id: string) => void;
  project: Project;
  run: RunRecord | null;
  refresh: () => Promise<void>;
  observed: number;
  stale: boolean;
}) {
  const [section, switchTo] = useState(0);
  const [scope, select] = useState<Scope>("project");
  const [editor, setEditor] = useState<{
    target: EditTarget;
    initial: AgentSettings;
    scope: Scope;
  } | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const owner = project.role === "owner" && !stale;
  const canWrite = owner && (scope === "project" || settings.admin);
  const policy = settings[scope];
  const registry = settings.registry;
  const edit = (target: EditTarget) => {
    setEditor({
      target,
      initial: settings,
      scope: "model" in target ? "global" : scope,
    });
    setMessage("");
    setError("");
  };
  async function commit(change: Partial<Policy>) {
    const area = editor?.scope ?? scope;
    const current = (editor?.initial ?? settings)[area];
    setBusy(true);
    setError("");
    try {
      const result = await api<Policy>(
        area === "global" ? "/agents" : "/projects/" + project.id + "/agents",
        {
          version: current.version,
          profiles: current.profiles,
          rules: current.rules,
          disabled_models: current.disabled_models,
          ...change,
        },
        "PUT",
      );
      setEditor(null);
      setMessage(
        "Đã lưu " +
          (area === "global" ? "cấu hình Factory" : project.name) +
          " · v" +
          result.version +
          ". Áp dụng cho lần giao mới.",
      );
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="agent-space">
      <div className="agent-banner">
        <div className="agent-nav" role="group" aria-label="Thiết lập agent">
          {(settings.antigravity ? [...sections, "Antigravity"] : sections).map(
            (s, i) => (
              <button
                key={s}
                aria-pressed={section === i}
                onClick={() => {
                  switchTo(i);
                  setMessage("");
                  setError("");
                }}
              >
                {s}
              </button>
            ),
          )}
          {project.role === "owner" && (
            <button
              aria-pressed={section === lessonTab}
              onClick={() => {
                switchTo(lessonTab);
                setMessage("");
                setError("");
              }}
            >
              Bài học
            </button>
          )}
        </div>
        {section < 3 && (
          <div className="agent-connection">
            <strong>
              Codex ·{" "}
              {registry.status === "ready"
                ? registry.models.length + " model"
                : registryState[registry.status]}
            </strong>
            <small>
              {registry.version ?? "Chưa rõ phiên bản"} ·{" "}
              {date(registry.observed_at)}
            </small>
          </div>
        )}
      </div>
      {run && (
        <p className="agent-order">
          Run đang chọn · {run.name}{" "}
          <strong>
            {runtimeName(run.runtime)}
            {run.mgy_profile && " · " + profileLabel(run.mgy_profile)}
            {run.model ? " · " + run.model : ""}
            {run.effort ? " / " + run.effort : ""}
          </strong>{" "}
          <a className="text-button" href="#/tasks">
            Giao việc ↗
          </a>
        </p>
      )}
      {message && (
        <p role="status" className="agent-feedback">
          {message}
        </p>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {section < 2 && (
        <>
          <div className="agent-scope">
            <div
              className="agent-toggle"
              role="group"
              aria-label="Phạm vi cấu hình"
            >
              <button
                aria-pressed={scope === "project"}
                onClick={() => {
                  select("project");
                  setMessage("");
                }}
              >
                Dự án · {project.name}
              </button>
              <button
                aria-pressed={scope === "global"}
                onClick={() => {
                  select("global");
                  setMessage("");
                }}
              >
                Toàn Factory
              </button>
            </div>
            <small>
              {!canWrite ? "Chỉ đọc · " : ""}
              {policy.version
                ? "v" +
                  policy.version +
                  " · " +
                  (policy.actor ? policy.actor + " · " : "") +
                  date(policy.created_at)
                : "Chưa có tùy chỉnh"}
            </small>
          </div>
          <p className="agent-order">
            {section === 0
              ? "Ưu tiên model và reasoning cho Codex"
              : "Ưu tiên chọn vai trò"}
            <strong>
              {section === 0
                ? "Task → Run → Dự án → Factory → Worker"
                : "Task → Quy tắc dự án → Quy tắc Factory → Main Agent"}
            </strong>
          </p>
        </>
      )}
      {section === lessonTab && project.role === "owner" ? (
        <Suspense fallback={<p role="status">Đang tải bài học…</p>}>
          <LessonLibrary
            key={project.id}
            project={project}
            inspect={inspect}
            stale={stale}
          />
        </Suspense>
      ) : section === 0 ? (
        <Profiles
          settings={settings}
          scope={scope}
          edit={canWrite && !busy ? edit : undefined}
        />
      ) : section === 1 ? (
        <Rules
          settings={settings}
          scope={scope}
          edit={canWrite && !busy ? edit : undefined}
          save={(changes) =>
            void commit(changes).catch((e) => setError(String(e)))
          }
        />
      ) : section === 3 ? (
        <QuotaPanel
          key={project.id}
          project={project}
          settings={settings}
          observed={observed}
          stale={stale}
        />
      ) : section === 4 && settings.antigravity ? (
        <AntigravityAccounts catalog={settings.antigravity} stale={stale} />
      ) : (
        <ModelRegistry
          settings={settings}
          change={
            owner && settings.admin && !busy
              ? (model) => edit({ model })
              : undefined
          }
        />
      )}
      {editor && (
        <AgentEditor
          settings={editor.initial}
          scope={editor.scope}
          target={editor.target}
          close={() => setEditor(null)}
          save={commit}
        />
      )}
    </div>
  );
}
