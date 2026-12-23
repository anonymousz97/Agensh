import { useState, type FormEvent } from "react";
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
      <div className="login-brand">
        <div className="brand-mark">
          F<span>▰</span>
        </div>
        <span>
          SWE AGENT
          <br />
          <b>FACTORY</b>
        </span>
      </div>
      <div className="login-card">
        <span className="eyebrow">OPERATOR ACCESS</span>
        <h1>Chào mừng đến công xưởng.</h1>
        <p>Không gian điều hành công việc, agent và chất lượng phần mềm.</p>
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
        <small>Tài khoản được khởi tạo bằng factory init trên server.</small>
      </div>
      <p className="login-footer">Built on Agensh · Local control plane</p>
    </main>
  );
}
