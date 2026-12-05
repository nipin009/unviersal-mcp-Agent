import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/** Read KEY=value pairs from the repo .env (process env wins). */
export function env(key: string): string {
  if (process.env[key]) return process.env[key]!;
  const file = readFileSync(resolve(import.meta.dirname, "../../.env"), "utf8");
  const line = file.split("\n").find((l) => l.startsWith(`${key}=`));
  if (!line) throw new Error(`${key} not set`);
  return line.slice(key.length + 1).trim();
}
