import { useEffect, useRef, useState } from "react";
import { api } from "./api";

type Snapshot<T> = { url: string; data?: T; error?: string };

// One outstanding GET for a page, plus one queued refresh. Polling must not
// invalidate a response just because the network is slower than the poll.
export function useObserved<T>(url: string, observed: number, delay = 0) {
  const [value, save] = useState<Snapshot<T>>();
  const [version, reset] = useState(0);
  const refresh = useRef(() => {});
  useEffect(() => {
    if (!url) {
      refresh.current = () => {};
      save(undefined);
      return;
    }
    let active = true,
      busy = false,
      again = false;
    async function load() {
      if (!active) return;
      if (busy) {
        again = true;
        return;
      }
      busy = true;
      try {
        const data = await api<T>(url);
        if (active) save({ url, data });
      } catch (error) {
        if (active) save({ url, error: String(error) });
      } finally {
        busy = false;
        if (active && again) {
          again = false;
          void load();
        }
      }
    }
    const timer = window.setTimeout(() => {
      refresh.current = load;
      void load();
    }, delay);
    refresh.current = () => {};
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [url, delay, version]);
  useEffect(() => {
    refresh.current();
  }, [observed]);
  const current = value?.url === url ? value : undefined;
  return {
    data: current?.data,
    error: current?.error,
    reload: (data?: T) => {
      save(data ? { url, data } : undefined);
      reset((v) => v + 1);
    },
  };
}
