export const tabs = [
  { id: "tasks", title: "Giao việc", group: "Dự án" },
  { id: "progress", title: "Tiến độ" },
  { id: "git", title: "Git tree" },
  { id: "conflicts", title: "Conflicts" },
  { id: "sessions", title: "Sessions", group: "Vận hành" },
  { id: "usage", title: "Token burn" },
  { id: "agents", title: "Agents & Models" },
  { id: "help", title: "Help", group: "Hướng dẫn" },
];

export function normalize(text: string) {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replaceAll("đ", "d")
    .replaceAll("**", "");
}
