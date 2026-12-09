export type LangCode = "en" | "it" | "es" | "fr" | "de" | "pl" | "no";

const COUNTRY_TO_LANG: Record<string, LangCode> = {
  IT: "it", SM: "it", VA: "it",
  ES: "es", MX: "es", AR: "es", CO: "es", CL: "es", PE: "es",
  FR: "fr", BE: "fr", LU: "fr", MC: "fr",
  DE: "de", AT: "de", CH: "de",
  PL: "pl",
  NO: "no",
};

export function detectLangFromHeaders(cfCountry?: string | null, acceptLang?: string | null): LangCode {
  const c = (cfCountry || "").trim().toUpperCase();
  if (c && COUNTRY_TO_LANG[c]) return COUNTRY_TO_LANG[c];
  const al = (acceptLang || "").toLowerCase();
  for (const code of ["it", "es", "fr", "de", "pl", "no", "en"] as LangCode[]) {
    if (al.startsWith(code)) return code;
  }
  return "en";
}
