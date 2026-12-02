export type Lang = "vi" | "en";

export function loadLanguage(): Lang {
  try {
    const v = localStorage.getItem("wae.lang");
    if (v === "vi" || v === "en") return v;
  } catch {
    /* storage unavailable: fall back to default */
  }
  return "vi";
}

export function saveLanguage(l: Lang) {
  try {
    localStorage.setItem("wae.lang", l);
  } catch {
    /* ignore */
  }
}
