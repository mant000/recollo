import { apiRequest, getApiBaseUrl, ApiError, formatApiErrorMessage } from "../../api/client";
import type {
  ChunkListResult,
  EvidenceChunk,
  FileContentResult,
  FileListResult,
  FileUploadResult,
  HostedFile,
} from "./types";

const ROOT_FOLDER_FILTER = "__root__";

export function listFiles(
  params: { q?: string; status?: string; folderId?: string | null; rootOnly?: boolean; pageSize?: number } = {},
) {
  const query = new URLSearchParams();
  if (params.q) {
    query.set("q", params.q);
  }
  if (params.status) {
    query.set("status", params.status);
  }
  if (params.rootOnly) {
    query.set("folder_id", ROOT_FOLDER_FILTER);
  } else if (params.folderId) {
    query.set("folder_id", params.folderId);
  }
  if (params.pageSize) {
    query.set("page_size", String(params.pageSize));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest<FileListResult>(`/files${suffix}`);
}

export function uploadFiles(files: File[]) {
  const formData = new FormData();
  files.forEach((file) => {
    const relativePath = getRelativePath(file);
    formData.append("files", file);
    formData.append("relative_paths", relativePath);
  });
  return apiRequest<FileUploadResult>("/files/upload", {
    method: "POST",
    body: formData,
  });
}

function getRelativePath(file: File) {
  const maybeRelative = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
  return maybeRelative && maybeRelative.length > 0 ? maybeRelative : file.name;
}

export function getFileContent(fileId: string) {
  return apiRequest<FileContentResult>(`/files/${fileId}/content`);
}

export function getFileDetail(fileId: string) {
  return apiRequest<{ file: HostedFile }>(`/files/${fileId}`);
}

export function getFileChunks(fileId: string, params: { page?: number; pageSize?: number } = {}) {
  const query = new URLSearchParams();
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 100));
  return apiRequest<ChunkListResult>(`/files/${fileId}/chunks?${query.toString()}`);
}

export async function getAllFileChunks(fileId: string) {
  const pageSize = 100;
  const first = await getFileChunks(fileId, { page: 1, pageSize });
  const chunks: EvidenceChunk[] = [...first.items];
  const pageCount = Math.ceil(first.total / pageSize);
  for (let page = 2; page <= pageCount; page += 1) {
    const next = await getFileChunks(fileId, { page, pageSize });
    chunks.push(...next.items);
  }
  return { items: chunks, total: first.total };
}

export function processFile(fileId: string) {
  return apiRequest<{ task: FileUploadResult["tasks"][number] }>(`/files/${fileId}/process`, {
    method: "POST",
  });
}

export function deleteFile(fileId: string) {
  return apiRequest<{ deleted: boolean }>(`/files/${fileId}`, {
    method: "DELETE",
  });
}

export async function downloadFile(file: HostedFile) {
  const response = await fetch(`${getApiBaseUrl()}/files/${file.id}/download`, {
    credentials: "include",
  });
  if (!response.ok) {
    let message = "Download failed";
    try {
      const data = await response.json();
      message = formatApiErrorMessage(data, message);
    } catch {
      // Keep the generic message if the response is not JSON.
    }
    throw new ApiError(response.status, message);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.original_name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
