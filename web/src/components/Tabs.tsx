import { ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { openTab } from "../gameTabs";
import "./gamecard.css";

/** The sections of a page under its answer card, one at a time. The open one is in the address (?tab=), and the others
 *  stay mounted, so what was opened or ticked in them is kept. */
export function Tabs<T extends string>({ label, tabs }: { label: string; tabs: { id: T; title: string; body: ReactNode }[] }) {
  const [params, setParams] = useSearchParams();
  const open = openTab(params.get("tab"), tabs.map((x) => x.id));
  const pick = (tab: T) => setParams((old) => { const next = new URLSearchParams(old); next.set("tab", tab); return next; },
    { replace: true, preventScrollReset: true });
  return (
    <>
      <div className="seg seg-lg gc-tabs" role="group" aria-label={label}>
        {tabs.map((x) => <button key={x.id} type="button" aria-pressed={x.id === open} onClick={() => pick(x.id)}>{x.title}</button>)}
      </div>
      {tabs.map((x) => <div key={x.id} className="gc-tab" hidden={x.id !== open}>{x.body}</div>)}
    </>
  );
}
