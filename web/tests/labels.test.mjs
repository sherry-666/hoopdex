import assert from "node:assert/strict";
import test from "node:test";
import { injurySource, injuryStatus, injuryWhat, sitsOut } from "../src/labels.ts";

const nick = (team) => ({ PHI: "76ers", LAL: "Lakers" })[team];
const early = "2026-12-24T22:00:00+00:00", late = "2026-12-24T22:15:00+00:00";

test("the source of the injury lists, before and after the teams file", () => {
  assert.equal(injurySource({ PHI: null, LAL: null }, nick, "en"), "ESPN’s lists: neither team has filed its official report yet.");
  assert.equal(injurySource({ PHI: null, LAL: null }, nick, "zh"), "两队都还没交官方报告，先用 ESPN 名单。");
  assert.match(injurySource({ PHI: early, LAL: null }, nick, "en"),
    /^NBA official injury report, Dec \d+, \d+:00 [AP]M\. Lakers: ESPN’s list until the team files its official report\.$/);
  assert.match(injurySource({ PHI: early, LAL: late }, nick, "en"), /^NBA official injury report, Dec \d+, \d+:15 [AP]M\.$/);
  assert.match(injurySource({ PHI: early, LAL: late }, nick, "zh"), /^NBA 官方伤病报告，12月\d+日 \d+:15 发布。$/);
});

test("statuses and reasons of both lists", () => {
  assert.deepEqual(["Out", "Suspension", "Doubtful", "Questionable", "Day-To-Day", "Probable"].map((s) => [injuryStatus(s, "zh"), sitsOut(s)]),
    [["缺阵", true], ["停赛", true], ["大概率缺阵", true], ["出战成疑", false], ["出战成疑", false], ["大概率出战", false]]);
  const official = { body_part: "Ankle", side: "Left", detail: null, reason: "Left Ankle Sprain" };
  assert.deepEqual([injuryWhat(official, "en"), injuryWhat(official, "zh")], ["Left Ankle Sprain", "左脚踝"]);
  const personal = { body_part: null, side: null, detail: null, reason: "Personal Reasons" };
  assert.deepEqual([injuryWhat(personal, "en"), injuryWhat(personal, "zh")], ["Personal Reasons", "个人原因"]);
  const espn = { body_part: "Knee", side: "Right", detail: "Surgery" };
  assert.deepEqual([injuryWhat(espn, "en"), injuryWhat(espn, "zh")], ["Right Knee · Surgery", "右膝盖"]);
});
