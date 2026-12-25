import { api } from "./api";
import { date, Empty, short } from "./components";
import type { ViewProps } from "./Views";
import type { Attempt } from "./types";
import { GitCheckouts } from "./GitCheckouts";
import { GitHistory } from "./GitHistory";
import { PinnedDiff } from "./PinnedDiff";
import { SourceSync } from "./SourceSync";

export function GitView({ project, data, action, inspect, run }: ViewProps) {
  const open = (id: string) =>
    action(async () =>
      inspect(
        await api<Attempt>("/projects/" + project.id + "/attempts/" + id),
      ),
    );
  const g = data.git;
  if (!g)
    return (
      <Empty title="Git chưa khả dụng">Kiểm tra mirror và kết nối API.</Empty>
    );
  return (
    <>
      <div className="git-summary">
        <span className="mono">Nhánh gốc · {project.base_branch}</span>
        <code>{short(g.base_sha)}</code>
        <span>
          Mirror riêng · {g.branch_count} branches · {date(g.observed_at)}
        </span>
      </div>
      <PinnedDiff project={project.id} />
      <SourceSync
        run={run}
        project={project}
        action={action}
        inspect={inspect}
        observedAt={g.observed_at}
      />
      <GitHistory
        key={g.snapshot}
        initial={g}
        open={open}
        project={project}
        action={action}
      />
      <GitCheckouts project={project.id} run={run?.id} open={open} git={g} />
    </>
  );
}

export { ConflictsView } from "./ConflictsView";
