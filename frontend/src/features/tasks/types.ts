export type TaskStageRecord = {
  stage?: string;
  label?: string;
  progress?: number;
  updated_at?: string;
  details?: Record<string, unknown>;
};

export type TaskResult = {
  current_stage?: string;
  stage_label?: string;
  stage_updated_at?: string;
  stages?: TaskStageRecord[];
  [key: string]: unknown;
};

export type TaskSummary = {
  id: string;
  task_type: string;
  status: string;
  priority: number;
  file_id: string | null;
  user_id: string | null;
  payload: Record<string, unknown> | null;
  result: TaskResult | null;
  progress: number;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  max_retries: number;
  locked_by: string | null;
  locked_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  updated_at: string;
};

export type TaskDetailResponse = {
  task: TaskSummary;
};
