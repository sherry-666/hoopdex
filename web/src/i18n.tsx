import { useLocation, useNavigate } from "react-router-dom";
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";

export type Lang = "zh" | "en";

/* UI text. Keys are the Chinese source strings; {name} marks a variable. */
const UI_EN: Record<string, string> = {
  // privacy policy (its text comes from the API in both languages)
  "隐私政策": "Privacy Policy", "广告": "Advertisement",
  // tactics lab (its tactics come from the API in both languages)
  "战术实验室": "Tactics Lab", "选择内容": "Choose a view", "选择战术": "Choose a tactic", "选择步骤": "Choose a step",
  "20 套攻防体系：怎么跑，每个位置干什么、要什么本事，谁克谁。": "20 systems: how each one runs, what every position does and needs, and what beats what.",
  "进攻战术": "Offenses", "防守战术": "Defenses", "跑位图": "The play", "变种": "Variants",
  "适合": "Works when", "怕": "Fails when", "代表": "Seen in", "五个位置": "The five positions", "点号码，在图上只看这个人。": "Pick a number to follow that player on the court. ",
  "“数据里最像”按 {season} 赛季数据和必备属性选出。": "\"Closest by the numbers\" compares each player's {season} stats with what the position needs.",
  "必备": "Must have", "加分": "Nice to have", "数据里最像": "Closest by the numbers", "每项能力看的是什么数据": "The stats behind each skill",
  "起始站位": "Starting spots", "起始站位。黄圈是这套防守让出来的地方": "Starting spots. The yellow circles are what this defense gives up",
  "站位": "Start", "第 {n} 步": "Step {n}", "播放": "Play", "暂停": "Pause",
  "跑动": "Cut", "运球": "Dribble", "传球": "Pass", "掩护": "Screen", "让出来的地方": "Open spot",
  "打得动这些防守": "Beats these defenses", "碰到这些防守要小心": "Watch out for these defenses", "克得住这些进攻": "Stops these offenses", "碰到这些进攻要小心": "Watch out for these offenses",
  "没有明显占便宜的对手，全看执行。": "No clear edge over anyone. It all comes down to execution.", "没有明显吃亏的对手，全看执行。": "No clear weakness against anyone. It all comes down to execution.",
  "大优": "Big edge", "小优": "Slight edge", "还有 {n} 个，看完整的克制表": "{n} more in the full table",
  "这一格怎么看": "This matchup", "看进攻跑位": "See the play", "看防守站位": "See the setup", "克制表": "The table", "进攻 \\ 防守": "Offense \\ defense",
  "{offense} 对 {defense}：{verdict}": "{offense} against {defense}: {verdict}",
  // notifications
  "通知": "Notifications", "开启通知": "Get notifications", "通知已开启": "Notifications on", "关闭通知": "Turn off",
  "每天一条：焦点比赛的 AI 预测和胜率": "One a day: the top game's AI pick and win probability",
  "允许通知，每天接收 AI 预测和比赛动态": "Allow notifications to receive daily AI predictions and game updates",
  "每天最多一条，首场开赛前发送。": "One a day at most, before the first game.", "允许通知": "Allow notifications", "以后再说": "Not now", "知道了": "Got it",
  "关闭": "Close", "没有成功，请稍后再试。": "That didn't work. Please try again later.",
  "浏览器没有允许通知。可以在浏览器的网站设置里打开。": "Your browser is not allowing notifications. You can turn them on in its site settings.",
  "在 iPhone 上需先添加到主屏幕才能收通知": "On iPhone, add Hoopedia to your Home Screen first to get notifications",
  // AI arena
  "AI 预测擂台": "AI Prediction Arena", "Hoopedia 预测模型": "Hoopedia model",
  "按战绩押（胜率高的一方）": "Better record (higher win%)", "永远猜主队": "Always the home team", "AI 合议": "AI consensus", "合议": "Consensus",
  "每天第一场比赛开赛前，{n} 个大模型拿到同一份资料（战绩、赛程强度与休息、近 10 场攻防效率、打法、球员近 5 场表现、在场与下场分差、缺阵战绩、预计首发、伤病、交手和可用的历史对位数据），不联网搜索，各自预测当天每场比赛并说明理由。开赛后不能再改，赛后自动判分。":
    "Before the day's first tipoff, {n} large language models get the same facts (records, schedule strength and rest, efficiency over the last 10 games, playing style, players’ last five outings, on/off margins, records in their absence, projected starters, injuries, head-to-head results and available tracked matchups) and each predicts the games independently without web search, explaining its picks. Picks are locked at tipoff and graded after the final.",
  "还没有打完的比赛可以判分。": "No picked game has finished yet.", "排行榜": "Leaderboard", "时间范围": "Time range", "本赛季": "This season",
  "弃权 {n}": "{n} abstained", "弃权": "Abstained",
  "斜体是对照线。Brier 越低越好，总猜 50% 是 0.250；弃权算猜错、按 50% 计 Brier。对照线只算这些模型预测过的比赛。":
    "Italic rows are benchmarks. Lower Brier is better; always guessing 50% scores 0.250. An abstention counts as a miss and as 50% in the Brier score. Benchmarks cover only the games the models picked.",
  "近几天 API 花费：": "API spend, recent days: ", "最近的比赛": "Recent games", "{c} / {n} 个模型猜对": "{c} of {n} models right",
  "（{n} 个模型的主队胜率平均）": "(average home win probability of {n} models)", "模型的理由是英文原话。": "Reasons are the models' own words.",
  // game page sections
  "球队对比": "Team comparison", "最强球员": "Best players", "进攻效率": "Offensive rating", "防守效率": "Defensive rating",
  "场均得分": "Points per game", "场均失分": "Points allowed per game", "合计 {v} 分": "Total {v} pts", "另有 {n} 对影响较小": "{n} more pairs with a smaller effect",
  // hot zones of a player page
  "投篮与防守热区": "Shooting & defense zones", "冷": "Cold", "热": "Hot",
  "和联盟在同一位置的平均命中率比；出手少的地方颜色更淡。": "Compared with the league's percentage from the same spot. Paler where there are few shots.",
  "进攻：红色是他的热区": "Offense: red means hot", "防守：蓝色是他防得好的距离": "Defense: blue means lockdown",
  "全部数字和说明": "All numbers and how they are counted", "他的出手": "His shots", "对手在他面前的出手": "Shots against him",
  "防守只算他是最近防守人的出手，NBA 只公布距离，不分左右。对手三分进不进有很大运气成分。数据来自 NBA 官网，每天更新。":
    "Defense counts only shots with him as the closest defender. The NBA publishes their distance, not the side of the court. Whether opponents' threes go in is largely luck. From NBA.com, updated daily.",
  "{zone}：{att} 投 {made} 中，命中率 {pct}，联盟平均 {league}。": "{zone}: {made} of {att}, {pct}. League average {league}.",
  "{zone}：对手 {att} 投 {made} 中，命中率 {pct}，联盟平均 {league}。": "{zone}: opponents made {made} of {att}, {pct}. League average {league}.",
  "每个区域都接近联盟平均。": "Close to the league average everywhere.",
  "最热：{zone} {pct}（联盟 {league}）。": "Hottest: {zone}, {pct} (league {league}). ", "最冷：{zone} {pct}（联盟 {league}）。": "Coldest: {zone}, {pct} (league {league}).",
  "防得最好：{zone}，对手 {pct}（联盟 {league}）。": "Best: {zone}, opponents shoot {pct} (league {league}). ", "最吃力：{zone}，对手 {pct}（联盟 {league}）。": "Weakest: {zone}, {pct} (league {league}).",
  "投中/出手": "Made/att.", "投篮命中率": "FG%", "联盟": "League", "占比": "Share",
  "篮下": "At the rim", "油漆区": "Paint", "左侧底线中投": "Left baseline mid-range", "左侧 45° 中投": "Left wing mid-range", "正面中投": "Straight-on mid-range",
  "右侧 45° 中投": "Right wing mid-range", "右侧底线中投": "Right baseline mid-range", "左侧底角三分": "Left corner three", "左侧 45° 三分": "Left wing three",
  "弧顶三分": "Top of the arc three", "右侧 45° 三分": "Right wing three", "右侧底角三分": "Right corner three",
  "篮下 6 英尺内": "Inside 6 ft", "6–10 英尺": "6–10 ft", "10 英尺到三分线": "10 ft to the arc", "三分线外": "Beyond the arc",
  // shell
  "昨天到后天的比赛，标出预测会赢的一方和胜率。点进去看两队对比。": "Games from yesterday through the day after tomorrow, with the predicted winner and win probability. Open one for the side-by-side.",
  "昨天": "Yesterday", "进行中": "In progress",
  "这一天没有比赛。": "No games on this day.", "已结束": "Final", "今天": "Today", "阵容": "Roster", "预测": "Prediction", "预计分差": "Expected margin", "主队 {pct}%": "Home {pct}%",
  "主力克制（两队各前 5 名可出战球员）": "Key-player matchup (each team's top 5 available players)",
  "合计（主队减客队）": "Total (home minus away)", "主力球员": "Key players", "阵容评分差（按当天能出战的球员）": "Roster rating gap (players able to play that day)",
  "基准对比": "Benchmarks", "同样这些比赛：永远选主队，或选赛前战绩排名更靠前的球队（胜率相同选主队）。": "Same games: always pick the home team, or pick the team ranked higher in the standings going in (home team on equal win%).",
  "猜法": "Method","预测模型": "Model", "基准 2：选排名更高的球队": "Benchmark 2: higher-ranked team", "基准 1：永远选主队": "Benchmark 1: always home",
  "预测战绩": "Prediction Record", "每小时用最新伤病名单更新比赛预测，开赛即锁定，打完后对照比分。": "Predictions are updated every hour with the latest injury report, locked at tipoff, then checked against the final scores.",
  "还没有打完的预测。": "No predicted games have finished yet.", "命中率": "Hit rate", "近 7 天": "Last 7 days", "{c} / {n} 场": "{c} / {n} games",
  "越低越好；总猜 50% 是 0.250": "Lower is better; always guessing 50% scores 0.250", "胜率校准": "Calibration",
  "把预测会赢的一方按胜率分档，看实际赢了多少。实际赢的比例应落在该档范围内。": "Predicted winners grouped by win probability, with how often they really won. The share should fall inside that bucket's range.",
  "预测胜率": "Predicted", "场数": "Games", "平均预测": "Avg. predicted", "实际赢": "Actually won", "{c} / {n} 场命中": "{c} of {n} right",
  "预测市场": "Prediction market", "开赛": "Tipoff", "预测市场胜率走势": "Prediction market win probability over time",
  "开赛前的市场胜率": "Market win probability at tipoff", "市场当前胜率": "Market win probability now",
  "Hoopedia {dir}市场 {pts} 个百分点": "Hoopedia: {pts} pp {dir} the market", "低于": "below", "高于": "above",
  "来自 Polymarket，成交价即胜率。不参与 Hoopedia 的预测，AI 模型也看不到。": "From Polymarket, where the share price is the win probability. Hoopedia's prediction does not use it, and the AI models never see it.",
  "线是主队胜率，红色虚线是 Hoopedia。": "The line is the home team's chance, the red dashed line Hoopedia's.",
  "实时比分": "Live score", "总分": "Total", "赛程": "Schedule",
  "更多信息": "More info", "轮换缺阵": "Rotation players out",
  "轮换 = 能出战球员中出场时间最多的 9 人，按出场时间加权；伤停球员已剔除。": "Rotation = the 9 available players with the most minutes, weighted by minutes; injured players are left out.",
  "轮换平均身高（cm）": "Rotation avg. height (cm)", "轮换平均年龄": "Rotation avg. age",
  "本场场地表现（客队客场 / 主队主场，每 100 回合，本场之前）": "Venue form for this game (away team on the road / home team at home, per 100 possessions, before this game)",
  "百回合得分": "Points scored per 100", "百回合失分": "Points allowed per 100", "净效率": "Net rating", "节奏（回合 / 场）": "Pace (possessions / game)", "样本场数": "Games in sample",
  "战绩": "Record", "场数还少，数字波动大，仅供参考。": "Few games so far: the numbers swing a lot, read with care.", "客场 / 主场战绩": "Road / home record", "近 10 场": "Last 10", "连胜 / 连败": "Streak",
  "背靠背{who}": "Back-to-back{who}", "昨天也打了": " played yesterday",
  "高原主场（丹佛、犹他）": "Altitude (Denver, Utah)",
  "其中伤病影响": "of which injuries", "预测时的伤病报告": "Injury report at prediction time", "近期状态（最近 20 场平均分差）": "Recent form (average margin, last 20 games)", "球队评分（按对手和主客场修正的战绩）": "Team rating (results adjusted for opponent and venue)",
  "单队合计超过上限 ±{cap} 分，按上限计。": "A team's total is over the ±{cap} point limit and counts at the limit.",
  "进攻搭配": "offence pairing", "防守搭配": "defence pairing", "回合": "poss.", "分": "pts",
  "首页": "Home", "定位实验室": "Role Lab", "球员名册": "Player Roster", "比赛预测": "Prediction",
  "日间版": "Day edition", "夜间版": "Night edition", "主导航": "Main navigation",
  "走错片场了": "Wrong set", "这一页不存在。回首页看看其他球员吧。": "This page doesn't exist. Head home and look at the other players.",
  "选两支球队，看胜率和分差。球员影响力模型完成后上线。": "Pick two teams and see the win probability and margin. Launches once the player impact model is ready.",
  "把球员拖到另一队，看强度和适配度怎么变。比赛预测上线后接着做。": "Drag a player to another team and see how strength and fit change. Comes after the game predictor.",
  "先去定位实验室": "Visit the Role Lab",
  // home
  "Hoopedia 用 2015-16 赛季以来的逐回合数据、追踪数据和战术类型，把每个人的打法拆成几种纯粹原型，再把最突出的那几项变成超能力。所有数字都能追到来源。":
    "Hoopedia breaks every player's game into a few pure archetypes using play-by-play, tracking and play-type data since 2015-16, then turns their most extreme traits into superpowers. Every number traces back to its source.",
  "找一位球员：Kawhi Leonard": "Find a player: Kawhi Leonard", "搜索球员": "Search players", "搜索": "Search",
  "7 种进攻原型、4 种防守原型，看每名球员是哪几种的混合。": "7 offensive and 4 defensive archetypes. See which mix makes up each player.",
  "每名球员一张卡：超能力、战力数值、风格构成。": "One card per player: superpowers, power stats and style mix.",
  "查看赛前胜率、AI 模型预测和历史战绩。": "Explore win probabilities, AI picks and prediction records.",
  "得分火力最猛的球员": "Top scorers", "（{season} · 每 36 分钟得分）": "({season} · points per 36)",
  "名人堂": "Hall of Fame", "冠军": "Titles", "全明星": "All-Star", "（荣誉与能力 · 生涯总评）": "(honors and ability · career rating)", "生涯最强球员": "Best players of all time", "（生涯总评）": "(career rating)", "赛季最佳球员": "Best players of the season", "（{season} · 总评）": "({season} · overall rating)",
  "赛季最佳进攻球员": "Best offensive players", "（{season} · 进攻评分）": "({season} · offense rating)",
  "赛季最佳防守球员": "Best defensive players", "（{season} · 防守评分）": "({season} · defense rating)",
  // injuries and recent games
  "助威": "Hype",
  "战术": "Tactics", "球员内容": "Player sections", "概览": "Overview", "能力": "Ability", "比赛": "Games", "明天": "Tomorrow", "看预测": "Prediction",
  "本季 {n} 场，场均": "{n} games this season, averaging", "{season} 赛季 {n} 场，场均": "{n} games in {season}, averaging",
  "{n} 分": "{n} points", "。": ". ", "{what}全联盟最高。": "{what}: first in the league. ",
  "{what}超过全联盟 {p}% 的球员。": "{what}: better than {p}% of the league. ",
  "每 36 分钟{what}": "{what} per 36", "最近 {n} 场场均": "Last {n} games:", "，球队 {w} 胜 {l} 负。": " a game, team {w}-{l}.",
  "近 {n} 场得分": "Points, last {n} games", "柱高是得分；黄色赢球，灰色输球。": "Bar height is points. Yellow: won, grey: lost.",
  "真实命中%": "TS%", "还没有比赛记录。": "No games on record yet.",
  "点太快了，歇一会儿再来。": "Too fast, give it a moment.",
  "预计 {date} 前后复出": "Expected back around {date}",
  "NBA 官方伤病报告：{date} 主场对{opp}": "NBA official injury report: {date} vs {opp}",
  "NBA 官方伤病报告：{date} 客场对{opp}": "NBA official injury report: {date} at {opp}",
  "来源：NBA 官方伤病报告（{date} 主场对{opp}），{time} 发布。": "Source: NBA official injury report ({date} vs {opp}), published {time}.",
  "来源：NBA 官方伤病报告（{date} 客场对{opp}），{time} 发布。": "Source: NBA official injury report ({date} at {opp}), published {time}.",
  "说明文字来自 ESPN。": " Comment: ESPN.",
  "来源 ESPN，{date} 更新。": "Source: ESPN, updated {date}.", "近期比赛": "Recent games", "日期": "Date", "对手": "Opponent",
  "比分": "Score", "投篮": "FG", "三分": "3PT", "胜": "W", "负": "L", "未出场": "Did not play",
  "每天自动更新，来源 ESPN；只含最近同步到的比赛。": "Updated daily from ESPN; only games synced so far.",
  // rankings
  "排名": "Rankings", "{season} 赛季东西部排名和球员数据排行。": "{season} conference standings and player stat leaders.",
  "东部": "Eastern Conference", "西部": "Western Conference", "胜率": "PCT", "胜场差": "GB", "近10场": "L10", "连续": "Streak",
  "球员排名": "Player rankings", "姓名": "Player", "攻 / 守": "OFF / DEF",
  "三分命中": "3PM",
  "{season} 赛季常规赛；命中数要达到球队每场平均的门槛才入榜。": "{season} regular season; shooters need a minimum number of makes per team game.",
  "{season} 赛季常规赛场均数据；至少打了球队 70% 的比赛（{n} 场）。": "{season} regular-season per-game averages; at least 70% of the team's games ({n}).",
  "这个赛季还没有这项数据。": "No data for this stat in this season yet.",
  "联盟最佳战绩": "League-best record", "本区第一": "Conference #1 seed", "分区冠军": "Division champion", "晋级季后赛": "Playoffs",
  "晋级季后赛（经附加赛）": "Playoffs (via play-in)", "晋级附加赛": "Play-in", "无缘季后赛": "Missed playoffs",
  "赛季刚开始，评分是本赛季与上赛季的合成值；上场不满 60 分钟的球员不参与。": "Early in the season: ratings blend this season with last, and players under 60 minutes are left out.",
  "{season} 赛季满 500 分钟的球员，按评分排序。": "Players with 500+ minutes in {season}, sorted by rating.",
  "每天自动更新，来源 ESPN，{date} 更新。": "Updated daily from ESPN, last on {date}.",
  // honors
  "荣誉": "Honors", "球队荣誉": "Team honors", "总冠军": "Championships", "联盟冠军": "Conference titles", "退役球衣": "Retired numbers",
  "名人堂球员": "Hall of Famers", "{k} 阵 ×{n}": "Team {k} ×{n}",
  "来源 stats.nba.com；赛季以 {ex} 这样的简写显示。": "Source: stats.nba.com; seasons shown as {ex}.", "来源 stats.nba.com。": "Source: stats.nba.com.",
  // roster
  "{season} 赛季的全部球员。搜名字或球队，按进攻、防守风格筛选。": "Every player of the {season} season. Search by name or team, filter by offensive or defensive style.",
  "Stephen Curry、DEN……": "Stephen Curry, DEN…", "搜索球员或球队": "Search players or teams", "排序": "Sort",
  "上场分钟": "Minutes", "得分 / 36": "Points / 36", "真实命中率": "True shooting", "使用率": "Usage",
  "包括不满 500 分钟的球员": "Include players under 500 minutes", "全部": "All", "{n} 名球员": "{n} players",
  "再看 {n} 位": "Show {n} more",
  // roles lab
  "每名球员的打法是几种「纯粹原型」的混合。先选进攻或防守，再点一个原型，看谁最接近它。":
    "Every player's game is a mix of a few pure archetypes. Pick offense or defense, then an archetype, and see who comes closest.",
  "数据：{season} 常规赛，满 500 分钟的球员。": "Data: {season} regular season, players with 500+ minutes.",
  "进攻或防守": "Offense or defense", "进攻": "Offense", "防守": "Defense",
  "聚类视图": "Cluster view",
  "坐标轴是由全部打法特征合成的综合指数，方向选的是让原型分得最开。3D 可以拖动旋转，点一个点打开他的球员档案。":
    "The axes are composite indices built from every style feature, oriented so the archetypes separate as much as possible. Drag to rotate the 3D view; click a dot to open that player's page.",
  "最接近「{name}」的球员": "Closest to {name}", "没有球员在这个原型上占比超过 40%。": "No player is more than 40% this archetype.",
  "风格地图": "Style map", "点的颜色是主原型，越淡越混合。两条轴没有含义，只看远近。":
    "Dot colour is the main archetype; paler means more mixed. The axes have no meaning, only distance does.",
  "原型画像": "Archetype profiles", "原型是最极端的纯粹打法，所以数值比大类更夸张。单位是相对联盟平均的标准差。":
    "Archetypes are the most extreme pure styles, so their values are bolder than the families'. Units are standard deviations from the league average.",
  "坐标轴": "Axes", "可解释指数": "Readable indices", "分得最开": "Most separated", "维度": "Dimensions",
  "只看核心成员（主风格占比 ≥ 50%）": "Core members only (main style ≥ 50%)", "横轴": "X axis", "纵轴": "Y axis", "纵深": "Depth",
  "重置视角": "Reset view", "高：{high}；低：{low}": "High: {high}; low: {low}", "风格构成": "Style mix", "大类": "Family",
  "低于平均 −2σ": "Below average −2σ", "高于平均 +2σ": "Above average +2σ", "大类 · {name}": "Family · {name}",
  "{sigma}，高于联盟平均": "{sigma}, above league average", "{sigma}，低于联盟平均": "{sigma}, below league average",
  // player page
  "← 球员名册": "← Player Roster", "{season} 赛季 · {family}": "{season} season · {family}", "未分类": "Unclassified",
  "{n} 场": "{n} games", "{n} 分钟": "{n} min",
  "样本不足：上场不满 500 分钟，定位和超能力只是投影出来的参考，可信度低。":
    "Small sample: under 500 minutes, so roles and powers are projections with low confidence.",
  "超能力": "Superpowers", "没有哪项打法高出联盟平均 1 个标准差以上：一个均衡型选手。":
    "No trait is more than one standard deviation above the league average: a balanced player.",
  "战力数值": "Power stats", "超过 {p} 的球员": "Better than {p} of players",
  "比较对象：本赛季满 500 分钟的球员。计数类按每 36 分钟换算。": "Compared with this season's players with 500+ minutes. Counts are per 36 minutes.",
  "{side}风格": "{side} style", "大类：{name}": "Family: {name}", "风格最像的球员（同大类）": "Most similar players (same family)",
  "更多数据": "More stats", "指标": "Stat", "数值": "Value",
  "助攻 / 36": "Assists / 36", "篮板 / 36": "Rebounds / 36",
  // seasons and careers
  "赛季": "Season", "球队": "Team", "全部球队": "All teams", "{season}（进行中）": "{season} (in progress)",
  "本赛季刚开始，还没有球员满 500 分钟：下面列出全部球员，定位和超能力都是低置信度的参考。":
    "The season has just started and nobody has 500 minutes yet: every player is listed, and roles and powers are low-confidence.",
  "比较对象：{season} 赛季满 500 分钟的球员。计数类按每 36 分钟换算。": "Compared with {season} players with 500+ minutes. Counts are per 36 minutes.",
  "生涯数据": "Career stats", "常规赛": "Regular season", "季后赛": "Playoffs", "年龄": "Age", "场次": "GP", "首发": "GS",
  "分钟": "MIN", "得分": "PTS", "篮板": "REB", "助攻": "AST", "抢断": "STL", "盖帽": "BLK", "失误": "TOV",
  "投篮%": "FG%", "三分%": "3P%", "罚球%": "FT%", "生涯": "Career", "场均数据；交易赛季显示合并数据。": "Per game; traded seasons show the combined line.",
  "没有季后赛记录。": "No playoff appearances.", "生涯数据还没采集到。": "Career stats haven't been collected yet.",
  "{first} 至 {last}": "{first} to {last}",
  // ratings
  "能力值": "Rating", "{season} 综合评分": "{season} OVR", "这个赛季还没有评分。": "No rating for this season yet.",
  "巅峰评分": "Peak", "三季平均": "3-season avg", "生涯评分": "Career", "{n} 个赛季，其中 {q} 季满 500 分钟": "{n} seasons, {q} with 500+ minutes",
  "进攻评分 {v}（见「进攻」页）": "Offense rating {v} (see the Offense tab)", "防守评分 {v}（见「防守」页）": "Defense rating {v} (see the Defense tab)", "综合贡献": "Contribution", "PIE {v}：他占场上所有统计事件的份额": "PIE {v}: his share of all box-score events in his games",
  "得分效率与量": "Scoring volume and efficiency", "使用率 {usg}，真实命中率 {ts}（联盟 {lg}）": "Usage {usg}, true shooting {ts} (league {lg})",
  "在场表现": "On-court", "他在场时球队每 100 回合净胜 {net} 分": "Team net {net} points per 100 possessions with him on the floor",
  "样本权重 {w}（{min} 分钟）：样本越少，评分越向替补水平靠拢。": "Sample weight {w} ({min} min): the smaller the sample, the closer to replacement level.",
  "本赛季还早，按 {s} 赛季的标准换算。": "It's early in the season, so the scale comes from {s}.",
  "各赛季评分": "Rating by season",
  "评分是怎么算的？": "How is the rating built?",
  "每个赛季用联盟官方的全员数据，先算进攻评分和防守评分（各自的组成见对应页），再和综合贡献（PIE，占场上统计事件的份额，其中也含犯规和失误）合成综合评分。在场数据会同时进入进攻和防守两边，在综合评分里合计约占 20%。":
    "Each season, from the league's full player tables, we first build the offense and defense ratings (their parts are on their own tabs), then combine them with contribution (PIE, his share of box-score events, which also carries fouls and turnovers) into the overall rating. On-court results enter through both sides, about 20% of the overall rating in all.",
  "每项都和同赛季满 500 分钟的球员比，换成标准差（σ），按 50% 进攻 / 30% 防守 / 20% 综合贡献加权合成。": "Each is compared with that season's 500+ minute players, turned into standard deviations (σ) and combined 50% offense / 30% defense / 20% contribution.",
  "按上场时间做收缩：分钟越少，越向替补水平靠拢，避免几场比赛就打出 95 分。": "Shrunk by minutes: the fewer minutes, the closer to replacement level, so a few games can't produce a 95.",
  "换算成 2K 式分数：77 + 6.5 × σ，范围 40–99。联盟中位数约 75，前 10% 约 82 以上，最顶尖接近 99。": "Scaled 2K-style: 77 + 6.5 × σ, from 40 to 99. The league median is about 75, the top 10% about 82+, the very best near 99.",
  "巅峰评分 = 生涯中连续三个满 500 分钟赛季的最高平均；生涯评分 = 70% 巅峰 + 30% 各赛季按分钟加权的平均。": "Peak = the best average over three 500+ minute seasons in a row; career = 70% peak + 30% the minutes-weighted average over all seasons.",
  "这是第一版（只用 box score）。它偏爱篮板多、出手效率高的内线；之后会换成考虑队友和对手的影响力模型（RAPM）。每个赛季都在当季内排名，所以不同年代可以直接比较。":
    "This is version 1, box score only. It favours rebounding, efficient bigs; it will move to the impact model (RAPM), which accounts for teammates and opponents. Each season is ranked within itself, so eras compare directly.",
  "综合评分": "OVR",
  // site
  "Hoopedia 是独立的球迷数据项目，与 NBA 及各球队没有关联。数据来自 stats.nba.com。":
    "Hoopedia is an independent fan project, not affiliated with the NBA or its teams. Data from stats.nba.com.",
  "{name} {season} 赛季数据、能力值与打法": "{name} {season} stats, rating and play style",
  "生涯视图：每名球员各赛季的打法按上场分钟加权平均，至少有一季满 500 分钟才算核心样本。":
    "Career view: each player's seasons averaged by minutes played; a player counts as a core sample with at least one 500-minute season.",
  "本赛季刚开始，还没有球员满 500 分钟：下面显示全部球员，位置和定位都是低置信度的参考。":
    "The season has just started and nobody has 500 minutes yet: everyone is shown, and positions and roles are low-confidence.",
  // teams
  "整体检验显示进攻体系和防守体系之间存在克制关系（p = {p}）；单格要看 ● 标记和误差，别过度解读。": "The overall test finds matchup structure between offensive and defensive systems (p = {p}); read single cells by their ● mark and error, and do not over-read them.",
  "结论：没有发现可靠的克制关系。{n} 场比赛里，各格的差别最多 {max} 分 / 场，和随机波动无法区分（整体检验 p = {p}）；风格对风格的优劣，远不如球队本身的强弱重要。": "Finding: no reliable matchup effect. Across {n} games no cell differs by more than {max} points per game, which cannot be told apart from chance (overall test p = {p}); style-on-style edges matter far less than how strong the teams are.",
  "{style} 进攻面对不同防守：每场得分比预期多 / 少": "{style} offence against each defence: points per game above / below expectation",
  "{tag} 面对不同进攻：对手得分比预期多 / 少（负 = 防守占优）": "{tag} against each offence: opponent points above / below expectation (negative = the defence has the edge)",
  "进攻角色搭配": "Offensive role pairings", "防守角色搭配": "Defensive role pairings", "进攻原型": "Offence archetype", "防守原型": "Defence archetype", "误差 ±{se}": "Error ±{se}",
  "两类进攻球员同时在场时，球队每 100 回合的进攻效率比「两人各自水平」预测的多（红）或少（蓝）几分。对角线是两个同类球员搭配。":
    "Points per 100 possessions a team's offence scores above (red) or below (blue) what the two players' own levels predict while these two kinds of offensive player share the floor. The diagonal is two players of the same kind.",
  "两类防守球员同时在场时，球队每 100 回合的防守效率（少丢分为好）比「两人各自水平」预测的好（红）或差（蓝）几分。对角线是两个同类球员搭配。":
    "Points per 100 possessions a team's defence saves (red) or concedes (blue) compared with what the two players' own levels predict while these two kinds of defender share the floor. The diagonal is two players of the same kind.",
  "● 表示效应超过 2 个标准误（按球队赛季重抽样）。基于 {n} 对队友组合、{poss} 个回合，各赛季 {from}–{to}。":
    "● marks an effect beyond 2 standard errors (resampling team-seasons). Based on {n} teammate pairs and {poss} possessions, seasons {from}–{to}.",
  "读法：效应很小，在没见过的球员对上加入它只让预测误差减少 {gain}%，所以这是倾向的描述，不能用来预测。":
    "How to read it: the effects are small, and adding them cuts held-out prediction error by only {gain}%, so this describes tendencies and cannot be used to predict.",
  "球员类型克制关系": "Player-type matchups",
  "每格是这类进攻球员面对这类防守球员时，每 100 个回合比「两人各自水平」预测的多（红）或少（蓝）几分，已剔除球员自身水平。数据是追踪数据里的对位回合（平均每 100 回合 {ppp} 分）。":
    "Each cell is how many points per 100 matchup possessions this kind of offensive player scores above (red) or below (blue) what the two players' own levels predict. Player talent is removed. Possessions come from tracked matchup data (average {ppp} points per 100).",
  "{n} 个赛季平均": "Average of {n} seasons", "进攻原型 ↓ / 防守原型 →": "Offence archetype ↓ / defence archetype →",
  "各赛季之间的标准差 ±{sd}": "Spread across seasons ±{sd}",
  "基于 {n} 个球员对位组合、{poss} 个回合。": "Based on {n} player pairs and {poss} possessions.", "整体检验 p = {p}。": "Overall test p = {p}.",
  "各赛季的表格之间平均相关 r = {r}，说明格局很稳定。": "The tables of different seasons correlate at r = {r} on average: the pattern is stable.",
  "读法：这是「谁守谁」的描述，不是因果上的克制。教练会让护框的人去守对方内线，数值会混有这种安排。我们用 9 个赛季回测过：把它加进球队强弱之上，并不能更好地预测比赛胜负，所以没有用在预测里。":
    "How to read it: this describes who guards whom, not a causal counter. Coaches send rim protectors to the other team's bigs, and the numbers carry that assignment. We backtested it over 9 seasons: added on top of team strength it does not predict game results better, so it is not used in predictions.",
  "进攻体系 ↓ / 防守体系 →": "Offence system ↓ / defence system →",
  "只有 {n} 支球队属于这个体系，结果更像这几支球队自己的特点。": "Only {n} team-seasons belong to this system, so the result reflects those teams' own habits.",
  "原始 {raw} 分，误差 ±{se}，{n} 场": "raw {raw} pts, ±{se}, {n} games",
  "每格是这类进攻在这类防守面前，每场比分比「两队自身水平」预测的多（红）或少（蓝）几分；已剔除球队强弱（球员水平、教练、节奏）和主场。● 表示效应超过 2 个标准误；数值已向 0 收缩，噪声大的格子收得更多。": "Each cell: points per game this kind of offence scores against this kind of defence above (red) or below (blue) what the two teams' own levels predict. Team strength (player talent, coaching, pace) and home court are removed. ● = effect beyond 2 standard errors; values are shrunk toward 0, more so where the data are noisy.",
  "基于 {seasons} 共 {n} 场常规赛；整体检验 p = {p}": "Based on {n} regular-season games in {seasons}; overall test p = {p}",
  "；前后两个赛季的格子相关 r = {r}": "; first vs last season cell correlation r = {r}",
  "；真实效应的标准差约 {tau} 分 / 场。": "; the true effects have an sd of about {tau} points per game.",
  "克制关系": "Matchups",
  "联盟第 {n}": "League rank {n}",
  "每百回合得分": "Points scored / 100",
  "节奏": "Pace",
  "相对当季联盟的特点（σ；黑色竖线是同体系球队的平均；# 是联盟排名）": "Traits vs that season's league (σ; the black tick is the average of teams in the same system; # is league rank)",
  "只看最突出的 8 项": "Show the 8 standout traits",
  "展开全部特征": "Show all traits",
  "这个赛季没有球队层面的打法数据。": "No team-level play data for this season.",
  "同体系的球队": "Teams in the same system",
  "轮换里哪一类防守球员最多：比联盟平均更突出的那一类决定了标签。": "Which kind of defender the rotation leans on most: the type that stands out most from the league average sets the label.",
  "每百回合失分": "Points allowed / 100",
  "轮换的防守构成（按分钟加权；黑色竖线是联盟平均；# 是联盟排名）": "Rotation's defensive makeup (minutes-weighted; the black tick is the league average; # is league rank)",
  "均值 {n}%": "avg {n}%",
  "同防守体系的球队": "Teams with the same defensive system",
  "联盟对比：进攻评分 × 防守评分": "League view: offense rating × defense rating",
  "每个点是一支球队，越靠右上两端越强；颜色是进攻体系，80 分是联盟平均。点击球队进入它的页面。": "Each dot is a team; the further up and right, the stronger on both ends. Colour is the offensive system; 80 is the league average. Click a team to open its page.",
  "体系分析": "System analysis",
  "伤停超过一个月：不计入球队的评分和阵容构成。": "Out for over a month: left out of the team's rating and rotation.",
  "球队评分里按 {pct}% 计算。": "Counts {pct}% toward the team rating.",
  "球队评分和阵容构成会考虑伤病：伤停超过一个月的球员（{names}）不计入，较短的缺阵按出战比例折算。": "Team ratings and rotation account for injuries: players out for over a month ({names}) are left out, shorter absences are discounted.",
  "、": ", ",
  "无": "none",
  "复出时间未定": "Return date not set",
  "主": "H",
  "客": "A",
  "没有这支球队": "No such team",
  "{team} {season} 阵容、评分与赛程": "{team} {season}: roster, ratings and schedule",
  "球员阵容与数据": "Roster and stats",
  "本赛季为这支球队打过球的球员，按上场时间排序；场均数据是他在这支球队的常规赛场均。": "Everyone who played for this team this season, by minutes; per-game numbers are his regular-season averages with the team.",
  "已离队": "Traded away",
  "打法": "Style",
  "未来赛程": "Upcoming games",
  "已打比赛": "Played games",
  "还没有打过比赛。": "No games played yet.",
  "← 全部球队体系": "← All team systems",
  "主场": "Home",
  "客场": "Away",
  "进攻体系": "Offensive system", "球队体系": "Team Systems", "防守体系": "Defensive system", "4 种防守体系的特征": "What defines the 4 defensive systems",
  "每格是这一类防守球员的平均值，单位是相对联盟球员的标准差（σ）：红色高于联盟，蓝色低于联盟。球队的防守体系由轮换球员的这些类型按分钟加权得出。点列名筛选球队。":
    "Each cell is the average of players of this defensive type, in standard deviations (σ) from the league's players: red is above the league, blue below. A team's defensive system comes from its rotation's types weighted by minutes. Click a column to filter teams.",
  "体型": "Build", "护框与篮板": "Rim and rebounding", "抢断与活动量": "Steals and activity", "防守的战术类型占比": "Share of play types defended",
  "防守体系看的是球队的轮换更依赖哪一种防守方式。每名球员的防守特征（抢断、干扰、护框次数、封盖、造犯规、对位三分和近筐出手占比、防守速度等）先归成 4 种防守原型，每人是这几种原型的混合。":
    "A team's defensive system is the kind of defense its rotation leans on most. Each player's defensive traits (steals, deflections, rim contests, blocks, charges drawn, share of threes and rim shots defended, defensive speed) are grouped into 4 defensive archetypes, and every player is a mix of them.",
  "球队的防守构成是轮换 9 人的防守原型按分钟加权，再和当季联盟比；标签取这支球队比联盟平均更突出的那一种。它是「最偏向」，不是球队唯一的防守方式，也不是聚类分出来的派系。":
    "A team's defensive makeup is its 9-man rotation's defensive archetypes weighted by minutes and compared with that season's league; the label is the one the team stands out on most. It means \"leans most toward\", not the team's only way to defend, and it is not a cluster.",
  "轮换里护框、封盖多，保护内线。": "Lots of rim protection and blocks in the rotation; protects the paint.",
  "抢断、干扰多，靠主动出击制造失误。": "Lots of steals and deflections; forces turnovers by attacking.",
  "防外线投手，封盖三分出手。": "Guards shooters on the perimeter and contests threes.",
  "防守速度快、对位多，常被对手针对。": "Fast on defense and chases a lot; opponents often target them.",
  "球队评分里的「防守」一半来自轮换球员的防守评分，一半来自球队实际的每百回合失分。": "The defense rating is half the rotation's defensive ratings and half the team's actual points allowed per 100 possessions.",
  "总评": "Overall", "分区": "Division", "战绩排名": "Standings",
  "大西洋": "Atlantic", "中部": "Central", "东南": "Southeast", "西北": "Northwest", "太平洋": "Pacific", "西南": "Southwest",
  "{season} 赛季每支球队怎么打：进攻体系、球队评分和主力轮换。": "How every team plays in {season}: offensive system, team ratings and rotation.",
  "进攻特点（相对当季联盟）": "Offensive traits (vs league that season)", "球员构成": "Player makeup",
  "5 种进攻体系的特征": "What defines the 5 offensive systems", "特征": "Feature",
  "战术类型占比": "Play-type mix", "传球与触球": "Passing and touches", "出手与节奏": "Shots and pace",
  "每格是这一类球队的平均值，单位是相对当季联盟的标准差（σ）：红色高于联盟，蓝色低于联盟。点列名筛选球队。":
    "Each cell is the style's average, in standard deviations from that season's league (σ): red is above the league, blue below. Click a column name to filter teams.",
  "大量弧顶三分和急停跳投，持球单打多；禁区得分和空切少。": "Lots of above-the-break and pull-up threes and isolation; few paint points or cuts.",
  "空切、绕掩护和接球投篮多；传球多、持球时间短，大部分进球有助攻。": "Cuts, off-screen action and catch-and-shoot; many passes, short touches, most baskets assisted.",
  "进攻经由低位和肘区展开：背身、手递手和中距离多，三分少，节奏偏慢。": "Offense runs through the post and elbows: post-ups, handoffs and midrange, fewer threes, slower pace.",
  "突破多、节奏快，转换进攻和篮下出手多，外线配定点投篮；中距离和急停少。": "Drives and pace: transition and rim attempts with spot-up shooters; little midrange or pull-up shooting.",
  "挡拆持球为主，每次触球时间长、运球多，急停中投多；传球和接球投篮少。": "Ball-screen heavy: long touches, many dribbles and pull-up midrange; few passes or catch-and-shoot looks.",
  "进攻体系看的是球队怎么打：战术类型占比（挡拆、单打、空切、背身……）、传球和触球、突破、出手分布和节奏，都和当季联盟比，再用 2015-16 以来的全部球队聚成 5 类。打法是连续的，归类表示「最接近」，不是严格的派系。":
    "Offensive systems describe how a team plays: play-type mix (pick-and-roll, isolation, cuts, post-ups…), passing and touches, drives, shot locations and pace, each against that season's league, clustered into 5 systems using every team since 2015-16. Systems are a continuum; a label means closest to, not a strict camp.",
  "「球员构成」是轮换 9 人的打法原型按分钟加权。": "Player makeup is the rotation's 9 players' archetypes, weighted by minutes.", "轮换 OVR": "Rotation OVR",
  // offense / defense ratings
  "综合": "Overall", "进攻评分": "Offense rating",
  "赛季初过渡值：定位、超能力和评分按本赛季 {w} + {prior} 赛季 {pw} 合成，本赛季打得越多，占比越高。":
    "Early-season transition values: roles, superpowers and ratings blend this season {w} with {prior} {pw}; this season's share grows as he plays.",
  "近期波动调整": "Recent form",
  "近期火热": "Hot streak",
  "近期低迷": "Slump",
  "近 30 天": "Last 30 days",
  "调整后": "Adjusted",
  "近 30 天 {gp} 场 {min} 分钟；样本越多调整越大，最多约 ±5 分，差距不大时不调整。":
    "Last 30 days: {gp} games, {min} min. More minutes, bigger adjustment (at most about ±5 points); small gaps are ignored.",
  "过渡值 = {w} × 本赛季 {own} + {pw} × {prior} 赛季 {p}": "Transition value = {w} × this season {own} + {pw} × {prior} {p}",
  "进行中的赛季：本赛季权重 = 分钟 ÷（分钟 + 600），其余来自上赛季。约 5 场首发（170 分钟）时本赛季占 22%，600 分钟占一半，1800 分钟占 75%。新秀没有上赛季，样本少时向替补水平靠拢。":
    "Season in progress: this season's weight = minutes ÷ (minutes + 600), the rest comes from last season. About 5 starts (170 minutes) gives this season 22%, 600 minutes half, 1,800 minutes 75%. Rookies have no last season, so small samples lean toward bench level.",
  "赛季初过渡值：进攻体系和球队评分按场次把本赛季和上赛季合成（本赛季权重 = 场次 ÷（场次 + 20）），轮换和风格还会变化。":
    "Early-season transition values: offensive systems and team ratings blend this season with last by games played (this season's weight = games ÷ (games + 20)); rotations and styles will still shift.",
  "本赛季刚开始，还没有球员满 500 分钟：下面显示全部球员。定位是本赛季和上赛季的过渡值，图上的位置只用本赛季数据，可信度低。":
    "The season has just started and no one has 500 minutes yet, so every player is shown. Roles are transition values blending this season with last; map positions use this season only and are low confidence.",
  "数字的颜色是 2K 式卡牌等级：铜（70 以下）、银（70+）、金（80+）、紫晶（87+）、钻石（92+）、银河蛋白石（96+）。":
    "Number colours follow 2K-style card tiers: bronze (under 70), silver (70+), gold (80+), amethyst (87+), diamond (92+), galaxy opal (96+).", "防守评分": "Defense rating", "评分类型": "Rating type",
  "攻": "OFF", "守": "DEF", "组织": "Playmaking", "进攻篮板": "Offensive rebounding", "在场进攻": "On-court offense",
  "对位防守": "Contest defense", "造进攻犯规": "Charges drawn", "他防守的 {n} 次出手，对手命中率比平时 {v}": "Over the {n} shots he defended, opponents shot {v} vs their norm", "防守篮板": "Defensive rebounding", "在场防守": "On-court defense",
  "助攻率 {ast}，失误率 {tov}": "Assist rate {ast}, turnover ratio {tov}", "进攻篮板率 {v}": "Offensive rebound rate {v}",
  "防守篮板率 {v}": "Defensive rebound rate {v}", "每 36 分钟 {v} 次": "{v} per 36 minutes",
  "他在场时球队每 100 回合得 {on} 分（联盟 {lg}）": "With him on the floor the team scores {on} per 100 possessions (league {lg})",
  "他在场时球队每 100 回合失 {on} 分（联盟 {lg}）": "With him on the floor the team allows {on} per 100 possessions (league {lg})",
  "各赛季{k}评分": "{k} rating by season", "{k}巅峰 {p}，生涯 {c}": "{k} peak {p}, career {c}",
  "进攻评分：得分效率与量 45%、组织（助攻率减一半失误率）25%、进攻篮板 10%、在场进攻 20%。":
    "Offense rating: scoring efficiency and volume 45%, playmaking (assist rate minus half the turnover ratio) 25%, offensive rebounding 10%, on-court offense 20%.",
  "防守评分：抢断 20%、盖帽 15%、防守篮板 15%、在场防守 50%；2015-16 起加入对位防守，权重变为对位防守 25%、抢断 15%、盖帽 10%、防守篮板 10%、造进攻犯规 5%、在场防守 35%。对位防守是对手被他防守时的命中率比平时低多少（出手少的会向 0 收缩）。在场数据和他自己球队比（再加三成球队整体水平），所以防守好的球队不会把每个人都抬高。":
    "Defense rating: steals 20%, blocks 15%, defensive rebounding 15%, on-court defense 50%; from 2015-16 it adds contest defense, giving contest defense 25%, steals 15%, blocks 10%, defensive rebounding 10%, charges drawn 5%, on-court defense 35%. Contest defense is how much worse opponents shoot against him than they normally do (small samples are pulled toward 0). On-court numbers are compared with his own team (plus 30% of the team's overall level), so a great defensive team doesn't lift everyone on it.",
  "换算成 2K 式分数：77 + 6.5 × σ，范围 40–99。联盟中位数约 75，前 10% 约 82 以上，最顶尖接近 99。综合评分 = 50% 进攻 + 30% 防守 + 20% 综合贡献，再重新标准化。":
    "Converted to a 2K-style score: 77 + 6.5 × σ, range 40–99. The league median is about 75, the top 10% above about 82, the very best near 99. Overall = 50% offense + 30% defense + 20% contribution, standardized again.",
  "这是第一版（只用 box score）。它偏爱篮板多、出手效率高的内线；防守尤其难从 box score 看出来，换防、协防和限制投篮都看不到。之后会换成考虑队友和对手的影响力模型（RAPM）。每个赛季都在当季内排名，所以不同年代可以直接比较。":
    "This is version 1 (box score only). It favours efficient, rebounding bigs, and defense is especially hard to see in a box score: switching, help defense and shot deterrence don't show up. It will be replaced by an impact model (RAPM) that accounts for teammates and opponents. Every season is ranked within itself, so eras can be compared directly.",
  "球队评分": "Team rating", "每 100 回合得分 / 失分": "Points scored / allowed per 100 possessions",
  "得 {o} · 失 {d} / 百回合": "{o} for · {d} against / 100",
  "球队评分（综合、进攻、防守）一半来自轮换球员的评分（按分钟加权），一半来自球队实际的每百回合净胜分、得分和失分，各自在当季 30 队里排名，80 分是联盟平均。":
    "Team ratings (overall, offense, defense) are half the rotation's player ratings (minutes-weighted) and half the team's actual net rating, points scored and points allowed per 100 possessions, each ranked among that season's 30 teams; 80 is league average.",
  "主力轮换": "Main rotation", "{n} 支球队": "{n} teams",
  "本赛季刚开始，轮换和风格还会变化。": "The season has just started; rotations and styles will still change.",
  "交易过的球员算在他最后效力的球队。": "Traded players count for the team they finished with.",
  "挡拆持球手搭配顺下的篮下终结者，外线是跑动射手。": "A pick-and-roll ball handler with a rolling rim finisher, and movement shooters outside.",
  "进攻通过内线组织者展开：高位、低位传球和手递手，配挡拆和跑动射手。": "Offense runs through an interior hub: high- and low-post passing and handoffs, with pick-and-roll and movement shooters.",
  "突破和单打直冲篮筐，篮下终结多；定点射手和挡拆用得少。": "Drives and isolations attack the rim with lots of finishing; few spot-up shooters or pick-and-rolls.",
  "一到两名单打或挡拆的持球核心，周围摆满定点射手。": "One or two isolation or pick-and-roll creators surrounded by spot-up shooters.",
  "多名突破组织者冲击禁区，再分给底角和定点射手。": "Several drive-and-dish creators attack the paint and kick out to corner and spot-up shooters.",
  // comic pieces
  "{name} 的漫画形象": "{name} comic portrait", "{name}：漫画形象待绘制": "{name}: comic portrait not drawn yet", "漫画形象绘制中": "Portrait coming soon",
  "等级 {g}": "Grade {g}", "依据：{label} {value}，高于联盟平均 {z} 个标准差": "Based on: {label} {value}, {z} standard deviations above league average",
  "正在加载{what}……": "Loading {what}…", "数据": "data", "球员": "players", "名册": "roster", "定位模型": "role model", "球员档案": "player page",
  "出错了": "Something went wrong",
  "数据没能加载：{msg}。检查 API 服务（端口 8000）是否在运行，然后刷新。": "Couldn't load the data: {msg}. Check that the API server (port 8000) is running, then refresh.",
  "没有这名球员": "No such player",
};

