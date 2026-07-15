import { apiRequest } from "../../api/client";
import type { FolderDetailResult, FolderTreeResult } from "./types";

export function getFolderTree(params: { dataSourceId?: string; rootFolderId?: string; maxDepth?: number } = {}) {
  const query = new URLSearchParams();
  if (params.dataSourceId) {
    query.set("data_source_id", params.dataSourceId);
  }
  if (params.rootFolderId) {
    query.set("root_folder_id", params.rootFolderId);
  }
  if (params.maxDepth !== undefined) {
    query.set("max_depth", String(params.maxDepth));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest<FolderTreeResult>(`/folders/tree${suffix}`);
}

export function getFolderDetail(folderId: string) {
  return apiRequest<FolderDetailResult>(`/folders/${folderId}`);
}

export function refreshFolderScope(folderId: string, recursive = false) {
  return apiRequest<{ task_id: string }>(`/folders/${folderId}/refresh-scope`, {
    method: "POST",
    body: JSON.stringify({ recursive }),
  });
}

export function deleteFolder(folderId: string) {
  return apiRequest<{ deleted_files: number; deleted_folders: number }>(`/folders/${folderId}`, {
    method: "DELETE",
  });
}
