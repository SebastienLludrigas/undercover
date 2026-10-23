import { useEffect, useState } from "react";
import { get, NotFound } from "./api";

export const REFRESH_MS = 2000;

export type Resource<T> =
  | { state: "loading" }
  | { state: "loaded"; data: T }
  | { state: "missing" }
  | { state: "failed" };

interface Tracked<T> {
  path: string;
  resource: Resource<T>;
}

/** Load a resource from the API and, with refresh on, reload it every two seconds until it is missing. */
export function useResource<T>(path: string, refresh: boolean): Resource<T> {
  const [tracked, setTracked] = useState<Tracked<T>>({
    path,
    resource: { state: "loading" },
  });

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const settle = (resource: Resource<T>) => {
      if (!active) return;
      setTracked({ path, resource });
      if (refresh && resource.state !== "missing") {
        timer = setTimeout(load, REFRESH_MS);
      }
    };
    const load = () => {
      get<T>(path).then(
        (data) => {
          settle({ state: "loaded", data });
        },
        (error: unknown) => {
          settle({ state: error instanceof NotFound ? "missing" : "failed" });
        },
      );
    };
    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [path, refresh]);

  return tracked.path === path ? tracked.resource : { state: "loading" };
}
