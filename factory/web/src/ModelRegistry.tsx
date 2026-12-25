import type { AgentSettings } from "./agents";
import { date, Panel, Empty } from "./components";

export const registryState: Record<string, string> = {
  ready: "Đã kết nối",
  offline: "Worker ngoại tuyến",
  stale: "Dữ liệu đã cũ",
  unavailable: "Codex chưa sẵn sàng",
  unknown: "Chưa có danh sách",
};
export function ModelRegistry({
  settings,
  change,
}: {
  settings: AgentSettings;
  change?: (model: string) => void;
}) {
  const { status, models, observed_at } = settings.registry;
  const disabled = settings.global.disabled_models ?? [];
  const absent = disabled.filter((id) => !models.some((m) => m.id === id));
  return (
    <Panel
      title="Model Registry"
      note={"Codex · " + registryState[status] + " · " + date(observed_at)}
    >
      {models.length ? (
        <div
          className="table-scroll"
          role="region"
          aria-label="Danh sách model"
          tabIndex={0}
        >
          <table>
            <thead>
              <tr>
                <th>Model</th>
                <th>Reasoning effort</th>
                <th>Đơn giá / 1M token</th>
                <th>Trạng thái</th>
              </tr>
            </thead>
            <tbody>
              {models.map((m) => {
                const locked = disabled.includes(m.id);
                return (
                  <tr key={m.id}>
                    <td>
                      <strong>{m.name}</strong>
                      <small className="mono">{m.id}</small>
                      {m.default && (
                        <span className="agent-chip">Mặc định của worker</span>
                      )}
                    </td>
                    <td>
                      <span className="agent-efforts">
                        {m.efforts.map((e) => (
                          <span
                            key={e}
                            className={
                              e === m.default_effort ? "agent-chip" : ""
                            }
                          >
                            {e}
                          </span>
                        ))}
                      </span>
                    </td>
                    <td>
                      {m.price ? (
                        <>
                          <b>{m.price.currency}</b> · {m.price.input} vào /{" "}
                          {m.price.output} ra
                          <small>
                            Cache đọc {m.price.read} · ghi {m.price.write}
                          </small>
                          <small>{m.price.version}</small>
                        </>
                      ) : (
                        "Chưa có đơn giá"
                      )}
                    </td>
                    <td>
                      <span>{locked ? "Tạm khóa" : "Khả dụng"}</span>
                      {change && (
                        <button
                          className="text-button"
                          aria-label={(locked ? "Mở lại " : "Tạm khóa ") + m.id}
                          onClick={() => change(m.id)}
                        >
                          {locked ? "Mở lại" : "Tạm khóa"}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty title={registryState[status]}>
          Kiểm tra đăng nhập Codex và heartbeat của worker. Factory sẽ tự cập
          nhật danh sách khi kết nối lại.
        </Empty>
      )}
      {absent.length > 0 && (
        <div className="agent-hint">
          Đã tạm khóa ngoài danh sách{" "}
          {absent.map((id) =>
            change ? (
              <button key={id} onClick={() => change(id)}>
                Mở lại {id}
              </button>
            ) : (
              <span key={id}>{id} </span>
            ),
          )}
        </div>
      )}
      <p className="agent-hint">
        Mức reasoning tô xanh là mặc định do model công bố. Đơn giá lấy từ biểu
        phí đã đăng ký trên host bằng <code>factory add-price</code>. Chi phí
        chỉ được tính khi có đủ dữ liệu sử dụng và giá.
      </p>
    </Panel>
  );
}
