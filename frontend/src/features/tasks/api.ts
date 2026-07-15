import { apiRequest } from "../../api/client";
import type { TaskDetailResponse } from "./types";

export function getTaskDetail(taskId: string) {
  return apiRequest<TaskDetailResponse>(`/tasks/${taskId}`);
}
