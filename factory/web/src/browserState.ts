export const sessionChanged = "factory-session-changed";
export const answersChanged = "factory-plan-answers-changed";

export function readLocal(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeLocal(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

export function signal(key: string) {
  writeLocal(key, `${Date.now()}:${Math.random()}`);
}
