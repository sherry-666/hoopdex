import { useState } from "react";
import { useLang } from "../i18n";
import { snooze } from "../pushPrompt";
import { DIVISIONS, teamName } from "../teams";
import { usePush } from "../usePush";
import "./push.css";

const TEAMS = DIVISIONS.flatMap(([, , teams]) => teams);

/** The notifications button of the prediction pages. `teams` (the two of a game page) are listed first. The browser's
    permission prompt only opens on the button in the panel. */
export function PushToggle({ teams = [] }: { teams?: string[] }) {
  const { t, lang } = useLang();
  const { support, publicKey, state: on, loading, enable, disable } = usePush();
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (support === "ios-install")
    return <p className="note push-hint">{t("在 iPhone 上需先添加到主屏幕才能收通知")}</p>;
  if (support === "no" || !publicKey || loading) return null;

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try { await work(); } catch { setError(t("没有成功，请稍后再试。")); } finally { setBusy(false); }
  };
  const turnOn = () => act(async () => {
    if (await enable(picked)) setOpen(false);
    else setError(t("浏览器没有允许通知。可以在浏览器的网站设置里打开。"));
  });
  const turnOff = () => act(async () => { snooze(); await disable(); setOpen(false); });
  const toggle = () => { setPicked(on?.followed_teams ?? []); setError(""); setOpen(!open); };
  const flip = (team: string) => setPicked((p) => p.includes(team) ? p.filter((x) => x !== team) : [...p, team]);

  return (
    <section className="push" aria-label={t("通知")}>
      <div className="row">
        {on ? <>
          <b className="push-on">✓ {t("通知已开启")}</b>
          {on.followed_teams.length > 0 && (
            <span className="note">{on.followed_teams.map((x) => teamName(x, lang)).join(lang === "zh" ? "、" : ", ")}</span>
          )}
          <button type="button" className="btn" aria-expanded={open} onClick={toggle}>{t("选择球队")}</button>
          <button type="button" className="btn" disabled={busy} onClick={turnOff}>{t("关闭通知")}</button>
        </> : (
          <button type="button" className="btn primary" aria-expanded={open} onClick={toggle}>{t("开启通知")}</button>
        )}
      </div>
      {open && (
        <div className="panel push-panel">
          <p>{t("每天最多一条：首场开赛前约 1 小时，发当天的预测和看点。选了球队，它们的比赛排在最前面。")}</p>
          <div className="push-teams" role="group" aria-label={t("关注的球队（可不选）")}>
            <span className="note">{t("关注的球队（可不选）")}</span>
            {[...teams, ...TEAMS.filter((x) => !teams.includes(x))].map((x) => (
              <button key={x} type="button" className="chip" aria-pressed={picked.includes(x)} title={teamName(x, lang, true)}
                onClick={() => flip(x)}>{teamName(x, lang)}</button>
            ))}
          </div>
          <div className="row">
            <button type="button" className="btn primary" disabled={busy} onClick={turnOn}>{on ? t("保存") : t("开启")}</button>
            <button type="button" className="btn" onClick={() => setOpen(false)}>{t("取消")}</button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="note push-hint">{error}</p>}
    </section>
  );
}
