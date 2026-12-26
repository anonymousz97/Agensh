import { useEffect, useRef, useState } from "react";
import { readLocal, writeLocal } from "./browserState";
import type { PendingQuestion } from "./plans";

export function useQuestionAlerts(
  account: string,
  questions: PendingQuestion[] | undefined,
  open: (question: PendingQuestion) => void,
) {
  const preference = "factory-question-notifications:" + account;
  const ledger = "factory-seen-questions:" + account;
  const [enabled, setEnabled] = useState(() => readLocal(preference) === "1");
  const [notice, setNotice] = useState<string>();
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState(false);
  const seen = useRef(new Set<string>());
  const desktop = useRef<{ id: string; notification: Notification } | null>(
    null,
  );
  const supported =
    window.isSecureContext &&
    typeof Notification !== "undefined" &&
    typeof Notification.requestPermission === "function" &&
    !!navigator.locks;
  const denied = supported && Notification.permission === "denied";

  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === preference || event.key === null)
        setEnabled(readLocal(preference) === "1");
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [preference]);

  useEffect(() => () => desktop.current?.notification.close(), []);

  useEffect(() => {
    const previous = desktop.current;
    if (
      previous &&
      (!enabled ||
        denied ||
        !questions?.some((q) => q.attempt_id === previous.id))
    ) {
      previous.notification.close();
      desktop.current = null;
    }
    setNotice((previous) =>
      questions?.some((q) => q.attempt_id === previous) ? previous : undefined,
    );
    if (!questions) return;
    let active = true;
    function deliver() {
      if (!active || !questions) return;
      const background = document.hidden;
      if (
        background &&
        !(
          supported &&
          readLocal(preference) === "1" &&
          Notification.permission === "granted"
        )
      )
        return;

      // Keep opaque IDs for pending questions and recent questions that left
      // the feed, since a role change can make the same question visible again.
      const storedIds = readLocal(ledger) ?? "";
      const stored = new Set(storedIds.split(" ").filter(Boolean));
      const incoming = questions.filter(
        (q) => !stored.has(q.attempt_id) && !seen.current.has(q.attempt_id),
      );
      const current = new Set(questions.map((q) => q.attempt_id));
      const history = [...new Set([...stored, ...seen.current])]
        .filter((id) => !current.has(id))
        .slice(-256);
      seen.current = new Set([...history, ...current]);
      const ids = [...seen.current].join(" ");
      const saved = ids === storedIds || writeLocal(ledger, ids);
      if (!incoming.length) return;
      const question = incoming[0];
      if (background && saved) {
        try {
          desktop.current?.notification.close();
          const notification = new Notification("SWE-Agent-Factory", {
            body: "Agent đang chờ bạn trả lời.",
          });
          desktop.current = { id: question.attempt_id, notification };
          notification.onclick = () => {
            notification.close();
            open(question);
            window.focus();
          };
          notification.onerror = () => setNotice(question.attempt_id);
          return;
        } catch {
          setMessage("Trình duyệt chưa hiện được thông báo hệ thống.");
        }
      }
      setNotice(question.attempt_id);
    }
    // The read and write must be atomic across windows of this origin before
    // any system notification is sent.
    if (navigator.locks)
      void navigator.locks.request(ledger, deliver).catch(() => {
        if (active && !document.hidden)
          setMessage("Chưa đồng bộ được thông báo giữa các tab.");
      });
    else deliver();
    return () => {
      active = false;
    };
  }, [denied, enabled, ledger, open, preference, questions, supported]);

  async function toggle() {
    setMessage("");
    if (enabled) {
      if (writeLocal(preference, "0")) setEnabled(false);
      else setMessage("Trình duyệt chưa lưu được lựa chọn.");
      return;
    }
    if (!supported || asking) return;
    setAsking(true);
    try {
      const permission =
        Notification.permission === "granted"
          ? "granted"
          : await Notification.requestPermission();
      if (permission !== "granted") {
        setMessage(
          permission === "denied"
            ? "Trình duyệt đã chặn thông báo. Bạn có thể đổi quyền trong cài đặt trang."
            : "Bạn chưa cấp quyền thông báo trình duyệt.",
        );
        return;
      }
      if (writeLocal(preference, "1")) setEnabled(true);
      else setMessage("Trình duyệt chưa lưu được lựa chọn.");
    } catch {
      setMessage("Trình duyệt chưa cấp được quyền thông báo.");
    } finally {
      setAsking(false);
    }
  }

  return {
    enabled,
    supported,
    asking,
    message:
      message ||
      (denied
        ? "Trình duyệt đã chặn thông báo. Bạn có thể đổi quyền trong cài đặt trang."
        : ""),
    toggle,
    notice: questions?.find((q) => q.attempt_id === notice),
    dismiss: () => setNotice(undefined),
  };
}
