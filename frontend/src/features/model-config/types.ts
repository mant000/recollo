export type ModelProvider = "openai_compatible" | "doubao" | "ollama";
export type ModelApiProtocol = "chat_completions" | "responses";

export type ModelConfig = {
  id: string;
  provider: ModelProvider;
  name: string;
  base_url: string;
  model_name: string;
  api_protocol: ModelApiProtocol;
  context_window_tokens: number | null;
  max_input_tokens_per_request: number | null;
  max_output_tokens: number | null;
  temperature: number | null;
  is_active: boolean;
  is_local: boolean;
  price_config: Record<string, unknown> | null;
  last_test_status: string;
  last_test_at: string | null;
  last_error: string | null;
  has_api_key: boolean;
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

export type ModelConfigListResponse = {
  active_config: ModelConfig | null;
  configs: ModelConfig[];
};

export type ModelConfigPayload = {
  provider: ModelProvider;
  name: string;
  base_url: string;
  api_key?: string | null;
  model_name: string;
  api_protocol?: ModelApiProtocol;
  context_window_tokens?: number | null;
  max_input_tokens_per_request?: number | null;
  max_output_tokens?: number | null;
  temperature?: number | null;
  price_config?: Record<string, unknown> | null;
  is_active?: boolean;
  is_local?: boolean;
};

export type ModelTestResponse = {
  status: string;
  task_id: string;
  token_usage_id: string | null;
  latency_ms: number | null;
  error: string | null;
};

export type ModelStatus = {
  provider: string | null;
  model: string | null;
  available: boolean;
  latency_ms: number | null;
  last_error: string | null;
  last_test_at: string | null;
  config_id: string | null;
  context_window_tokens: number | null;
  max_input_tokens_per_request: number | null;
  max_output_tokens: number | null;
};

export type TokenUsage = {
  id: string;
  task_id: string | null;
  user_id: string | null;
  provider: string;
  model: string;
  mode: string;
  prompt_tokens: number;
  context_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  token_is_estimated: boolean;
  latency_ms: number;
  estimated_cost: string | null;
  success: boolean;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
};

export type TokenUsageListResponse = {
  items: TokenUsage[];
  total: number;
  summary: {
    total_tokens: number;
    success_count: number;
    failure_count: number;
  };
};
