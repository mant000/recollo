import { DragEvent, FormEvent, useEffect, useRef, useState } from "react";

import { FolderTreeView } from "../features/file-explorer/FolderTreeView";
import { deleteFolder, getFolderDetail, getFolderTree, refreshFolderScope } from "../features/file-explorer/api";
import type { FolderDetailResult, FolderNode } from "../features/file-explorer/types";
import { UPLOAD_ACCEPT } from "../features/files/constants";
import {
  deleteFile,
  downloadFile,
  getAllFileChunks,
  getFileContent,
  listFiles,
  processFile,
  uploadFiles,
} from "../features/files/api";
import { SUPPORTED_UPLOAD_ACCEPT } from "../features/files/types";
import type { EvidenceChunk, FileContentResult, HostedFile } from "../features/files/types";
import type { User } from "../features/auth/types";

type FilesPageProps = {
  user: User;
};

function formatBytes(value: number) {
  if (value < 1024) {
    return `${value} B`;
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`;
  }
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function selectedPath(file: File) {
  const relativePath = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
  return relativePath && relativePath.length > 0 ? relativePath : file.name;
}

export function FilesPage({ user }: FilesPageProps) {
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [folders, setFolders] = useState<FolderNode[]>([]);
  const [roots, setRoots] = useState<string[]>([]);
  const [rootFileTotal, setRootFileTotal] = useState(0);
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [folderDetail, setFolderDetail] = useState<FolderDetailResult | null>(null);
  const [files, setFiles] = useState<HostedFile[]>([]);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [activeFile, setActiveFile] = useState<HostedFile | null>(null);
  const [activeContent, setActiveContent] = useState<FileContentResult | null>(null);
  const [activeChunks, setActiveChunks] = useState<EvidenceChunk[]>([]);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const [contentLoading, setContentLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [processingIds, setProcessingIds] = useState<string[]>([]);
  const [dragging, setDragging] = useState(false);
  const [folderTreeOpen, setFolderTreeOpen] = useState(false);
  const [deletingFolder, setDeletingFolder] = useState(false);

  async function refresh(folderId: string | null = selectedFolderId, options: { silent?: boolean } = {}) {
    if (!options.silent) {
      setLoading(true);
    }
    const tree = await getFolderTree();
    let nextFolderId = folderId;
    if (nextFolderId && !tree.nodes.some((node) => node.id === nextFolderId)) {
      nextFolderId = null;
    }

    const [fileResult, nextFolderDetail, rootFileResult] = await Promise.all([
      listFiles({ q: query, status: statusFilter, folderId: nextFolderId, rootOnly: nextFolderId === null, pageSize: 100 }),
      nextFolderId ? getFolderDetail(nextFolderId) : Promise.resolve(null),
      nextFolderId ? listFiles({ rootOnly: true, pageSize: 1 }) : Promise.resolve(null),
    ]);

    setFolders(tree.nodes);
    setRoots(tree.roots);
    setRootFileTotal(rootFileResult?.total ?? fileResult.total);
    setSelectedFolderId(nextFolderId);
    setFolderDetail(nextFolderDetail);
    setFiles(fileResult.items);
    if (!options.silent) {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh(null).catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to load files");
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    if (!files.some((file) => filePipelineBusy(file))) {
      return;
    }
    const intervalId = window.setInterval(() => {
      refresh(selectedFolderId, { silent: true }).catch((err) => setError(err instanceof Error ? err.message : "Failed to refresh files"));
    }, 2000);
    return () => window.clearInterval(intervalId);
  }, [files, query, statusFilter, selectedFolderId]);

  function addSelected(nextFiles: File[]) {
    setMessage("");
    setError("");
    setSelectedFiles((current) => [...current, ...nextFiles]);
  }

  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    addSelected(Array.from(event.dataTransfer.files));
  }

  async function handleSearch(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      await refresh(selectedFolderId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load files");
      setLoading(false);
    }
  }

  async function handleSelectFolder(folderId: string | null) {
    setError("");
    try {
      await refresh(folderId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load folder");
      setLoading(false);
    }
  }

  async function handleUpload() {
    if (selectedFiles.length === 0) {
      return;
    }
    setUploading(true);
    setError("");
    setMessage("");
    try {
      const result = await uploadFiles(selectedFiles);
      setSelectedFiles([]);
      setMessage(`${result.files.length} file${result.files.length === 1 ? "" : "s"} uploaded; processing started.`);
      await refresh(null);
      window.setTimeout(() => refresh(null).catch(() => undefined), 1200);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(file: HostedFile) {
    setError("");
    setMessage("");
    try {
      await deleteFile(file.id);
      if (activeFile?.id === file.id) {
        setActiveFile(null);
        setActiveContent(null);
        setActiveChunks([]);
      }
      setMessage(`${file.original_name} deleted.`);
      await refresh(selectedFolderId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  }

  async function handleDeleteFolder() {
    if (!selectedFolderId || !selectedFolder) {
      return;
    }
    const confirmed = window.confirm(`Delete folder "${selectedFolder.display_path}" and all files inside it?`);
    if (!confirmed) {
      return;
    }
    setDeletingFolder(true);
    setError("");
    setMessage("");
    try {
      const result = await deleteFolder(selectedFolderId);
      setMessage(`${result.deleted_files} files deleted from ${selectedFolder.display_path}.`);
      setActiveFile(null);
      setActiveContent(null);
      setActiveChunks([]);
      await refresh(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete folder failed");
    } finally {
      setDeletingFolder(false);
    }
  }

  async function handleDownload(file: HostedFile) {
    setError("");
    try {
      await downloadFile(file);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Download failed");
    }
  }

  async function handleOpenContent(file: HostedFile) {
    setError("");
    setActiveFile(file);
    setActiveContent(null);
    setActiveChunks([]);
    setContentLoading(true);
    try {
      const [content, chunks] = await Promise.all([getFileContent(file.id), getAllFileChunks(file.id)]);
      setActiveContent(content);
      setActiveChunks(chunks.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load parsed content");
    } finally {
      setContentLoading(false);
    }
  }

  async function handleProcess(file: HostedFile) {
    setError("");
    setMessage("");
    setProcessingIds((current) => [...new Set([...current, file.id])]);
    try {
      await processFile(file.id);
      setMessage(`${file.original_name} processing started.`);
      await refresh(selectedFolderId);
      window.setTimeout(() => refresh(selectedFolderId).catch(() => undefined), 1200);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Process failed");
    } finally {
      setProcessingIds((current) => current.filter((id) => id !== file.id));
    }
  }

  async function handleRefreshScope() {
    if (!selectedFolderId) {
      return;
    }
    setError("");
    setMessage("");
    try {
      await refreshFolderScope(selectedFolderId, true);
      setMessage("Folder scope refresh started.");
      window.setTimeout(() => refresh(selectedFolderId).catch(() => undefined), 1000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Folder scope refresh failed");
    }
  }

  const selectedFolder = folderDetail?.folder ?? folders.find((folder) => folder.id === selectedFolderId) ?? null;
  const rootFolders = roots.map((rootId) => folders.find((folder) => folder.id === rootId)).filter((folder): folder is FolderNode => Boolean(folder));

  return (
    <section>
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-semibold">Files</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {user.role === "admin" ? "All hosted uploads" : "Your hosted uploads"}
          </p>
        </div>
        <button className="rounded-md border border-zinc-300 px-3 py-2 text-sm text-zinc-700 hover:bg-zinc-100" onClick={() => refresh(selectedFolderId)}>
          Refresh
        </button>
      </div>

      {error ? <p className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}
      {message ? <p className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">{message}</p> : null}

      <div className="mt-6 grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <label
          className={`flex min-h-44 cursor-pointer flex-col items-center justify-center rounded-md border border-dashed bg-white px-4 py-8 text-center ${
            dragging ? "border-zinc-900" : "border-zinc-300"
          }`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
        >
          <input
            className="hidden"
            multiple
            type="file"
            onChange={(event) => addSelected(Array.from(event.currentTarget.files ?? []))}
          />
          <span className="text-base font-medium">Drop files here or choose files</span>
          <span className="mt-2 text-sm text-zinc-500">Files are placed at Workspace Root unless uploaded as a folder. Supports common docs, images, and videos like PNG, JPG, MP4, MOV, and WEBM.</span>
        </label>

        <div className="rounded-md border border-zinc-200 bg-white p-4">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-sm font-semibold">Upload queue</h2>
            {selectedFiles.length ? (
              <button className="text-sm text-zinc-500 hover:text-zinc-900" onClick={() => setSelectedFiles([])}>
                Clear
              </button>
            ) : null}
          </div>
          <div className="mt-3 max-h-32 overflow-y-auto text-sm">
            {selectedFiles.length === 0 ? (
              <p className="text-zinc-500">No files selected.</p>
            ) : (
              selectedFiles.map((file, index) => (
                <div className="flex items-center justify-between gap-3 border-b border-zinc-100 py-2 last:border-0" key={`${selectedPath(file)}-${index}`}>
                  <span className="truncate">{selectedPath(file)}</span>
                  <span className="shrink-0 text-zinc-500">{formatBytes(file.size)}</span>
                </div>
              ))
            )}
          </div>
          <input
            ref={folderInputRef}
            className="hidden"
            multiple
            type="file"
            onChange={(event) => addSelected(Array.from(event.currentTarget.files ?? []))}
            {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
          />
          <button
            className="mt-4 w-full rounded-md border border-zinc-300 px-4 py-2 font-medium text-zinc-700 hover:bg-zinc-50"
            type="button"
            onClick={() => folderInputRef.current?.click()}
          >
            Choose folder
          </button>
          <button
            className="mt-3 w-full rounded-md bg-zinc-900 px-4 py-2 font-medium text-white disabled:cursor-not-allowed disabled:bg-zinc-300"
            disabled={selectedFiles.length === 0 || uploading}
            onClick={handleUpload}
          >
            {uploading ? "Uploading..." : "Upload"}
          </button>
        </div>
      </div>

      <form className="mt-6 flex flex-col gap-3 rounded-md border border-zinc-200 bg-white p-4 sm:flex-row" onSubmit={handleSearch}>
        <input
          className="min-w-0 flex-1 rounded-md border border-zinc-300 px-3 py-2"
          placeholder="Search file name"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <select className="rounded-md border border-zinc-300 px-3 py-2" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
          <option value="">All statuses</option>
          <option value="stored">stored</option>
          <option value="pending_convert">pending_convert</option>
          <option value="converting">converting</option>
          <option value="ready">ready</option>
          <option value="failed">failed</option>
        </select>
        <button className="rounded-md bg-zinc-900 px-4 py-2 font-medium text-white">Search</button>
      </form>

      <div className="mt-6 space-y-4">
        <div className="flex flex-col justify-between gap-3 rounded-md border border-zinc-200 bg-white p-4 md:flex-row md:items-center">
          <div className="min-w-0">
            <p className="text-xs uppercase tracking-wide text-zinc-500">Current location</p>
            <h2 className="mt-1 truncate text-base font-semibold">{selectedFolder?.display_path ?? "Workspace Root"}</h2>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className="rounded-md border border-zinc-300 px-3 py-2 text-sm" type="button" onClick={() => setFolderTreeOpen(true)}>
              Browse folders
            </button>
            {selectedFolderId ? (
              <button
                className="rounded-md border border-red-200 px-3 py-2 text-sm text-red-700 disabled:cursor-not-allowed disabled:opacity-50"
                disabled={deletingFolder}
                type="button"
                onClick={handleDeleteFolder}
              >
                {deletingFolder ? "Deleting..." : "Delete folder"}
              </button>
            ) : null}
          </div>
        </div>

        <div className="min-w-0 space-y-4">
          <FolderScopeSummary
            detail={folderDetail}
            files={files}
            folder={selectedFolder}
            loading={loading}
            rootFileTotal={rootFileTotal}
            rootFolders={rootFolders}
            onRefreshScope={user.role === "admin" && selectedFolderId ? handleRefreshScope : undefined}
          />

          <div className="overflow-x-auto rounded-md border border-zinc-200 bg-white">
            <table className="w-full min-w-[920px] border-collapse text-left text-sm">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-600">
                <tr>
                  <th className="px-4 py-3 font-medium">File</th>
                  <th className="px-4 py-3 font-medium">Folder</th>
                  <th className="px-4 py-3 font-medium">Size</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Parse</th>
                  {user.role === "admin" ? <th className="px-4 py-3 font-medium">Uploader</th> : null}
                  <th className="px-4 py-3 font-medium">Uploaded</th>
                  <th className="px-4 py-3 font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td className="px-4 py-4 text-zinc-500" colSpan={user.role === "admin" ? 8 : 7}>
                      Loading...
                    </td>
                  </tr>
                ) : files.length === 0 ? (
                  <tr>
                    <td className="px-4 py-4 text-zinc-500" colSpan={user.role === "admin" ? 8 : 7}>
                      No files found.
                    </td>
                  </tr>
                ) : (
                  files.map((file) => (
                    <tr className="border-b border-zinc-100 last:border-0" key={file.id}>
                      <td className="max-w-72 px-4 py-3">
                        <p className="truncate font-medium">{file.original_name}</p>
                        <p className="text-xs text-zinc-500">{file.extension || "no extension"}</p>
                      </td>
                      <td className="max-w-56 px-4 py-3 text-xs text-zinc-500">
                        <span className="block truncate">{file.folder_path ?? "-"}</span>
                      </td>
                      <td className="px-4 py-3">{formatBytes(file.size_bytes)}</td>
                      <td className="px-4 py-3">
                        <div className="text-xs">
                          <p>{file.file_status}</p>
                          <p className={file.intelligence_status === "succeeded" ? "text-emerald-700" : filePipelineBusy(file) ? "text-amber-700" : "text-zinc-500"}>
                            knowledge: {file.intelligence_status}
                          </p>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="text-xs">
                          <p>{file.convert_status}</p>
                          <p className={file.text_extractable ? "text-emerald-700" : "text-zinc-500"}>
                            {file.text_extractable ? "extractable" : "not extractable"}
                          </p>
                        </div>
                      </td>
                      {user.role === "admin" ? <td className="px-4 py-3">{file.uploaded_by?.email ?? "-"}</td> : null}
                      <td className="px-4 py-3">{formatDate(file.uploaded_at)}</td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-2">
                          <button
                            className="rounded-md border border-zinc-300 px-3 py-1 disabled:cursor-not-allowed disabled:bg-zinc-100 disabled:text-zinc-400"
                            disabled={processingIds.includes(file.id) || filePipelineBusy(file)}
                            type="button"
                            onClick={() => handleProcess(file)}
                          >
                            {filePipelineBusy(file) || processingIds.includes(file.id) ? "Processing" : "Process"}
                          </button>
                          <button className="rounded-md border border-zinc-300 px-3 py-1" type="button" onClick={() => handleOpenContent(file)}>
                            Content
                          </button>
                          <button className="rounded-md border border-zinc-300 px-3 py-1" type="button" onClick={() => handleDownload(file)}>
                            Download
                          </button>
                          <button className="rounded-md border border-red-200 px-3 py-1 text-red-700" type="button" onClick={() => handleDelete(file)}>
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <ContentPanel
            activeFile={activeFile}
            activeContent={activeContent}
            activeChunks={activeChunks}
            contentLoading={contentLoading}
            onClose={() => setActiveFile(null)}
            onProcess={handleProcess}
          />
        </div>
      </div>
      {folderTreeOpen ? (
        <FolderTreeDialog
          nodes={folders}
          rootFileTotal={rootFileTotal}
          roots={roots}
          selectedFolderId={selectedFolderId}
          onClose={() => setFolderTreeOpen(false)}
          onSelect={(folderId) => {
            setFolderTreeOpen(false);
            handleSelectFolder(folderId).catch((err) => setError(err instanceof Error ? err.message : "Failed to load folder"));
          }}
        />
      ) : null}
    </section>
  );
}

function FolderTreeDialog({
  nodes,
  rootFileTotal,
  roots,
  selectedFolderId,
  onClose,
  onSelect,
}: {
  nodes: FolderNode[];
  rootFileTotal: number;
  roots: string[];
  selectedFolderId: string | null;
  onClose: () => void;
  onSelect: (folderId: string | null) => void;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div className="flex max-h-[78vh] w-full max-w-xl flex-col rounded-md border border-zinc-200 bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3">
          <div>
            <h2 className="text-sm font-semibold">Folder tree</h2>
            <p className="text-xs text-zinc-500">Expand folders with the arrow, then select a folder.</p>
          </div>
          <button className="rounded-md border border-zinc-300 px-3 py-1 text-sm" type="button" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-3">
          <FolderTreeView
            nodes={nodes}
            rootCount={rootFileTotal}
            roots={roots}
            selectedFolderId={selectedFolderId}
            theme="light"
            onSelectFolder={(folderId) => onSelect(folderId)}
            onSelectRoot={() => onSelect(null)}
          />
        </div>
      </div>
    </div>
  );
}

function FolderScopeSummary({
  detail,
  files,
  folder,
  loading,
  rootFileTotal,
  rootFolders,
  onRefreshScope,
}: {
  detail: FolderDetailResult | null;
  files: HostedFile[];
  folder: FolderNode | null;
  loading: boolean;
  rootFileTotal: number;
  rootFolders: FolderNode[];
  onRefreshScope?: () => void;
}) {
  const scope = detail?.scope_block ?? null;
  const rootFileTypes = files.reduce<Record<string, number>>((summary, file) => {
    const key = file.extension || "no_extension";
    summary[key] = (summary[key] ?? 0) + 1;
    return summary;
  }, {});
  const rootStatuses = files.reduce<Record<string, number>>((summary, file) => {
    summary[file.file_status] = (summary[file.file_status] ?? 0) + 1;
    return summary;
  }, {});
  const rootDescendantFileCount = rootFolders.reduce((sum, item) => sum + item.descendant_file_count, 0);
  const rootSizeBytes = files.reduce((sum, file) => sum + file.size_bytes, 0) + rootFolders.reduce((sum, item) => sum + item.total_size_bytes, 0);
  const fileCount = folder ? folder.descendant_file_count : rootFileTotal + rootDescendantFileCount;
  const childFolderCount = folder ? detail?.children.length ?? 0 : rootFolders.length;
  const sizeBytes = folder ? folder.total_size_bytes : rootSizeBytes;
  const title = folder?.display_path ?? "Workspace Root";
  const types = Object.entries(folder ? scope?.file_type_summary ?? {} : rootFileTypes);
  const statuses = Object.entries(folder ? scope?.parse_index_summary?.file_status ?? {} : rootStatuses);

  return (
    <div className="rounded-md border border-zinc-200 bg-white p-4">
      <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
        <div className="min-w-0">
          <h2 className="truncate text-base font-semibold">{title}</h2>
          <p className="mt-1 text-sm text-zinc-500">
            {loading ? "Loading..." : `${fileCount} files, ${childFolderCount} folders`}
          </p>
        </div>
        {onRefreshScope ? (
          <button className="rounded-md border border-zinc-300 px-3 py-2 text-sm" type="button" onClick={onRefreshScope}>
            Refresh scope
          </button>
        ) : null}
      </div>
      <div className="mt-4 grid gap-3 text-sm md:grid-cols-3">
        <ScopeMetric label="Files" value={String(fileCount)} />
        <ScopeMetric label="Size" value={formatBytes(sizeBytes)} />
        <ScopeMetric label="Scope tokens" value={String(scope?.token_count_estimate ?? 0)} />
      </div>
      <div className="mt-4 flex flex-wrap gap-2 text-xs">
        {types.length ? types.map(([key, value]) => <Pill key={key} label={`${key} ${value}`} />) : <Pill label="no file types" />}
        {statuses.map(([key, value]) => (
          <Pill key={key} label={`${key} ${value}`} />
        ))}
      </div>
    </div>
  );
}

function ScopeMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-zinc-200 px-3 py-2">
      <p className="text-xs uppercase text-zinc-500">{label}</p>
      <p className="mt-1 font-medium">{value}</p>
    </div>
  );
}

function Pill({ label }: { label: string }) {
  return <span className="rounded border border-zinc-200 bg-zinc-50 px-2 py-1 text-zinc-600">{label}</span>;
}

function filePipelineBusy(file: HostedFile) {
  return ["pending_convert", "converting"].includes(file.file_status) || ["pending", "running"].includes(file.intelligence_status);
}

function ContentPanel({
  activeFile,
  activeContent,
  activeChunks,
  contentLoading,
  onClose,
  onProcess,
}: {
  activeFile: HostedFile | null;
  activeContent: FileContentResult | null;
  activeChunks: EvidenceChunk[];
  contentLoading: boolean;
  onClose: () => void;
  onProcess: (file: HostedFile) => void;
}) {
  if (!activeFile) {
    return null;
  }

  return (
    <div className="rounded-md border border-zinc-200 bg-white p-4">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div className="min-w-0">
          <h2 className="truncate text-base font-semibold">{activeFile.original_name}</h2>
          <p className="text-sm text-zinc-500">Parsed content and Locator Chunks</p>
        </div>
        <button className="rounded-md border border-zinc-300 px-3 py-1 text-sm" onClick={onClose}>
          Close
        </button>
      </div>
      {contentLoading ? (
        <p className="mt-4 text-sm text-zinc-500">Loading parsed content...</p>
      ) : activeContent?.document ? (
        <div className="mt-4">
          <div className="grid gap-2 text-sm sm:grid-cols-4">
            <ScopeMetric label="Parser" value={activeContent.document.parser_name} />
            <ScopeMetric label="Status" value={activeContent.document.parse_status} />
            <ScopeMetric label="Chunks" value={`${activeChunks.length}/${activeContent.document.chunk_count}`} />
            <ScopeMetric label="Tokens" value={String(activeContent.document.token_count_estimate)} />
          </div>
          {activeContent.document.parse_warnings?.length ? (
            <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {activeContent.document.parse_warnings.map((warning, index) => (
                <p key={index}>{String(warning.message ?? warning.code ?? "Parse warning")}</p>
              ))}
            </div>
          ) : null}
          <EvidenceChunkDocument chunks={activeChunks} fallbackText={activeContent.text || activeContent.document.extracted_text_preview || ""} />
        </div>
      ) : (
        <div className="mt-4 flex flex-col gap-3 rounded-md border border-zinc-200 bg-zinc-50 p-4 text-sm text-zinc-600 sm:flex-row sm:items-center sm:justify-between">
          <span>No parse result yet.</span>
          <button className="rounded-md bg-zinc-900 px-3 py-2 text-white" onClick={() => onProcess(activeFile)}>
            Process now
          </button>
        </div>
      )}
    </div>
  );
}

function EvidenceChunkDocument({ chunks, fallbackText }: { chunks: EvidenceChunk[]; fallbackText: string }) {
  if (chunks.length === 0) {
    return (
      <pre className="mt-4 max-h-[640px] overflow-auto rounded-md bg-zinc-950 p-4 text-xs leading-5 text-zinc-100">
        {fallbackText || "No extractable text."}
      </pre>
    );
  }

  return (
    <div className="mt-4 max-h-[680px] overflow-y-auto rounded-md border border-zinc-200 bg-zinc-50 p-3">
      <div className="space-y-3">
        {chunks.map((chunk, index) => (
          <article className={`rounded-md border p-4 ${chunkTone(index, chunk)}`} id={chunkBlockId(chunk)} key={chunk.id}>
            <div className="flex flex-col justify-between gap-2 text-xs text-zinc-600 sm:flex-row sm:items-center">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-white/70 px-2 py-1 font-medium text-zinc-800">#{chunk.chunk_index + 1}</span>
                <span className="rounded bg-white/70 px-2 py-1">{chunk.chunk_type}</span>
                <span className="rounded bg-white/70 px-2 py-1">{chunk.quality}</span>
              </div>
              <span>{formatChunkLocation(chunk)}</span>
            </div>
            {chunk.title_path ? <p className="mt-3 text-sm font-semibold text-zinc-900">{chunk.title_path}</p> : null}
            <div className="mt-3 whitespace-pre-wrap text-sm leading-7 text-zinc-800">{chunk.content}</div>
          </article>
        ))}
      </div>
    </div>
  );
}

function chunkBlockId(chunk: EvidenceChunk) {
  const blockId = chunk.ui_anchor?.block_id;
  return typeof blockId === "string" ? blockId : `chunk-${chunk.id}`;
}

function chunkTone(index: number, chunk: EvidenceChunk) {
  const color = typeof chunk.ui_anchor?.color === "string" ? chunk.ui_anchor.color : "";
  const tones: Record<string, string> = {
    amber: "border-amber-200 bg-amber-50",
    cyan: "border-cyan-200 bg-cyan-50",
    emerald: "border-emerald-200 bg-emerald-50",
    rose: "border-rose-200 bg-rose-50",
    sky: "border-sky-200 bg-sky-50",
    violet: "border-violet-200 bg-violet-50",
  };
  if (tones[color]) {
    return tones[color];
  }
  const fallback = ["border-sky-200 bg-sky-50", "border-emerald-200 bg-emerald-50", "border-amber-200 bg-amber-50", "border-violet-200 bg-violet-50"];
  return fallback[index % fallback.length];
}

function formatChunkLocation(chunk: EvidenceChunk) {
  const locations = [
    chunk.page_start ? `page ${chunk.page_start}` : "",
    chunk.line_start ? `line ${chunk.line_start}${chunk.line_end && chunk.line_end !== chunk.line_start ? `-${chunk.line_end}` : ""}` : "",
    chunk.sheet_name ? `sheet ${chunk.sheet_name}` : "",
    chunk.row_start ? `row ${chunk.row_start}${chunk.row_end && chunk.row_end !== chunk.row_start ? `-${chunk.row_end}` : ""}` : "",
    chunk.slide_no ? `slide ${chunk.slide_no}` : "",
  ].filter(Boolean);
  return locations.join(" / ") || "document";
}
