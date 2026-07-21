import { FormEvent, useEffect, useMemo, useState } from "react";

import { createModelConfig, deleteModelConfig, getModelConfigs, getModelStatus, getTokenUsage, testModelConfig, updateModelConfig } from "../features/model-config/api";
import type { ModelApiProtocol, ModelConfig, ModelConfigPayload, ModelProvider, ModelStatus, TokenUsage } from "../features/model-config/types";

const providerOptions: ModelProvider[] = ["openai_compatible", "doubao", "ollama"];
const apiProtocolOptions: ModelApiProtocol[] = ["chat_completions", "responses"];

function defaultApiProtocol(provider: ModelProvider): ModelApiProtocol {
  return provider === "doubao" ? "responses" : "chat_completions";
}

function defaultBaseUrl(provider: ModelProvider) {
  return provider === "ollama" ? "http://localhost:11434" : "https://api.openai.com/v1";
}

function defaultProviderBaseUrl(provider: ModelProvider) {
  if (provider === "doubao") {
    return "https://ark.cn-beijing.volces.com/api/v3";
  }
  return defaultBaseUrl(provider);
}

export function ModelConfigPage() {
  const [configs, setConfigs] = useState<ModelConfig[]>([]);
  const [status, setStatus] = useState<ModelStatus | null>(null);
  const [usage, setUsage] = useState<TokenUsage[]>([]);
  const [summary, setSummary] = useState({ total_tokens: 0, success_count: 0, failure_count: 0 });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [provider, setProvider] = useState<ModelProvider>("openai_compatible");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState(defaultBaseUrl("openai_compatible"));
  const [modelName, setModelName] = useState("");
  const [apiProtocol, setApiProtocol] = useState<ModelApiProtocol>(defaultApiProtocol("openai_compatible"));
  const [contextWindowTokens, setContextWindowTokens] = useState("128000");
  const [maxInputTokensPerRequest, setMaxInputTokensPerRequest] = useState("");
  const [maxOutputTokens, setMaxOutputTokens] = useState("4000");
  const [temperature, setTemperature] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const selected = useMemo(() => configs.find((item) => item.id === selectedId) ?? null, [configs, selectedId]);

  async function load() {
    setLoading(true);
    const [modelConfigs, modelStatus, tokenUsage] = await Promise.all([getModelConfigs(), getModelStatus(), getTokenUsage(10)]);
    setConfigs(modelConfigs.configs);
    setStatus(modelStatus);
    setUsage(tokenUsage.items);
    setSummary(tokenUsage.summary);
    if (!selectedId && modelConfigs.active_config) {
      fillForm(modelConfigs.active_config);
    }
    setLoading(false);
  }

  useEffect(() => {
    load().catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to load model settings");
      setLoading(false);
    });
  }, []);

  function fillForm(config: ModelConfig) {
    setSelectedId(config.id);
    setProvider(config.provider);
    setName(config.name);
    setBaseUrl(config.base_url);
    setModelName(config.model_name);
    setApiProtocol(config.api_protocol ?? "chat_completions");
    setContextWindowTokens(String(config.context_window_tokens ?? 128000));
    setMaxInputTokensPerRequest(config.max_input_tokens_per_request === null || config.max_input_tokens_per_request === undefined ? "" : String(config.max_input_tokens_per_request));
    setMaxOutputTokens(String(config.max_output_tokens ?? 4000));
    setTemperature(config.temperature === null || config.temperature === undefined ? "" : String(config.temperature));
    setApiKey("");
    setIsActive(config.is_active);
  }

  function resetForm(nextProvider: ModelProvider = "openai_compatible") {
    setSelectedId(null);
    setProvider(nextProvider);
    setName("");
    setBaseUrl(defaultProviderBaseUrl(nextProvider));
    setModelName("");
    setApiProtocol(defaultApiProtocol(nextProvider));
    setContextWindowTokens("128000");
    setMaxInputTokensPerRequest("");
    setMaxOutputTokens("4000");
    setTemperature("");
    setApiKey("");
    setIsActive(true);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setNotice("");
    const payload: ModelConfigPayload = {
      provider,
      name: name.trim() || modelName.trim(),
      base_url: baseUrl.trim(),
      model_name: modelName.trim(),
      api_protocol: apiProtocol,
      context_window_tokens: parsePositiveInt(contextWindowTokens),
      max_input_tokens_per_request: parsePositiveInt(maxInputTokensPerRequest),
      max_output_tokens: parsePositiveInt(maxOutputTokens),
      temperature: parseOptionalFloat(temperature),
      api_key: apiKey || undefined,
      is_active: isActive,
      is_local: provider === "ollama",
    };
    try {
      const result = selected ? await updateModelConfig(selected.id, payload) : await createModelConfig(payload);
      fillForm(result.config);
      setNotice("Saved");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    }
  }

  async function handleTest(configId: string) {
    setTestingId(configId);
    setError("");
    setNotice("");
    try {
      const result = await testModelConfig(configId);
      setNotice(result.status === "succeeded" ? "Connection succeeded" : result.error || "Connection failed");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connection test failed");
    } finally {
      setTestingId(null);
    }
  }

  function handleProviderChange(nextProvider: ModelProvider) {
    setProvider(nextProvider);
    if (!selectedId) {
      setBaseUrl(defaultProviderBaseUrl(nextProvider));
      setApiProtocol(defaultApiProtocol(nextProvider));
    }
  }

  async function handleDelete(config: ModelConfig) {
    if (!window.confirm(`Delete model configuration "${config.name}"?`)) {
      return;
    }
    setError("");
    setNotice("");
    try {
      await deleteModelConfig(config.id);
      if (selectedId === config.id) {
        resetForm();
      }
      setNotice("Deleted");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  }

  return (
    <section className="space-y-5 text-zinc-100">
      <div className="flex flex-col justify-between gap-3 border border-[#343434] bg-[#202020] p-4 md:flex-row md:items-center">
        <div>
          <h1 className="text-lg font-semibold">Model</h1>
          <p className="mt-1 text-sm text-zinc-400">
            {status?.available ? `${status.provider} / ${status.model}` : status?.last_error ?? "No active model"}
            {status?.context_window_tokens ? ` · ${status.context_window_tokens.toLocaleString()} ctx` : ""}
          </p>
        </div>
        <div className="grid grid-cols-3 gap-2 text-xs">
          <Metric label="Status" value={status?.available ? "available" : "offline"} />
          <Metric label="Latency" value={status?.latency_ms ? `${status.latency_ms} ms` : "-"} />
          <Metric label="Tokens" value={String(summary.total_tokens)} />
        </div>
      </div>

      {error ? <div className="border border-red-500/40 bg-red-950/50 px-3 py-2 text-sm text-red-100">{error}</div> : null}
      {notice ? <div className="border border-emerald-500/40 bg-emerald-950/40 px-3 py-2 text-sm text-emerald-100">{notice}</div> : null}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_420px]">
        <div className="border border-[#343434] bg-[#202020]">
          <div className="flex items-center justify-between border-b border-[#343434] px-4 py-3">
            <h2 className="text-sm font-semibold">Configurations</h2>
            <button className="workspace-button" type="button" onClick={() => resetForm()}>
              New
            </button>
          </div>
          <div className="divide-y divide-[#303030]">
            {loading ? <p className="p-4 text-sm text-zinc-500">Loading</p> : null}
            {!loading && configs.length === 0 ? <p className="p-4 text-sm text-zinc-500">No configurations</p> : null}
            {configs.map((config) => (
              <div className="flex flex-col gap-3 px-4 py-3 md:flex-row md:items-center md:justify-between" key={config.id}>
                <button className="min-w-0 text-left" type="button" onClick={() => fillForm(config)}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate text-sm font-medium">{config.name}</span>
                    {config.is_active ? <span className="workspace-pill border-emerald-500/30 text-emerald-200">active</span> : null}
                    <span className={statusClass(config.last_test_status)}>{config.last_test_status}</span>
                  </div>
                  <p className="mt-1 truncate text-xs text-zinc-500">
                    {config.provider} / {config.api_protocol ?? "chat_completions"} / {config.model_name} / {(config.context_window_tokens ?? 128000).toLocaleString()} ctx
                    {config.temperature === null || config.temperature === undefined ? "" : ` / temp ${config.temperature}`}
                  </p>
                </button>
                <div className="flex gap-2">
                  {!config.is_active ? (
                    <button className="workspace-button" type="button" onClick={() => updateModelConfig(config.id, { is_active: true }).then(load)}>
                      Activate
                    </button>
                  ) : null}
                  <button className="workspace-button" disabled={testingId === config.id} type="button" onClick={() => handleTest(config.id)}>
                    {testingId === config.id ? "Testing" : "Test"}
                  </button>
                  <button className="workspace-button border-red-500/30 text-red-200" type="button" onClick={() => handleDelete(config)}>
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        <form className="border border-[#343434] bg-[#202020] p-4" onSubmit={handleSubmit}>
          <h2 className="text-sm font-semibold">{selected ? "Edit configuration" : "New configuration"}</h2>
          <div className="mt-4 space-y-3">
            <label className="block text-xs text-zinc-400">
              Provider
              <select className="mt-1 w-full border border-[#3a3a3a] bg-[#101010] px-3 py-2 text-sm text-zinc-100" value={provider} onChange={(event) => handleProviderChange(event.target.value as ModelProvider)}>
                {providerOptions.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>
            <Field label="Name" value={name} onChange={setName} />
            <Field label="Base URL" value={baseUrl} onChange={setBaseUrl} />
            <Field label="Model" value={modelName} onChange={setModelName} />
            <label className="block text-xs text-zinc-400">
              API protocol
              <select
                className="mt-1 w-full border border-[#3a3a3a] bg-[#101010] px-3 py-2 text-sm text-zinc-100"
                value={apiProtocol}
                onChange={(event) => setApiProtocol(event.target.value as ModelApiProtocol)}
              >
                {apiProtocolOptions.map((option) => (
                  <option disabled={option === "responses" && provider !== "doubao"} key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>
            <Field label="Context window tokens" type="number" value={contextWindowTokens} onChange={setContextWindowTokens} />
            <Field label="Max input tokens per request (optional)" placeholder="留空使用后端批次预算" type="number" value={maxInputTokensPerRequest} onChange={setMaxInputTokensPerRequest} />
            <Field label="Max output tokens" type="number" value={maxOutputTokens} onChange={setMaxOutputTokens} />
            <Field label="Temperature (optional)" placeholder="留空使用模型默认值" type="number" value={temperature} onChange={setTemperature} />
            <Field label={selected?.has_api_key ? "API key (stored)" : "API key"} type="password" value={apiKey} onChange={setApiKey} />
            <label className="flex items-center gap-2 text-sm text-zinc-300">
              <input checked={isActive} type="checkbox" onChange={(event) => setIsActive(event.target.checked)} />
              Active
            </label>
          </div>
          <button className="mt-4 w-full border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-100 hover:bg-emerald-500/20" type="submit">
            Save
          </button>
        </form>
      </div>

      <div className="border border-[#343434] bg-[#202020]">
        <div className="border-b border-[#343434] px-4 py-3">
          <h2 className="text-sm font-semibold">Recent usage</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#343434] text-zinc-500">
              <tr>
                <th className="px-4 py-2">Time</th>
                <th className="px-4 py-2">Provider</th>
                <th className="px-4 py-2">Mode</th>
                <th className="px-4 py-2">Tokens</th>
                <th className="px-4 py-2">Latency</th>
                <th className="px-4 py-2">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#303030]">
              {usage.map((item) => (
                <tr key={item.id}>
                  <td className="px-4 py-2 text-zinc-400">{new Date(item.created_at).toLocaleString()}</td>
                  <td className="px-4 py-2">{item.provider}</td>
                  <td className="px-4 py-2 text-zinc-400">{item.mode}</td>
                  <td className="px-4 py-2">{item.total_tokens}{item.token_is_estimated ? " est" : ""}</td>
                  <td className="px-4 py-2">{item.latency_ms} ms</td>
                  <td className="px-4 py-2">{item.success ? "success" : item.error_code ?? "failed"}</td>
                </tr>
              ))}
              {usage.length === 0 ? (
                <tr>
                  <td className="px-4 py-4 text-zinc-500" colSpan={6}>
                    No usage
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

function parsePositiveInt(value: string) {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function parseOptionalFloat(value: string) {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  const parsed = Number.parseFloat(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function Field({
  label,
  value,
  type = "text",
  placeholder,
  onChange,
}: {
  label: string;
  value: string;
  type?: string;
  placeholder?: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="block text-xs text-zinc-400">
      {label}
      <input className="mt-1 w-full border border-[#3a3a3a] bg-[#101010] px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-500/70" placeholder={placeholder} type={type} value={value} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-20 border border-[#343434] bg-[#1b1b1b] px-3 py-2 text-right">
      <p className="text-zinc-500">{label}</p>
      <p className="mt-1 font-medium text-zinc-100">{value}</p>
    </div>
  );
}

function statusClass(status: string) {
  if (status === "success") {
    return "workspace-pill border-emerald-500/30 text-emerald-200";
  }
  if (status === "failed") {
    return "workspace-pill border-red-500/30 text-red-200";
  }
  return "workspace-pill";
}