/* Names that come from the data (role model, axes). Keys are the stored Chinese names. */
const NAMES_EN: Record<string, string> = {
  "单打得分手": "Iso Scorer", "突破组织": "Drive-and-Dish Creator", "定点射手": "Spot-up Shooter", "无球射手": "Movement Shooter",
  "内线组织者": "Interior Hub", "挡拆发起者": "Pick-and-Roll Engine", "篮下终结者": "Rim Finisher",
  "追防与被针对": "Chaser / Targeted", "外线防投手": "Perimeter Contester", "护框": "Rim Protector", "抢断干扰": "Disruptor",
  "内线": "Interior", "无球侧翼 / 射手": "Off-ball Wings / Shooters", "持球创造者": "Creators", "外线": "Perimeter",
  "挡拆顺下": "Pick-and-Roll Rim", "内线枢纽": "Interior Hub Offense", "冲击篮下": "Rim Attack", "持球核心 + 空间": "Star Creator + Spacing",
  "突破分球": "Drive and Kick", "外线单打": "Perimeter Iso", "跑动传切": "Motion Offense",
  "冲击转换": "Drive and Run", "持球挡拆": "Ball-screen Creator", "护框型防守": "Rim-protection defense", "侵略型防守": "Disruptive defense",
  "外线封堵型防守": "Perimeter-contest defense", "追防型防守": "Chase defense",
  "持球创造指数（低 = 接球投射）": "Creation index (low = catch-and-shoot)", "内线终结指数": "Interior finishing index",
  "低位组织指数": "Post hub index", "外线指数（低 = 护框）": "Perimeter index (low = rim protection)",
  "追防指数（低 = 挡拆大个）": "Chase index (low = pick-and-roll big)", "抢断干扰指数": "Disruption index",
};

