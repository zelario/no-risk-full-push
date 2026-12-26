import * as drawings from "country-flag-icons/string/3x2";

const FLAGS = drawings as Record<string, string>;

/** English country name -> two-letter code, for every country that has a flag. */
const CODES = new Map<string, string>([["Turkey", "TR"], ["UK", "GB"], ["USA", "US"]]);
const names = new Intl.DisplayNames("en", { type: "region" });
for (const code of Object.keys(FLAGS)) {
  if (/^[A-Z]{2}$/.test(code)) CODES.set(names.of(code)!, code);
}

/** Drawn, because Windows has no flag emojis. Shows nothing for a country it does not know. */
export function Flag({ country }: { country: string }) {
  const code = CODES.get(country);
  if (!code) return null;
  return <img className="flag" src={`data:image/svg+xml,${encodeURIComponent(FLAGS[code])}`} alt={country} title={country} />;
}
