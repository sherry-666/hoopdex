import { Link } from "react-router-dom";
import { modelPath } from "../models";

const icons: Record<string, string> = {
  thinkingmachines: "inkling",
  liquid: "liquid",
  minimax: "minimax-color",
  mistralai: "mistral-color",
  baidu: "baidu-color",
  tencent: "hunyuan-color",
  "bytedance-seed": "bytedance-color",
  nvidia: "nvidia-color",
  "prime-intellect": "intellect",
  deepseek: "deepseek-color",
  qwen: "qwen-color",
  anthropic: "claude-color",
  google: "gemini-color",
  "z-ai": "zhipu-color",
  openai: "openai",
  "x-ai": "grok",
  moonshotai: "kimi-color",
  "meta-llama": "meta-color",
};
/** A letter for the models that share a maker's logo. */
export const variants: Record<string, string> = {
  "deepseek/deepseek-v4-pro-0813": "P",
  "deepseek/deepseek-v4.1-flash-1214": "F",
  "google/gemini-3.8-flash": "F",
  "google/gemini-4-hydrogen": "H",
  "openai/gpt-6-luna": "L",
  "openai/gpt-6.2-sol": "S",
  "anthropic/claude-haiku-5.5": "H",
  "anthropic/claude-sonnet-5.5": "S",
};

export function Icon({ id }: { id: string }) {
  if (id === "hoopedia") return <img alt="" className="own-logo" src="/logo.svg" />;
  const file = id.startsWith("google/gemma-") ? "gemma-color" : icons[id.split("/")[0]];
  return file ? (
    <img alt="" src={`/models/${file}.svg`} />
  ) : (
    <b>{id === "consensus" ? "Σ" : id[0].toUpperCase()}</b>
  );
}

/** Models that no longer play keep their picks but have no page. */
const RETIRED = /:free$/;

/** A predictor's icon and name, linked to its page. Hoopedia and the consensus have none. */
export function ModelLink({ id, name }: { id: string; name: string }) {
  if (!id.includes("/") || RETIRED.test(id)) return <><Icon id={id} />{name}</>;
  return <Link className="model-link" to={modelPath(name)}><Icon id={id} />{name}</Link>;
}
