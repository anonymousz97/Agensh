export const sessionChanged = "factory-session-changed";
export const answersChanged = "factory-plan-answers-changed";

// Access to the storage object itself can throw in restricted WebViews.
type Area = "localStorage" | "sessionStorage";
function read(area: Area, key: string) {
  try {
    return window[area].getItem(key);
  } catch {
    return null;
  }
}

function write(area: Area, key: string, value: string) {
  try {
    window[area].setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

export const readLocal = (key: string) => read("localStorage", key);
export const readSession = (key: string) => read("sessionStorage", key);
export const writeLocal = (key: string, value: string) =>
  write("localStorage", key, value);
export const writeSession = (key: string, value: string) =>
  write("sessionStorage", key, value);

export function signal(key: string) {
  writeLocal(key, `${Date.now()}:${Math.random()}`);
}
