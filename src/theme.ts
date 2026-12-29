export const THEMES = ["Dark", "Light", "System"] as const;
export type Theme = (typeof THEMES)[number];

const light = matchMedia("(prefers-color-scheme: light)");

export const savedTheme = () => (localStorage.getItem("theme") as Theme | null) ?? "Dark";

export function applyTheme(theme: Theme = savedTheme()) {
  localStorage.setItem("theme", theme);
  const isLight = theme === "Light" || (theme === "System" && light.matches);
  document.documentElement.dataset.theme = isLight ? "light" : "dark";
}

light.addEventListener("change", () => applyTheme());
