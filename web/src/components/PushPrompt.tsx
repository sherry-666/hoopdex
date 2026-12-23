import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useLang } from "../i18n";
import { due, recall, remember, snooze } from "../pushPrompt";
import { usePush } from "../usePush";
import "./push.css";

const TICK_S = 5;

/** The invitation to turn on notifications, once someone has used the site for a while. It is our own card: the
    browser's permission prompt only opens on its Allow button. */
export function PushPrompt() {
  const { t } = useLang();
  const [ready, setReady] = useState(() => due(recall(), Date.now()));
  const [step, setStep] = useState<"ask" | "busy" | "failed" | "done" | "closed">("ask");
  const push = usePush(ready);

  useEffect(() => {
    if (ready) return;
    const timer = setInterval(() => {
      if (document.visibilityState !== "visible") return;
      const m = recall();
      remember({ ...m, seconds: m.seconds + TICK_S });
      if (due(recall(), Date.now())) setReady(true);
    }, TICK_S * 1000);
    return () => clearInterval(timer);
  }, [ready]);
  useEffect(() => {
    if (step !== "done") return;
    const timer = setTimeout(() => setStep("closed"), 8000);
    return () => clearTimeout(timer);
  }, [step]);

  const install = push.support === "ios-install";
  if (!ready || step === "closed" || push.support === "no" || !push.publicKey) return null;
  // Already on, still loading, or blocked in the browser, where asking again cannot work.
  if (!install && step === "ask" && (push.state !== null || Notification.permission === "denied")) return null;

  const later = () => { snooze(); setStep("closed"); };
  const allow = async () => {
    setStep("busy");
    try {
      if (await push.enable([])) setStep("done");
      else later();
    } catch { setStep("failed"); }
  };
  return (
    <aside className="panel push-prompt" aria-label={t("通知")}>
      {step === "done" ? <>
        <b role="status">✓ {t("通知已开启")}</b>
        <div className="row">
          <Link className="btn" to="/predict" onClick={() => setStep("closed")}>{t("选择球队")}</Link>
          <button type="button" className="btn" onClick={() => setStep("closed")}>{t("关闭")}</button>
        </div>
      </> : <>
        <b>{t("允许通知，每天接收 AI 预测和比赛动态")}</b>
        <p className="note">
          {step === "failed" ? t("没有成功，请稍后再试。")
            : install ? t("在 iPhone 上需先添加到主屏幕才能收通知") : t("每天最多一条，首场开赛前发送。")}
        </p>
        <div className="row">
          {!install && <button type="button" className="btn primary" disabled={step === "busy"} onClick={allow}>{t("允许通知")}</button>}
          <button type="button" className="btn" onClick={later}>{install ? t("知道了") : t("以后再说")}</button>
        </div>
      </>}
    </aside>
  );
}
