import { apiRequest } from "../../api/client";
import type { ModelConfig, ModelConfigListResponse, ModelConfigPayload, ModelStatus, ModelTestResponse, TokenUsageListResponse } from "./types";

export function getModelConfigs() {
  return apiRequest<ModelConfigListResponse>("/model-config");
}

export function createModelConfig(payload: ModelConfigPayload) {
  return apiRequest<{ config: ModelConfig }>("/model-config", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateModelConfig(configId: string, payload: Partial<ModelConfigPayload>) {
  return apiRequest<{ config: ModelConfig }>(`/model-config/${configId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteModelConfig(configId: string) {
  return apiRequest<{ deleted: boolean; id: string }>(`/model-config/${configId}`, {
    method: "DELETE",
  });
}

export function testModelConfig(configId: string) {
  return apiRequest<ModelTestResponse>(`/model-config/${configId}/test`, {
    method: "POST",
  });
}

export function getModelStatus() {
  return apiRequest<ModelStatus>("/model-status");
}

export function getTokenUsage(pageSize = 10) {
  return apiRequest<TokenUsageListResponse>(`/token-usage?page_size=${pageSize}`);
}
