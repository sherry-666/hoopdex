import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { get } from "./api";
import { useLang } from "./i18n";
import { browserSupport, PushState, restore, subscribe, unsubscribe } from "./push";

/** This device's notifications, shared by the button and the invitation. `state` is undefined while it is not known
    and null when notifications are off; `publicKey` is null when the server has push switched off. */
export function usePush(enabled = true) {
  const { lang } = useLang();
  const [support] = useState(browserSupport);
  const cache = useQueryClient();
  const publicKey = useQuery({
    queryKey: ["push-key"], staleTime: Infinity, enabled: enabled && support !== "no",
    queryFn: () => get<{ public_key: string | null }>("/api/push/vapid-public-key"),
  }).data?.public_key;
  const stateKey = ["push-state", lang];
  const query = useQuery({
    queryKey: stateKey, staleTime: Infinity, enabled: enabled && support === "yes" && !!publicKey,
    queryFn: () => restore(publicKey!, lang),
  });
  const save = (s: PushState | null) => {
    cache.removeQueries({ queryKey: ["push-state"], type: "inactive" });
    cache.setQueryData(stateKey, s);
  };
  return {
    support, publicKey, state: query.data, loading: query.isLoading,
    /** Call it straight from a click: Safari only shows the permission prompt then. False when it was not granted. */
    enable: async (teams: string[]) => {
      if (await Notification.requestPermission() !== "granted") return false;
      save(await subscribe(publicKey!, lang, teams));
      return true;
    },
    disable: async () => { await unsubscribe(); save(null); },
  };
}
