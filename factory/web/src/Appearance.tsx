import { useLayoutEffect, useState } from "react";
import { readLocal, writeLocal } from "./browserState";
import { Icon } from "./components";

export function usePreference<T extends string>(
  key: string,
  options: readonly T[],
) {
  const [value, setValue] = useState<T>(() => {
    const saved = readLocal(key);
    return options.find((option) => option === saved) ?? options[0];
  });
  function choose(next: T) {
    setValue(next);
    writeLocal(key, next);
  }
  return [value, choose] as const;
}

const modes = ["dark", "light", "system"] as const;
export function Appearance() {
  const [mode, choose] = usePreference("factory.appearance", modes);
  useLayoutEffect(() => {
    const scheme = window.matchMedia("(prefers-color-scheme: light)");
    const apply = () => {
      document.documentElement.dataset.appearance =
        mode === "system" ? (scheme.matches ? "light" : "dark") : mode;
    };
    apply();
    if (mode !== "system") return;
    scheme.addEventListener("change", apply);
    return () => scheme.removeEventListener("change", apply);
  }, [mode]);
  return (
    <label className="appearance" title="Giao diện">
      <Icon name="appearance" />
      <select
        aria-label="Giao diện"
        value={mode}
        onChange={(event) =>
          choose(modes.find((m) => m === event.target.value) ?? "dark")
        }
      >
        <option value="dark">Than chì</option>
        <option value="light">Sáng</option>
        <option value="system">Theo hệ thống</option>
      </select>
    </label>
  );
}
