import { useState } from "react";
import { useLang } from "../i18n";
import { snooze } from "../pushPrompt";
import { usePush } from "../usePush";
import "./push.css";

/** The notifications button of the prediction pages. The browser's permission prompt only opens on a click here. */
export function PushToggle() {
  const { t } = useLang();
  const { support, publicKey, state: on, loading, enable, disable } = usePush();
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
    if (!await enable()) setError(t("浏览器没有允许通知。可以在浏览器的网站设置里打开。"));
  });
  const turnOff = () => act(async () => { snooze(); await disable(); });

  return (
    <section className="push" aria-label={t("通知")}>
      <div className="row">
        {on ? <>
          <b className="push-on">✓ {t("通知已开启")}</b>
          <button type="button" className="btn" disabled={busy} onClick={turnOff}>{t("关闭通知")}</button>
        </> : <>
          <button type="button" className="btn primary" disabled={busy} onClick={turnOn}>{t("开启通知")}</button>
          <span className="note">{t("每天一条：焦点比赛的 AI 预测和胜率")}</span>
        </>}
      </div>
      {error && <p role="alert" className="note push-hint">{error}</p>}
    </section>
  );
}
