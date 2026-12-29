# NBA 逐回合记录与集锦

## 在工作台里看一次进攻

1. 在有 Hoopedia 数据库只读权限的环境，从仓库根目录导出完赛数据。命令沿用主站的数据库配置，只读取已缓存的 `PlayByPlayV3` 和 `BoxScoreTraditionalV3`。缺少其中一个就会报错。
   ```sh
   python -m ballstats.lab_export --out /tmp/lab-games 0021500675
   ```
2. 在本地 Tactical Lab 上传同一场比赛的集锦，选择导出的 `0021500675.json`。核对主客场、球衣颜色、比赛日期和赛季，勾选上传后立即运行。一个视频只对应一场比赛。无需把主站数据库凭据放在工作台里。
3. 打开工作区，切换回合。在「NBA 逐回合记录」中查看事件号、比赛时钟、进攻方、事件描述和对应的盖帽或抢断。展开可查看推算的双方阵容。画面中识别到的球衣号只能在候选名单中匹配。未获得可靠阵容时使用原有名单，缺少号码时保留匿名轨迹。
4. 若本地规则给出能对应主站的标签，如牛角站位或沉退防守，可打开 [Hoopedia 战术教学图](https://www.hoopedia.xyz/tactics)。链接只包含教学页路径，工作台不会上传视频、球员或回合数据。主站的克制表仍是战术原理判断。

## 批量处理

在安装 Lab 依赖和模型后，从 `hoopedia-tactical-lab/backend` 执行。清单是 JSON 数组，文件相对于清单所在目录，视频需要自行提供并有权使用。批处理只接收集锦。

```json
[
  {"video":"sas-gsw.mp4","bundle":"0021500675.json","mode":"fast","season":"2015-16","game_date":"2016-01-25","home_jersey_color":"#eeeeee","away_jersey_color":"#171717"}
]
```

```sh
python -m app.batch enqueue /tmp/lab-games/manifest.json
python -m app.batch status
python -m app.batch work
```

入队时会把视频和比赛信息导入本地 Lab，输出任务 ID 和视频 ID。重复入队会创建新副本。队列和结果保存在已有的 ProcessingJob 表里。Linux/macOS 工作进程按入队顺序逐条执行，队列清空即退出。使用相同的 DATA_DIR 和 DATABASE_URL，文件锁限制同一个目录下的批处理进程。默认 fast，关闭 Gemini。单条失败后继续，最终返回非零退出码。

- 失败重试用 `python -m app.batch retry JOB_ID` 再执行 `work`。进程异常退出后用 `python -m app.batch work --recover` 重新处理未完成的任务。已有切分会保留。
- 查看结果用 `GET /api/jobs/{job_id}`，读取 `result_json.possessions[].nba_match`。这是运行时的快照。`GET /api/videos/{video_id}` 返回根据当前回合信息计算的 `nba_matches`，按本地回合 ID 索引。
- 查询任意时间点用 `GET /api/videos/{video_id}/lineup?period=1&clock=06:10`。返回两队 NBA 球员 ID，和视频详情的 `roster[].nba_player_id` 对应。同秒换人默认取当秒所有动作结束后的状态，可传 `action_number` 查询指定事件结束时的状态。
- API 上传使用 `POST /api/videos/upload` 的 multipart 字段 `file`、`nba_bundle`、`source_type=HIGHLIGHTS`、`segment_highlights=true`，再调用 `POST /api/videos/{video_id}/process` 传 `{"auto_segment":true}`。手动模式默认建立 P001，重新分析不会覆盖已有切分。

## 数据边界

- 首节使用首发。后续各节和加时独立分析换人及直接参与事件的球员。换入姓名仅在同队唯一解析时生效，换出 ID 可用于核对更名前的姓氏。无法确定五人或发现换人矛盾时，该队阵容为 null。推算是赛后重建，可能使用本节后续事件。
- 自动分段读取转播记分牌和镜头变化。仅在同节、首个可读计时附近的片段时长窗口（前后各留一秒）、可用比分一致且唯一候选时匹配投进、投丢或失误。计时牌延迟出现、长停表、重播及多次进攻篮板都可能影响匹配。缺节次或时间、无候选、多候选和回放分别保留 missing_clock、unmatched、ambiguous、replay 状态。汇总同一事件应按 NBA 比赛 ID 和事件号去重。
- 一次出手可能被进攻篮板延续。单个匹配事件不能当成一次完整球权。集锦有选片偏差，投丢也可能来自空位失手，不能直接给防守人记功。没有把这些结果写入主站预测模型、AI 上下文或克制评分。
- `python -m app.video_probe /tmp/lab-games/*.json` 离线统计事件标记、换人重建的上场时间误差和号码覆盖。加 `--online` 才会向 NBA 请求每场各类型最多一条视频元数据，不下载视频。返回 URL 也不能证明可播放或有授权。详情见[三场验证报告](NBA_VALIDATION.md)。
