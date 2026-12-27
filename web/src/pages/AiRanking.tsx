import { Link } from "react-router-dom";
import { useArenaRecord } from "../api";
import { ModelRecord } from "../components/Predictions";
import { useLang, usePageTitle } from "../i18n";
import { modelPath } from "../models";

/** /ai-ranking: which AI predicts NBA games best. The leaderboard is the AI arena's (ModelRecord); the server writes
 * the same answer into the page for search engines (seo.ai_ranking). */
export default function AiRanking() {
  const { lang } = useLang();
  const zh = lang === "zh";
  usePageTitle(zh ? "哪个 AI 预测 NBA 最准？NBA AI 预测排行榜" : "Which AI predicts the NBA best? NBA AI prediction leaderboard");
  const models = useArenaRecord().data?.models ?? [];
  return (
    <>
      <section className="panel halftone" style={{ background: "var(--pop-red)", color: "#fff", borderColor: "#111" }}>
        <h1 style={{ fontSize: "var(--size-h1)" }}>{zh ? "哪个 AI 预测 NBA 最准？" : "Which AI predicts the NBA best?"}</h1>
        <p style={{ margin: "6px 0 0" }}>
          {zh
            ? `NBA AI 预测排行榜：${models.length || ""} 个 AI 模型和 Hoopedia 自己的模型预测同样的比赛，开赛即锁定，赛后按比分打分。`
            : `The NBA AI prediction leaderboard: ${models.length || ""} AI models and Hoopedia's own model pick the same games, locked at tipoff and graded on the final score.`}{" "}
          <Link to="/predict" style={{ color: "inherit", fontWeight: 700 }}>{zh ? "今日 AI 预测" : "Today’s AI picks"} →</Link>
        </p>
      </section>
      <ModelRecord />
      <section className="panel">
        <h2>{zh ? "AI 擂台怎么比" : "How the AI arena works"}</h2>
        <p>{zh
          ? "每个比赛日，所有 AI 模型拿到同样的赛前数据：战绩、近况、主客场、背靠背、伤病名单和打法对位，各自预测胜者和胜率，看不到 Hoopedia 的预测，也看不到彼此的答案。模型自己没给出有效答案算弃权，弃权算错；接口故障导致的缺席不计分。"
          : "Every game day, each AI model gets the same pregame data: records, recent form, home and road splits, back-to-backs, the injury report and style matchups. Each picks a winner and a win probability without seeing Hoopedia's prediction or the other models' answers. A model that fails to give a valid answer has abstained, which counts as a miss; a pick lost to an outage of the model's service is not scored."}</p>
        <p>{zh
          ? "命中率是押对胜者的比例。Brier 分数是预测胜率和实际结果的平方差的平均，越低越好，每场都猜 50% 是 0.25，所以它也奖励把握大小说得准。"
          : "Hit rate is the share of games where the model named the winner. The Brier score is the average squared gap between the win probability and the result; lower is better, and always saying 50% scores 0.25, so it also rewards being right about how sure to be."}</p>
        {models.length > 0 && <p>
          {zh ? "每个模型的战绩：" : "Every model’s record: "}
          {models.map((m, i) => <span key={m.id}>{i > 0 && " · "}<Link to={modelPath(m.name)}>{m.name}</Link></span>)}
        </p>}
        <p><Link to="/predict/record">{zh ? "Hoopedia 预测战绩" : "Hoopedia prediction record"} →</Link></p>
      </section>
    </>
  );
}
