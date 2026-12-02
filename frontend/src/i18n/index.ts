import { useApp } from "../stores/appStore";
import { translate, type Key } from "./dict";

export type { Key as TKey } from "./dict";
export type { Lang } from "./storage";
export { translate } from "./dict";

/** t("key") or t("key", { name: "x" }) in the current UI language. */
export function useT() {
  const lang = useApp((s) => s.language);
  return (key: Key, vars?: Record<string, string | number>) => translate(lang, key, vars);
}
