import { useEffect, useState } from "react";
import { get, NotFound, Unauthorized } from "./api";

export const REFRESH_MS = 2000;

export type Resource<T> =
  | { state: "loading" }
  | { state: "loaded"; data: T }
  | { state: "missing" }
  | { state: "refused"; reason: string }
  | { state: "failed" };

/** What a failed load leaves: missing, refused with the backend's reason, or failed. */
function failed<T>(error: unknown): Resource<T> {
  if (error instanceof NotFound) return { state: "missing" };
  if (error instanceof Unauthorized)
    return { state: "refused", reason: error.message };
  return { state: "failed" };
}

interface Tracked<T> {
  path: string;
  resource: Resource<T>;
}

/** The first of a page's resources still on its first load, if any: the page
 * shows its parts once each has come, so that none moves as the others arrive. */
export function stillLoading(
  ...resources: Resource<unknown>[]
): Resource<unknown> | undefined {
  return resources.find((resource) => resource.state === "loading");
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
          settle(failed(error));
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
