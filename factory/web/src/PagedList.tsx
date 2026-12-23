import { useState, type ReactNode } from "react";
import { useObserved } from "./useObserved";
import type { Page } from "./useWorkspaceData";

type Props<T> = {
  url: string;
  observed: number;
  buttons?: [string, string];
  children: (items: T[]) => ReactNode;
};

// Reset the whole cursor chain on a filter or scope change. Poll only the
// current page and never render results from an earlier request.
export function PagedList<T>(props: Props<T>) {
  return <Pages key={props.url} {...props} />;
}

function Pages<T>({
  url,
  observed,
  buttons = ["← Trang trước", "Trang tiếp →"],
  children,
}: Props<T>) {
  const [trail, move] = useState<string[]>([]);
  const cursor = trail.at(-1) ?? "";
  const path = cursor
    ? url +
      (url.includes("?") ? "&" : "?") +
      "cursor=" +
      encodeURIComponent(cursor)
    : url;
  const {
    data: page,
    error: failure,
    reload,
  } = useObserved<Page<T>>(path, observed);
  return (
    <>
      {failure && (
        <div className="banner error" role="alert">
          {failure}
          <button
            onClick={() => {
              move([]);
              reload();
            }}
          >
            Đọc lại từ đầu
          </button>
        </div>
      )}
      {page && !failure ? (
        children(page.items)
      ) : !failure ? (
        <p role="status">Đang tải…</p>
      ) : null}
      {(trail.length > 0 || page?.next_cursor) && !failure && (
        <div className="page-navigation">
          <button
            disabled={!trail.length || !page}
            onClick={() => move(trail.slice(0, -1))}
          >
            {buttons[0]}
          </button>
          <span>Trang {trail.length + 1}</span>
          <button
            disabled={!page?.next_cursor}
            onClick={() => {
              if (page?.next_cursor) move([...trail, page.next_cursor]);
            }}
          >
            {buttons[1]}
          </button>
        </div>
      )}
    </>
  );
}
