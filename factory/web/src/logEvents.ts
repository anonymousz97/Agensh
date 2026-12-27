import { date, labels } from "./components";
import type { LogEvent } from "./useTaskLogs";

const names: Record<string, string> = {
  "attempt.queued": "Đã xếp hàng",
  "attempt.waiting": "Đang chờ công cụ của agent",
  "attempt.resumed": "Đã sẵn sàng giao lại",
  "attempt.requeued": "Đã tạo lệnh mới sau gián đoạn",
  "plan.conflict": "Phát hiện xung đột khi ghép các bước",
  "attempt.granted": "Đã cấp slot",
  "attempt.received": "Runner đã nhận việc",
  "attempt.retried": "Đã yêu cầu chạy lại",
  "attempt.cancel_requested": "Đã yêu cầu hủy",
  "attempt.cancelled": "Đã hủy lượt chạy",
  "attempt.stale": "Lượt chạy đã cũ",
  "attempt.unknown": "Chưa rõ trạng thái lượt chạy",
  "attempt.recovered": "Đã đối soát lượt chạy",
  "repair.queued": "Đã xếp hàng lượt sửa",
  "verification.queued": "Đã xếp hàng kiểm tra hoặc sửa theo Tester",
  "verification.report": "Đã nhận báo cáo của Tester",
  "verification.recheck": "Đã yêu cầu Tester kiểm tra lại cùng commit",
  "verification.skipped": "Chưa thể giao lượt kiểm tra tiếp theo",
  "verification.evidence_retry":
    "Đã chạy lại bộ lệnh và chuyển bằng chứng cho Tester mới",
  "repair.skipped": "Đã chặn lượt sửa",
  "repair.question": "Chờ chỉ dẫn sau hai lượt sửa",
  "repair.answered": "Đã ghi nhận chỉ dẫn",
  "repair.closed": "Đã đóng câu hỏi kiểm thử",
  "source.sync_requested": "Yêu cầu đồng bộ nguồn",
  "source.conflict": "Xung đột khi đồng bộ",
  "session.begin": "Bắt đầu phiên",
  "session.native": "Đã ghi nhận phiên",
  "session.end": "Kết thúc phiên",
  "turn.begin": "Bắt đầu lượt xử lý",
  "turn.end": "Kết thúc lượt xử lý",
  "tool.begin": "Bắt đầu dùng công cụ",
  "tool.end": "Kết thúc dùng công cụ",
  "model.usage": "Ghi nhận token",
  "model.usage_warning": "Cảnh báo số liệu token",
  "optimization.warning": "Cảnh báo hiệu suất",
  "optimization.repeated_failure": "Lỗi kiểm thử lặp lại sau khi sửa",
  "optimization.baseline": "Kiểm tra bản gốc",
  "delivery.queued": "Chờ tích hợp",
  "delivery.published": "Đã gửi bản bàn giao",
  "delivery.accepted": "Đã nghiệm thu",
  "delivery.rejected": "Yêu cầu sửa",
  "integration.requested": "Yêu cầu tích hợp",
  "integration.blocked": "Tích hợp bị chặn",
  "integration.unknown": "Chưa rõ kết quả tích hợp",
  "integration.withdraw_requested": "Yêu cầu rút bản bàn giao",
  "integration.withdrawn": "Đã rút bản bàn giao",
  "budget.stop_requested": "Yêu cầu dừng do hạn mức",
  "retention.requested": "Yêu cầu dọn dữ liệu",
  "retention.applied": "Đã áp dụng chính sách lưu trữ",
};

function source(kind: string) {
  if (/^(attempt|repair|source)\./.test(kind)) return "Giao việc";
  if (/^(delivery|integration|review)\./.test(kind)) return "Nghiệm thu";
  if (
    /^(checks?|ci|verification)\./.test(kind) ||
    kind === "optimization.baseline"
  )
    return "Kiểm thử";
  if (/^(acp\.|codex\.|antigravity\.)?tool\./.test(kind)) return "Công cụ";
  if (/^(acp|codex|antigravity|turn|agent)\./.test(kind)) return "Agent";
  return "Factory";
}

export function eventRow(event: LogEvent) {
  const { kind, turn, seq, slot, tool, status, stop, reason } = event;
  const title = names[kind.replace(/^(acp|codex|antigravity)\./, "")] ?? kind;
  const details = [
    seq != null && "#" + seq,
    slot != null && "Slot " + slot,
    turn != null && "Lượt " + turn,
    tool,
    status && (labels[status] ?? status),
    stop && "Dừng · " + stop,
  ]
    .filter(Boolean)
    .join(" · ");
  const category = source(kind);
  const time = date(event.at);
  return {
    id: event.id,
    time,
    category,
    title,
    details,
    kind,
    reason,
    failed:
      [status, stop].some((value) => value === "failed" || value === "error") ||
      kind === "integration.blocked",
    search: [category, time, title, kind, details, status, reason]
      .join(" ")
      .toLowerCase(),
  };
}
