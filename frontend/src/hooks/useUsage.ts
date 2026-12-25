import { useEffect, useState } from "react";
import { api } from "../api/client";

/** How many questions are left today; null for admins and while unknown. Asked again whenever
 * an answer starts or ends. */
export function useUsage(running: boolean): { left: number; limit: number } | null {
  const [usage, setUsage] = useState<{ left: number; limit: number } | null>(null);
  useEffect(() => {
    let live = true;
    api
      .usage()
      .then((u) => live && setUsage(u.limit === null ? null : { left: Math.max(0, u.limit - u.used), limit: u.limit }))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [running]);
  return usage;
}
