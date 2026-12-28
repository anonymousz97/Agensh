import { useState, type FormEvent } from "react";
import { Appearance } from "./Appearance";
import { api } from "./api";
export function Login({ signedIn }: { signedIn: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = new FormData(e.currentTarget);
    try {
      await api("/login", {
        username: f.get("username"),
        password: f.get("password"),
      });
      signedIn();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login">
      <Appearance />
      <div className="login-card">
        <img src="/assets/factory.svg" width="64" height="64" alt="" />
        <h1>Đăng nhập Factory</h1>
        <form onSubmit={submit} className="form">
          <label>
            Tài khoản
            <input
              autoFocus
              autoComplete="username"
              name="username"
              required
              defaultValue="operator"
            />
          </label>
          <label>
            Mật khẩu
            <input
              autoComplete="current-password"
              name="password"
              type="password"
              required
            />
          </label>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <button className="primary" disabled={busy}>
            {busy ? "Đang đăng nhập…" : "Vào công xưởng →"}
          </button>
        </form>
        <details className="login-help">
          <summary>Trợ giúp đăng nhập</summary>
          <p>
            Dùng tài khoản do quản trị viên cấp. Tài khoản mặc định khi cài
            local là <b>operator</b>. Mật khẩu do người khởi tạo Factory đặt.
            Nếu quên, hãy nhờ quản trị viên đặt lại trên máy chủ.
          </p>
          <p>
            Khi khởi động lần đầu trên máy cá nhân, chạy{" "}
            <code>bash factory/dev.sh</code> từ gốc Agensh. Nếu Factory đang
            chạy, hãy đăng nhập và mở tab <b>Help</b> để xem các bước tiếp theo.
          </p>
        </details>
      </div>
      <p className="login-footer">SWE Agent Factory · Agensh</p>
    </main>
  );
}