/* Superpowers by feature code, mirroring ballstats/powers.py. */
export const POWERS_EN: Record<string, [string, string]> = {
  shot_long_mid: ["Midrange Domain", "Step into the midrange and every shot feels like a paused frame."],
  off_pt_Isolation: ["Iso Barrier", "Clear one side and one-on-one mode switches on."],
  drives_36: ["Gale Drive", "A first step so quick defenders only see an afterimage."],
  off_pt_PRBallHandler: ["Screen Puppeteer", "One screen is enough to pull a whole defense apart."],
  ast_pct: ["Court Vision", "Passing lanes light up in his eyes before they open."],
  uast_fgm_pct: ["Self Creator", "No feed needed: he makes his own looks."],
  pullup_fga_share: ["Pull-up Strike", "Stops on a dime mid-dribble and rises into the shot."],
  shot_deep3: ["Logo Sniper", "Even near half court he's in range."],
  off_pt_OffScreen: ["Phantom Runner", "Weaves through screen after screen and fires on the catch."],
  off_pt_Handoff: ["Handoff Chain", "Every handoff is a threat from three."],
  shot_corner3: ["Corner Sniper", "Park him in the corner and it's an automatic three-point threat."],
  cs_fga_share: ["Catch and Fire", "The ball is in the air the moment it reaches him."],
  off_pt_Spotup: ["Spot-up Cannon", "Stands still and still stretches the defense."],
  shot_rim: ["Paint Gravity", "Every shot happens at the rim."],
  off_pt_Cut: ["Ghost Cut", "Defender turns his head and he's already under the basket."],
  oreb_pct: ["Rebound Vacuum", "Missed shots always find their way to him."],
  off_pt_OffRebound: ["Second Chance", "Missed the first one? He puts in the second."],
  off_pt_Postup: ["Post Cannon", "One back-down and defenders give ground."],
  post_touch_share: ["Lord of the Post", "The low block is his throne."],
  elbow_touch_share: ["Elbow Command Tower", "Runs the whole team from the free-throw line extended."],
  off_pt_PRRollman: ["Rolling Express", "Sets the screen and charges the rim. Nobody stops the train."],
  screen_ast_36: ["Human Wall", "His screens are his teammates' open looks."],
  off_pt_Transition: ["Fast-break Flash", "One turnover and two seconds later it's a bucket."],
  fta_rate: ["Foul Magic", "The moment there's contact, the free-throw line is waiting."],
  blk_36: ["Swat Hand", "However high the release, he sends it back."],
  rim_dfga_36: ["No-fly Zone", "With him at the rim, nobody wants to take off."],
  contests_36: ["Everywhere at Once", "There's a hand in front of every shot."],
  deflections_36: ["Interceptor", "His fingertips are always in the passing lane."],
  stl_36: ["Master Thief", "Loosen the dribble for a second and the ball changes hands."],
  charges_36: ["Iron Body", "He stands his ground and the driver gets the offensive foul."],
  speed_def: ["Shadow Step", "However many screens you run, you can't shake him."],
  contest3_share: ["Three-point Lockdown", "A shooter raises the ball and he's already in his face."],
  dreb_pct: ["Backboard Keeper", "Second chances get confiscated."],
  def_pt_Isolation: ["Lockdown Smith", "Go at him one-on-one and you usually come away empty."],
};

