import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { short } from "./components";

export function gitLink(project: string, base: string, head: string) {
  return "#/git?" + new URLSearchParams({ project, base, head });
}

export function gitTarget(hash = location.hash) {
  if (!hash.startsWith("#/git?")) return null;
  const params = new URLSearchParams(hash.slice(6));
  return {
    project: params.get("project") ?? "",
    base: params.get("base") ?? "",
    head: params.get("head") ?? "",
  };
}

type Patch = {
  base_sha: string;
  head_sha: string;
  patch: string;
  stat: string;
  truncated: boolean;
  redacted: boolean;
};
export async function readPatch(project: string, base: string, head: string) {
  const valid = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
  if (!valid.test(base) || !valid.test(head))
    throw new Error("Liên kết cần đủ hai SHA.");
  const patch = await api<Patch>(
    "/projects/" + project + "/diff?" + new URLSearchParams({ base, head }),
  );
  if (patch.head_sha !== head || patch.base_sha !== base)
    throw new Error("Revision trong diff không khớp.");
  return patch;
}

export function DiffText({ patch }: { patch: Patch }) {
  return (
    <>
      <p className="footnote mono">
        {short(patch.base_sha)} → {short(patch.head_sha)} ·{" "}
        {patch.stat || "Không có thay đổi"}
      </p>
      {patch.redacted && (
        <p className="banner">
          Một số nội dung đã được lọc. Kiểm tra bản gốc trên host trước khi
          duyệt.
        </p>
      )}
      {patch.truncated && (
        <p className="banner">Bản xem trước giới hạn ở 150.000 byte.</p>
      )}
      {patch.patch && (
        <pre className="diff" tabIndex={0}>
          {patch.patch}
        </pre>
      )}
    </>
  );
}

export function PinnedDiff({ project }: { project: string }) {
  const [hash, select] = useState(location.hash);
  useEffect(() => {
    const update = () => select(location.hash);
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  const target = gitTarget(hash);
  if (!target) return null;
  if (target.project !== project)
    return (
      <p className="banner error" role="alert">
        Liên kết thuộc dự án khác hoặc bạn không còn quyền xem.{" "}
        <a href="#/git">Bỏ liên kết</a>
      </p>
    );
  return <Revision key={hash} {...target} />;
}

function Revision({
  project,
  base,
  head,
}: {
  project: string;
  base: string;
  head: string;
}) {
  const [patch, setPatch] = useState<Patch | null>(null);
  const [error, fail] = useState("");
  const region = useRef<HTMLElement>(null);
  useEffect(() => {
    let active = true;
    region.current?.focus();
    readPatch(project, base, head)
      .then((result) => {
        if (active) setPatch(result);
      })
      .catch((e) => {
        if (active) fail(String(e));
      });
    return () => {
      active = false;
    };
  }, [project, base, head]);
  return (
    <section
      ref={region}
      className="panel"
      tabIndex={-1}
      aria-label="So sánh revision"
    >
      <div className="panel-header">
        <div>
          <h2>So sánh revision</h2>
          <p>Liên kết ghim theo SHA của dự án này</p>
        </div>
        <a className="text-button" href="#/git">
          Đóng diff
        </a>
      </div>
      {error ? (
        <div className="banner error" role="alert">
          {error}
        </div>
      ) : patch ? (
        <DiffText patch={patch} />
      ) : (
        <p role="status">Đang tải diff…</p>
      )}
    </section>
  );
}
