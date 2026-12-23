import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { get } from "../api";
import { useLang } from "../i18n";
import { browserSupport, PushState, restore, subscribe, unsubscribe } from "../push";
import { DIVISIONS, teamName } from "../teams";
import "./push.css";

const TEAMS = DIVISIONS.flatMap(([, , teams]) => teams);

/** The notifications button of the prediction pages. `teams` (the two of a game page) are listed first. The browser's
    permission prompt only opens on the button in the panel. */
export function PushToggle({ teams = [] }: { teams?: string[] }) {
  const { t, lang } = useLang();
  const [support] = useState(browserSupport);
  const cache = useQueryClient();
  const key = useQuery({
    queryKey: ["push-key"], staleTime: Infinity, enabled: support === "yes",
    queryFn: () => get<{ public_key: string | null }>("/api/push/vapid-public-key"),
  }).data?.public_key;
  const stateKey = ["push-state", lang];
  const state = useQuery({
    queryKey: stateKey, staleTime: Infinity, enabled: !!key, queryFn: () => restore(key!, lang),
  });
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (support === "ios-install")
    return <p className="note push-hint">{t("在 iPhone 上需先添加到主屏幕才能收通知")}</p>;
  if (support === "no" || !key || state.isLoading) return null;

  const on = state.data;
  const save = (s: PushState | null) => {
    cache.removeQueries({ queryKey: ["push-state"], type: "inactive" });
    cache.setQueryData(stateKey, s);
    setOpen(false);
  };
  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try { await work(); } catch { setError(t("没有成功，请稍后再试。")); } finally { setBusy(false); }
  };
  const enable = () => act(async () => {
    // First thing after the click: Safari only shows the prompt while it still counts as one.
    if (await Notification.requestPermission() !== "granted") {
      setError(t("浏览器没有允许通知。可以在浏览器的网站设置里打开。"));
      return;
    }
    save(await subscribe(key, lang, picked));
  });
  const disable = () => act(async () => { await unsubscribe(); save(null); });
  const toggle = () => { setPicked(on?.followed_teams ?? []); setError(""); setOpen(!open); };
  const flip = (team: string) => setPicked((p) => p.includes(team) ? p.filter((x) => x !== team) : [...p, team]);

  return (
    <section className="push" aria-label={t("通知")}>
      <div className="row">
        {on ? <>
          <b className="push-on">✓ {t("通知已开启")}</b>
          <span className="note">
            {on.followed_teams.length ? on.followed_teams.map((x) => teamName(x, lang)).join(lang === "zh" ? "、" : ", ") : t("只收每日预测")}
          </span>
          <button type="button" className="btn" aria-expanded={open} onClick={toggle}>{t("选择球队")}</button>
          <button type="button" className="btn" disabled={busy} onClick={disable}>{t("关闭通知")}</button>
        </> : (
          <button type="button" className="btn primary" aria-expanded={open} onClick={toggle}>{t("开启通知")}</button>
        )}
      </div>
      {open && (
        <div className="panel push-panel">
          <p>{t("每天首场开赛前约 1 小时提醒当天预测。选了球队，还会收到伤病变化和赛后结果。每天最多 3 条。")}</p>
          <div className="push-teams" role="group" aria-label={t("关注的球队（可不选）")}>
            <span className="note">{t("关注的球队（可不选）")}</span>
            {[...teams, ...TEAMS.filter((x) => !teams.includes(x))].map((x) => (
              <button key={x} type="button" className="chip" aria-pressed={picked.includes(x)} title={teamName(x, lang, true)}
                onClick={() => flip(x)}>{teamName(x, lang)}</button>
            ))}
          </div>
          <div className="row">
            <button type="button" className="btn primary" disabled={busy} onClick={enable}>{on ? t("保存") : t("开启")}</button>
            <button type="button" className="btn" onClick={() => setOpen(false)}>{t("取消")}</button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="note push-hint">{error}</p>}
    </section>
  );
}
