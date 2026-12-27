import { useEffect, useState } from "react";
import { listPeople } from "../audit-api";
import type { EngagementPerson } from "../types";
import { BASE_URL } from "../utils";
import { useSession } from "./session";

// The firm's people, for naming user ids. Empty until loaded, or if that fails: an id then shows as its number.
export function usePeople(): EngagementPerson[] {
  const { authFetch } = useSession();
  const [people, setPeople] = useState<EngagementPerson[]>([]);
  useEffect(() => {
    let live = true;
    listPeople(BASE_URL, authFetch)
      .then((res) => live && setPeople(res))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [authFetch]);
  return people;
}
