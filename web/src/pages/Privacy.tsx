import { Fragment, ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { get } from "../api";
import { useLang, usePageTitle } from "../i18n";

// The text lives in ballstats/privacy.py, so the server-rendered page and this one never drift apart.
interface PolicySection { heading: string; paragraphs?: string[]; items?: { label: string; text: string }[] }
interface Policy { title: string; effective: string; intro: string[]; sections: PolicySection[] }

const LINK = /\[([^\]]+)\]\(((?:https?:\/\/|mailto:)[^)\s]+)\)/g;

/** Text with its [words](url) links as anchors. */
export function withLinks(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(LINK)) {
    out.push(text.slice(last, m.index));
    out.push(<a key={m.index} href={m[2]} target="_blank" rel="noopener noreferrer">{m[1]}</a>);
    last = m.index! + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

export default function Privacy() {
  const { lang, t } = useLang();
  const policy = useQuery({ queryKey: ["privacy", lang], queryFn: () => get<Policy>(`/api/privacy?lang=${lang}`) });
  const d = policy.data;
  usePageTitle(d?.title ?? t("隐私政策"));
  return (
    <section className="panel privacy">
      {!d ? (
        <p>{policy.isError ? t("没有成功，请稍后再试。") : t("正在加载{what}……", { what: t("隐私政策") })}</p>
      ) : (
        <>
          <h1>{d.title}</h1>
          <p className="privacy-date">{d.effective}</p>
          {d.intro.map((p, i) => <p key={i}>{withLinks(p)}</p>)}
          {d.sections.map((s) => (
            <Fragment key={s.heading}>
              <h2>{s.heading}</h2>
              {s.items && (
                <ul>
                  {s.items.map((it) => <li key={it.label}><strong>{it.label}</strong> {withLinks(it.text)}</li>)}
                </ul>
              )}
              {s.paragraphs?.map((p, i) => <p key={i}>{withLinks(p)}</p>)}
            </Fragment>
          ))}
        </>
      )}
    </section>
  );
}
