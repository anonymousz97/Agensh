import { useEffect, useRef, useState } from "react";
import { Icon } from "./components";
import { useObserved } from "./useObserved";
import type { Task } from "./types";
import { normalize, tabs, taskQuery } from "./navigation";

function isShortcut(event: KeyboardEvent) {
  const target =
    event.target instanceof Element ? event.target : document.activeElement;
  return (
    !event.defaultPrevented &&
    !event.isComposing &&
    event.keyCode !== 229 &&
    !event.repeat &&
    event.metaKey !== event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey &&
    event.key.toLowerCase() === "k" &&
    !(
      target instanceof HTMLElement &&
      (target.isContentEditable ||
        target.closest(
          'input, textarea, select, [role="textbox"], [role="searchbox"], [role="combobox"]',
        ))
    ) &&
    !document.querySelector(
      'dialog[open], [role="dialog"], [role="alertdialog"]',
    )
  );
}

export function QuickNavigator({
  current,
  project,
  openTask,
}: {
  current: string;
  project?: string;
  openTask: (project: string, id: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const previous = useRef<HTMLElement | null>(null);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const term = normalize(query).trim();
  const requested = taskQuery(query);
  const lookup = useObserved<{ items: Task[] }>(
    project && requested.length >= 2
      ? "/projects/" +
          project +
          "/tasks/page?" +
          new URLSearchParams({
            limit: "6",
            deliverables_only: "true",
            search: requested,
          })
      : "",
    0,
    180,
  );
  const matches = [
    ...tabs.filter((tab) => normalize(tab.title).includes(term)),
    ...(lookup.data?.items || []).map((task) => ({
      id: "task-" + task.id,
      title: task.title,
    })),
  ];
  const active = matches[index];

  function open(origin: HTMLElement | null) {
    setIndex(0);
    setQuery("");
    previous.current = origin;
    dialog.current?.showModal();
    dialog.current?.querySelector("input")?.focus();
  }
  function choose(id: string) {
    dialog.current?.close();
    if (id.startsWith("task-") && project) openTask(project, id.slice(5));
    else location.hash = "/" + id;
  }
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (!isShortcut(event)) return;
      event.preventDefault();
      open(
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null,
      );
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  useEffect(() => {
    if (dialog.current?.open)
      dialog.current
        .querySelector('[aria-selected="true"]')
        ?.scrollIntoView({ block: "nearest" });
  }, [index, query]);

  return (
    <>
      <button
        ref={trigger}
        className="quick-trigger"
        aria-label="Chuyển nhanh"
        title="Chuyển nhanh (⌘K hoặc Ctrl+K)"
        aria-haspopup="dialog"
        aria-keyshortcuts="Meta+k Control+k"
        onClick={(e) => open(e.currentTarget)}
      >
        <Icon name="search" />
        <span>Chuyển nhanh</span>
        <kbd
          aria-hidden="true"
          data-keys={navigator.platform.startsWith("Mac") ? "⌘K" : "Ctrl K"}
        />
      </button>
      <dialog
        ref={dialog}
        className="navigator"
        aria-label="Chuyển nhanh"
        onClose={() => {
          if (dialog.current?.open) return;
          setQuery("");
          const origin = previous.current;
          (origin?.isConnected && origin !== document.body
            ? origin
            : trigger.current
          )?.focus({ preventScroll: true });
        }}
      >
        <div className="navigator-search">
          <Icon name="search" />
          <input
            role="combobox"
            aria-label={
              project ? "Tìm công việc hoặc màn hình" : "Tìm màn hình"
            }
            aria-expanded="true"
            aria-controls="destinations"
            aria-autocomplete="list"
            aria-activedescendant={active && "dest-" + active.id}
            maxLength={200}
            placeholder={
              project ? "Tìm công việc hoặc màn hình…" : "Tìm màn hình…"
            }
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setIndex(0);
            }}
            onKeyDown={(e) => {
              if (
                e.nativeEvent.isComposing ||
                e.keyCode === 229 ||
                e.metaKey ||
                e.ctrlKey ||
                e.altKey ||
                e.shiftKey
              )
                return;
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                const count = matches.length;
                if (count)
                  setIndex(
                    (index + count + (e.key === "ArrowDown" ? 1 : -1)) % count,
                  );
              } else if (e.key === "Enter" && active) {
                e.preventDefault();
                choose(active.id);
              }
            }}
          />
          <button
            className="icon-button"
            aria-label="Đóng"
            onClick={() => dialog.current?.close()}
          >
            <Icon name="close" />
          </button>
        </div>
        <div
          role="listbox"
          aria-label={project ? "Màn hình và công việc" : "Màn hình"}
          id="destinations"
        >
          {matches.map(({ id, title }, i) => (
            <div
              key={id}
              role="option"
              aria-current={current === id ? "page" : undefined}
              aria-selected={i === index}
              id={"dest-" + id}
              onClick={() => choose(id)}
            >
              <Icon name={id.startsWith("task-") ? "tasks" : id} />
              <span>{title}</span>
              {id.startsWith("task-") && (
                <small className="mono">#{id.slice(5, 13)}</small>
              )}
              {current === id && (
                <small title="Đang mở">
                  <Icon name="check" />
                </small>
              )}
            </div>
          ))}
        </div>
        {lookup.error ? (
          <p role="status">Chưa tìm được công việc trong dự án.</p>
        ) : (
          !matches.length && (
            <p role="status">
              {project && requested.length >= 2 && !lookup.data
                ? "Đang tìm…"
                : "Không tìm thấy kết quả phù hợp."}
            </p>
          )
        )}
        <div className="navigator-help">↑ ↓ Chọn · Enter Mở · Esc Đóng</div>
      </dialog>
    </>
  );
}