interface LangCtx { lang: Lang; setLang: (l: Lang) => void; t: (zh: string, vars?: Record<string, string | number>) => string; name: (zh: string | null | undefined) => string }
const Ctx = createContext<LangCtx | null>(null);

function fill(s: string, vars?: Record<string, string | number>) {
  return vars ? s.replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? "")) : s;
}

export function LangProvider({ children }: { children: ReactNode }) {
  // The URL is the source of truth: ?lang=zh is the Chinese page (what gets shared and indexed),
  // no param is English. Whatever navigation drops the param is put back below.
  const location = useLocation();
  const navigate = useNavigate();
  const [lang, setLangState] = useState<Lang>(() =>
    new URLSearchParams(window.location.search).get("lang") === "zh" ? "zh" : "en");
  const setLang = useCallback((l: Lang) => setLangState(l), []);
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (lang === "zh" ? params.get("lang") === "zh" : !params.has("lang")) return;
    if (lang === "zh") params.set("lang", "zh"); else params.delete("lang");
    const search = params.toString();
    navigate({ pathname: location.pathname, search: search ? `?${search}` : "", hash: location.hash }, { replace: true, state: location.state });
  }, [lang, location, navigate]);
  useEffect(() => {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  }, [lang]);
  const value = useMemo<LangCtx>(() => ({
    lang, setLang,
    t: (zh, vars) => fill(lang === "en" ? UI_EN[zh] ?? zh : zh, vars),
    name: (zh) => {
      if (!zh) return "";
      if (lang === "zh") return zh;
      if (zh.includes(" + ")) return zh.split(" + ").map((p) => NAMES_EN[p] ?? p).join(" + ");
      const axis = zh.match(/^判别轴 (\d)$/);
      return axis ? `Discriminant axis ${axis[1]}` : NAMES_EN[zh] ?? zh;
    },
  }), [lang, setLang]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

const SITE_TITLE = { zh: "Hoopedia · NBA AI 预测与推荐、球员评分与打法图鉴", en: "Hoopedia · NBA AI predictions and picks, player ratings and archetypes" };

/** The title the server wrote for the page the visitor landed on (seo.py). It says more than the app's short ones, and a
 * search engine that runs the scripts takes the title it finds afterwards. */
const landing = (() => {
  const key = () => location.pathname + new URLSearchParams([...new URLSearchParams(location.search)].filter(([k]) => k === "season" || k === "date"));
  const title = document.title;
  const real = title.endsWith(" · Hoopedia") && !document.querySelector('meta[name="robots"][content="noindex"]');
  return { title: real ? title : null, zh: document.documentElement.lang.startsWith("zh"), url: key(), key };
})();

/** Sets the browser tab / search title: "<page> · Hoopedia", or the site title on its own. */
export function usePageTitle(title?: string) {
  const { lang } = useLang();
  useEffect(() => {
    const landed = landing.title && landing.url === landing.key() && landing.zh === (lang === "zh");
    document.title = landed ? landing.title! : title ? `${title} · Hoopedia` : SITE_TITLE[lang];
  }, [title, lang]);
}

export function useLang(): LangCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useLang outside LangProvider");
  return ctx;
}
