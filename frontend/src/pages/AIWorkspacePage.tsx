import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";

import { askWorkspace } from "../features/ai-workspace/api";
import type { AskRequest, AskResponse, ChatMessage, SourceMarker, SourceRef } from "../features/ai-workspace/types";
import { FolderTreeView } from "../features/file-explorer/FolderTreeView";
import { getFolderDetail, getFolderTree, refreshFolderScope } from "../features/file-explorer/api";
import type { FolderDetailResult, FolderNode } from "../features/file-explorer/types";
import { downloadFile, getAllFileChunks, getFileContent, getFileDetail, listFiles, processFile, uploadFiles } from "../features/files/api";
import { SUPPORTED_UPLOAD_ACCEPT } from "../features/files/types";
import type { EvidenceChunk, FileContentResult, HostedFile } from "../features/files/types";
import type { User } from "../features/auth/types";
import { getTaskDetail } from "../features/tasks/api";
import type { TaskStageRecord, TaskSummary } from "../features/tasks/types";

type AIWorkspacePageProps = {
  user: User;
};

type OpenFileView = {
  file: HostedFile;
  content: FileContentResult | null;
  chunks: EvidenceChunk[];
  loading: boolean;
};

type WorkspaceTab =
  | {
      id: "answer";
      kind: "answer";
      title: string;
    }
  | {
      id: string;
      kind: "file";
      fileId: string;
      title: string;
    };

const HIDDEN_ASK_STAGES = new Set(["intent_routing"]);

const ASK_STAGE_DETAILS: Record<string, string> = {
  queued: "后端已经创建回答任务，等待后台执行。",
  knowledge_navigation: "旧版知识导航步骤，当前问答主线已改为文档卡选文件。",
  document_card_navigation: "模型阅读文档理解卡，先选择需要精读的文件；系统随后读取这些文件的原文 chunk。",
  context_assembly: "后端按文档卡选中的文件读取原文 chunk，整理成可回答的源包并保留稳定 chunk 编号。",
  llm_context_budgeting: "检查提示词、知识上下文和输出预算，判断当前上下文是否能安全进入模型调用。",
  global_knowledge_reading: "仅在模型要求全量阅读或上下文超限时，按安全批次阅读知识库并形成可审计阅读账本。",
  final_answer_generation: "基于已读取的完整原文生成回答。",
  evidence_verification: "核验直接事实、推导结论和模型补充，确认对应证据来源。",
  source_marker_binding: "把参与回答和推导的证据 chunk 绑定成前端可点击来源标记。",
  completed: "回答、证据核验和来源标记已经完成。",
  failed: "回答任务执行失败，错误信息会保留在任务记录中。",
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

function formatDuration(totalSeconds: number) {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes === 0) {
    return `${seconds}s`;
  }
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

function parseTaskStages(task: TaskSummary | null): TaskStageRecord[] {
  const stages = task?.result?.stages;
  return Array.isArray(stages) ? stages.filter((stage): stage is TaskStageRecord => Boolean(stage && typeof stage === "object")) : [];
}

function visibleTaskStages(task: TaskSummary | null): TaskStageRecord[] {
  return parseTaskStages(task).filter((stage) => !stage.stage || !HIDDEN_ASK_STAGES.has(stage.stage));
}

function formatStageTimestamp(value?: string) {
  if (!value) {
    return "no timestamp";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleTimeString();
}

function summarizeStageDetails(details: Record<string, unknown> | undefined) {
  if (!details) {
    return "";
  }
  const entries = Object.entries(details).filter(([, value]) => value !== null && value !== undefined);
  if (entries.length === 0) {
    return "";
  }
  return entries
    .slice(0, 4)
    .map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : String(value)}`)
    .join(" | ");
}

function normalizeAskResponse(value: unknown): AskResponse | null {
  if (!value || typeof value !== "object") {
    return null;
  }
  const raw = value as Partial<AskResponse>;
  if (typeof raw.answer !== "string" || !raw.answer_sections || typeof raw.answer_sections.knowledge_based !== "string") {
    return null;
  }
  return {
    task_id: raw.task_id ?? null,
    answer: raw.answer,
    status: raw.status ?? "succeeded",
    answer_sections: raw.answer_sections,
    model_status: raw.model_status ?? {},
    assembled_context_summary: raw.assembled_context_summary ?? {},
    attention_hints: Array.isArray(raw.attention_hints) ? raw.attention_hints : [],
    sources: Array.isArray(raw.sources) ? raw.sources : [],
    source_markers: Array.isArray(raw.source_markers) ? raw.source_markers : [],
    token_usage: raw.token_usage ?? null,
    insufficient_evidence: Boolean(raw.insufficient_evidence),
    model_supplement_used: Boolean(raw.model_supplement_used),
    conflicting_sources: Array.isArray(raw.conflicting_sources) ? raw.conflicting_sources : [],
    trace_id: raw.trace_id ?? null,
    context_assembly_id: raw.context_assembly_id ?? null,
    evidence_verification: raw.evidence_verification ?? null,
  };
}

function askResponseFromTask(task: TaskSummary): AskResponse | null {
  return normalizeAskResponse(task.result?.ask_response);
}

export function AIWorkspacePage({ user }: AIWorkspacePageProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const latestAskTaskIdRef = useRef<string | null>(null);
  const assistantMessageTaskIdsRef = useRef<Set<string>>(new Set());
  const [folders, setFolders] = useState<FolderNode[]>([]);
  const [roots, setRoots] = useState<string[]>([]);
  const [rootFiles, setRootFiles] = useState<HostedFile[]>([]);
  const [rootFileTotal, setRootFileTotal] = useState(0);
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [folderDetail, setFolderDetail] = useState<FolderDetailResult | null>(null);
  const [tabs, setTabs] = useState<WorkspaceTab[]>([{ id: "answer", kind: "answer", title: "Answer" }]);
  const [activeTabId, setActiveTabId] = useState("answer");
  const [openFiles, setOpenFiles] = useState<Record<string, OpenFileView>>({});
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "system-ready",
      role: "system",
      content: "Workspace ready. Ask answers are grounded in uploaded files.",
      createdAt: new Date().toISOString(),
    },
  ]);
  const [lastAnswer, setLastAnswer] = useState<AskResponse | null>(null);
  const [lastAskTask, setLastAskTask] = useState<TaskSummary | null>(null);
  const [activeAskTaskId, setActiveAskTaskId] = useState<string | null>(null);
  const [activeSourceMarkers, setActiveSourceMarkers] = useState<SourceMarker[]>([]);
  const [focusedSourceMarkerId, setFocusedSourceMarkerId] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [loading, setLoading] = useState(true);
  const [asking, setAsking] = useState(false);
  const [askStartedAt, setAskStartedAt] = useState<number | null>(null);
  const [askElapsedSeconds, setAskElapsedSeconds] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [processingIds, setProcessingIds] = useState<string[]>([]);
  const [error, setError] = useState("");

  const selectedFolder = folderDetail?.folder ?? folders.find((folder) => folder.id === selectedFolderId) ?? null;
  const rootFolders = roots.map((rootId) => folders.find((folder) => folder.id === rootId)).filter((folder): folder is FolderNode => Boolean(folder));
  const directFiles = selectedFolderId ? folderDetail?.files ?? [] : rootFiles;
  const openFileIds = useMemo(() => tabs.filter((tab) => tab.kind === "file").map((tab) => tab.fileId), [tabs]);
  const markerCountsByFolder = useMemo(() => countMarkers(activeSourceMarkers, "folder_id"), [activeSourceMarkers]);
  const markerCountsByFile = useMemo(() => countMarkers(activeSourceMarkers, "file_id"), [activeSourceMarkers]);

  async function refreshWorkspace(nextFolderId: string | null = selectedFolderId, options: { silent?: boolean } = {}) {
    if (!options.silent) {
      setLoading(true);
    }
    const tree = await getFolderTree();
    let folderId = nextFolderId;
    if (folderId && !tree.nodes.some((node) => node.id === folderId)) {
      folderId = null;
    }
    const [detail, rootFileResult] = await Promise.all([
      folderId ? getFolderDetail(folderId) : Promise.resolve(null),
      listFiles({ rootOnly: true, pageSize: 100 }),
    ]);
    setFolders(tree.nodes);
    setRoots(tree.roots);
    setRootFiles(rootFileResult.items);
    setRootFileTotal(rootFileResult.total);
    setSelectedFolderId(folderId);
    setFolderDetail(detail);
    if (!options.silent) {
      setLoading(false);
    }
  }

  useEffect(() => {
    refreshWorkspace(null).catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to load workspace");
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    if (!asking || askStartedAt === null) {
      return;
    }
    const tick = () => setAskElapsedSeconds(Math.floor((Date.now() - askStartedAt) / 1000));
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [asking, askStartedAt]);

  useEffect(() => {
    if (!activeAskTaskId || !asking) {
      return;
    }
    let canceled = false;

    const pollTask = async () => {
      try {
        const result = await getTaskDetail(activeAskTaskId);
        if (canceled || latestAskTaskIdRef.current !== activeAskTaskId) {
          return;
        }
        const task = result.task;
        setLastAskTask(task);
        if (task.status === "succeeded") {
          const response = askResponseFromTask(task);
          if (!response) {
            setError("回答任务已完成，但后端没有返回可渲染的回答结果。");
            setAsking(false);
            setActiveAskTaskId(null);
            return;
          }
          setLastAnswer(response);
          setActiveSourceMarkers(response.source_markers);
          setFocusedSourceMarkerId(null);
          if (!assistantMessageTaskIdsRef.current.has(task.id)) {
            assistantMessageTaskIdsRef.current.add(task.id);
            setMessages((current) => [
              ...current,
              {
                id: `assistant-${Date.now()}`,
                role: "assistant",
                content: response.answer,
                createdAt: new Date().toISOString(),
              },
            ]);
          }
          setAsking(false);
          setActiveAskTaskId(null);
          latestAskTaskIdRef.current = null;
          return;
        }
        if (task.status === "failed" || task.status === "canceled") {
          setError(task.error_message || "回答任务执行失败。");
          setAsking(false);
          setActiveAskTaskId(null);
          latestAskTaskIdRef.current = null;
        }
      } catch (err) {
        if (!canceled) {
          setError(err instanceof Error ? err.message : "任务状态刷新失败。");
          setAsking(false);
          setActiveAskTaskId(null);
          latestAskTaskIdRef.current = null;
        }
      }
    };

    pollTask();
    const timer = window.setInterval(pollTask, 1000);
    return () => {
      canceled = true;
      window.clearInterval(timer);
    };
  }, [activeAskTaskId, asking]);

  useEffect(() => {
    if (!directFiles.some((file) => filePipelineBusy(file))) {
      return;
    }
    const timer = window.setInterval(() => {
      refreshWorkspace(selectedFolderId, { silent: true }).catch((err) => setError(err instanceof Error ? err.message : "Failed to refresh workspace"));
    }, 2000);
    return () => window.clearInterval(timer);
  }, [directFiles, selectedFolderId]);

  async function handleSelectFolder(folderId: string) {
    setError("");
    try {
      await refreshWorkspace(folderId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load folder");
      setLoading(false);
    }
  }

  async function handleSelectRoot() {
    setError("");
    try {
      await refreshWorkspace(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workspace root");
      setLoading(false);
    }
  }

  async function handleUpload(files: File[]) {
    if (files.length === 0) {
      return;
    }
    setError("");
    setUploading(true);
    try {
      await uploadFiles(files);
      await refreshWorkspace(null);
      window.setTimeout(() => refreshWorkspace(null, { silent: true }).catch(() => undefined), 1200);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function handleFileInput(event: ChangeEvent<HTMLInputElement>) {
    await handleUpload(Array.from(event.currentTarget.files ?? []));
    event.currentTarget.value = "";
  }

  async function handleOpenFile(file: HostedFile) {
    setError("");
    const tabId = `file:${file.id}`;
    setTabs((current) => (current.some((tab) => tab.id === tabId) ? current : [...current, { id: tabId, kind: "file", fileId: file.id, title: file.original_name }]));
    setActiveTabId(tabId);
    if (openFiles[file.id]?.content || openFiles[file.id]?.loading) {
      return;
    }
    setOpenFiles((current) => ({
      ...current,
      [file.id]: { file, content: null, chunks: [], loading: true },
    }));
    try {
      const [content, chunks] = await Promise.all([getFileContent(file.id), getAllFileChunks(file.id)]);
      setOpenFiles((current) => ({
        ...current,
        [file.id]: { file, content, chunks: chunks.items, loading: false },
      }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open file");
      setOpenFiles((current) => ({
        ...current,
        [file.id]: { file, content: null, chunks: [], loading: false },
      }));
    }
  }

  function findKnownFile(fileId: string): HostedFile | null {
    const openFile = openFiles[fileId]?.file;
    if (openFile) {
      return openFile;
    }
    const candidates = [...rootFiles, ...(folderDetail?.files ?? [])];
    return candidates.find((file) => file.id === fileId) ?? null;
  }

  async function handleSourceMarkerClick(marker: SourceMarker) {
    setFocusedSourceMarkerId(marker.id);
    const source = marker.source_ref;
    if (marker.folder_id && !marker.file_id) {
      await handleSelectFolder(marker.folder_id);
      return;
    }
    const fileId = marker.file_id ?? source?.file_id;
    if (!fileId) {
      return;
    }
    try {
      const knownFile = findKnownFile(fileId);
      const file = knownFile ?? (await getFileDetail(fileId)).file;
      await handleOpenFile(file);
      window.setTimeout(() => scrollToSourceMarker(marker), 80);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open source");
    }
  }

  function closeTab(tabId: string) {
    if (tabId === "answer") {
      return;
    }
    setTabs((current) => current.filter((tab) => tab.id !== tabId));
    if (activeTabId === tabId) {
      setActiveTabId("answer");
    }
  }

  async function handleAsk(event: FormEvent) {
    event.preventDefault();
    const question = prompt.trim();
    if (!question) {
      return;
    }
    setPrompt("");
    setAsking(true);
    setAskStartedAt(Date.now());
    setAskElapsedSeconds(0);
    setLastAnswer(null);
    setLastAskTask(null);
    setActiveSourceMarkers([]);
    setFocusedSourceMarkerId(null);
    setActiveTabId("answer");
    setError("");
    latestAskTaskIdRef.current = null;
    setActiveAskTaskId(null);
    const userMessage: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: question,
      createdAt: new Date().toISOString(),
    };
    setMessages((current) => [...current, userMessage]);
    try {
      const request: AskRequest = {
        question,
        folder_id: selectedFolderId,
        open_file_ids: openFileIds,
        budget_mode: "global_reasoning",
        strict_knowledge: true,
        allow_model_supplement: true,
        async: true,
      };
      const response = await askWorkspace(request);
      if (response.task_id) {
        const taskId = response.task_id;
        latestAskTaskIdRef.current = taskId;
        setActiveAskTaskId(taskId);
        return;
      }
      setLastAnswer(response);
      setActiveSourceMarkers(response.source_markers);
      setFocusedSourceMarkerId(null);
      setMessages((current) => [
        ...current,
        {
          id: `assistant-${Date.now()}`,
          role: "assistant",
          content: response.answer,
          createdAt: new Date().toISOString(),
        },
      ]);
      setAsking(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ask failed");
      setActiveAskTaskId(null);
      setAsking(false);
    }
  }

  async function handleProcessFile(file: HostedFile) {
    setProcessingIds((current) => [...new Set([...current, file.id])]);
    setError("");
    try {
      await processFile(file.id);
      await refreshWorkspace(selectedFolderId);
      window.setTimeout(() => refreshWorkspace(selectedFolderId, { silent: true }).catch(() => undefined), 1200);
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
    try {
      await refreshFolderScope(selectedFolderId, true);
      window.setTimeout(() => refreshWorkspace(selectedFolderId, { silent: true }).catch(() => undefined), 1000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scope refresh failed");
    }
  }

  const activeTab = tabs.find((tab) => tab.id === activeTabId) ?? tabs[0];

  return (
    <section className="flex h-[calc(100vh-3rem)] min-h-[720px] flex-col overflow-hidden bg-[#171717] text-zinc-100">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-[#303030] bg-[#1f1f1f] px-3">
        <div className="flex min-w-0 items-center gap-3">
          <span className="text-sm font-semibold tracking-wide text-zinc-100">Recollo</span>
          <span className="hidden h-4 w-px bg-zinc-700 sm:block" />
          <span className="hidden truncate text-xs text-zinc-400 sm:block">{selectedFolder?.display_path ?? "Workspace Root"}</span>
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            className="hidden"
            accept={SUPPORTED_UPLOAD_ACCEPT}
            multiple
            type="file"
            onChange={handleFileInput}
          />
          <input
            ref={folderInputRef}
            className="hidden"
            accept={SUPPORTED_UPLOAD_ACCEPT}
            multiple
            type="file"
            onChange={handleFileInput}
            {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
          />
          <button className="workspace-button" disabled={uploading} type="button" onClick={() => folderInputRef.current?.click()}>
            Open folder
          </button>
          <button className="workspace-button" disabled={uploading} type="button" onClick={() => fileInputRef.current?.click()}>
            Upload
          </button>
          <button className="workspace-icon-button" type="button" title="Refresh" onClick={() => refreshWorkspace(selectedFolderId)}>
            R
          </button>
        </div>
      </div>

      {error ? <div className="border-b border-red-500/30 bg-red-950/60 px-3 py-2 text-xs text-red-100">{error}</div> : null}

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_360px] grid-rows-[minmax(0,1fr)_260px]">
        <main className="flex min-h-0 flex-col border-r border-[#303030]">
          <TabStrip activeTabId={activeTabId} tabs={tabs} onClose={closeTab} onSelect={setActiveTabId} />
          <div className="min-h-0 flex-1 overflow-hidden">
            {activeTab.kind === "answer" ? (
              <AnswerPanel
                asking={asking}
                askElapsedSeconds={askElapsedSeconds}
                folder={selectedFolder}
                lastAskTask={lastAskTask}
                lastAnswer={lastAnswer}
                loading={loading}
                messages={messages}
                rootFileTotal={rootFileTotal}
                rootFiles={rootFiles}
                rootFolders={rootFolders}
                scope={folderDetail}
                onSourceClick={handleSourceMarkerClick}
              />
            ) : (
              <FilePanel focusedMarkerId={focusedSourceMarkerId} sourceMarkers={activeSourceMarkers} view={openFiles[activeTab.fileId]} />
            )}
          </div>
        </main>

        <ExplorerPanel
          files={directFiles}
          focusedMarkerId={focusedSourceMarkerId}
          folders={folders}
          loading={loading}
          markerCountsByFile={markerCountsByFile}
          markerCountsByFolder={markerCountsByFolder}
          processingIds={processingIds}
          rootFileTotal={rootFileTotal}
          roots={roots}
          selectedFolderId={selectedFolderId}
          user={user}
          onDownload={downloadFile}
          onOpenFile={handleOpenFile}
          onProcess={handleProcessFile}
          onRefreshScope={handleRefreshScope}
          onSelectFolder={handleSelectFolder}
          onSelectRoot={handleSelectRoot}
        />

        <ChatPanel asking={asking} askElapsedSeconds={askElapsedSeconds} messages={messages} prompt={prompt} onAsk={handleAsk} onPromptChange={setPrompt} />
      </div>
    </section>
  );
}

function TabStrip({
  tabs,
  activeTabId,
  onSelect,
  onClose,
}: {
  tabs: WorkspaceTab[];
  activeTabId: string;
  onSelect: (tabId: string) => void;
  onClose: (tabId: string) => void;
}) {
  return (
    <div className="flex h-9 shrink-0 items-end overflow-x-auto border-b border-[#303030] bg-[#1b1b1b]">
      {tabs.map((tab) => (
        <button
          className={`group flex h-9 max-w-56 items-center gap-2 border-r border-[#303030] px-3 text-xs ${
            activeTabId === tab.id ? "bg-[#252526] text-zinc-100" : "bg-[#202020] text-zinc-400 hover:bg-[#262626]"
          }`}
          key={tab.id}
          type="button"
          onClick={() => onSelect(tab.id)}
        >
          <span className="truncate">{tab.title}</span>
          {tab.kind === "file" ? (
            <span
              className="rounded px-1 text-zinc-500 hover:bg-zinc-700 hover:text-zinc-100"
              role="button"
              tabIndex={0}
              onClick={(event) => {
                event.stopPropagation();
                onClose(tab.id);
              }}
            >
              x
            </span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

function AnswerPanel({
  asking,
  askElapsedSeconds,
  folder,
  lastAskTask,
  lastAnswer,
  loading,
  messages,
  rootFileTotal,
  rootFiles,
  rootFolders,
  scope,
  onSourceClick,
}: {
  asking: boolean;
  askElapsedSeconds: number;
  folder: FolderNode | null;
  lastAskTask: TaskSummary | null;
  lastAnswer: AskResponse | null;
  loading: boolean;
  messages: ChatMessage[];
  rootFileTotal: number;
  rootFiles: HostedFile[];
  rootFolders: FolderNode[];
  scope: FolderDetailResult | null;
  onSourceClick: (marker: SourceMarker) => void;
}) {
  const latestAssistant = [...messages].reverse().find((message) => message.role === "assistant");
  const rootSizeBytes = rootFiles.reduce((sum, file) => sum + file.size_bytes, 0) + rootFolders.reduce((sum, item) => sum + item.total_size_bytes, 0);
  const rootStatusSummary = rootFiles.reduce<Record<string, number>>((summary, file) => {
    summary[file.file_status] = (summary[file.file_status] ?? 0) + 1;
    return summary;
  }, {});
  rootFolders.forEach((item) => {
    Object.entries(item.parse_status_summary ?? {}).forEach(([key, value]) => {
      rootStatusSummary[key] = (rootStatusSummary[key] ?? 0) + value;
    });
  });
  const typeSummary = Object.entries(
    folder
      ? scope?.scope_block?.file_type_summary ?? {}
      : rootFiles.reduce<Record<string, number>>((summary, file) => {
          const key = file.extension || "no_extension";
          summary[key] = (summary[key] ?? 0) + 1;
          return summary;
        }, {}),
  );
  const statusSummary = Object.entries(folder ? scope?.scope_block?.parse_index_summary?.file_status ?? {} : rootStatusSummary);
  const fileCount = folder ? folder.descendant_file_count : rootFileTotal + rootFolders.reduce((sum, item) => sum + item.descendant_file_count, 0);
  const sizeBytes = folder ? folder.total_size_bytes : rootSizeBytes;
  const title = folder?.display_path ?? "Workspace Root";
  const displayedAnswer = lastAnswer?.answer || lastAnswer?.answer_sections?.knowledge_based;
  const taskStages = visibleTaskStages(lastAskTask);
  const currentStage = lastAskTask?.result?.current_stage;
  const currentStageLabel =
    currentStage && !HIDDEN_ASK_STAGES.has(currentStage) ? lastAskTask?.result?.stage_label ?? "正在生成回答" : "正在处理问题";
  const answerTitle = asking ? currentStageLabel : lastAnswer ? (lastAnswer.insufficient_evidence ? "Evidence insufficient" : "Answer") : "Ready";
  const answerBadge = asking ? formatDuration(askElapsedSeconds) : lastAnswer?.insufficient_evidence ? "Insufficient" : lastAnswer ? lastAnswer.assembled_context_summary?.assembly_mode ?? "Grounded" : "Idle";
  return (
    <div className="h-full overflow-auto bg-[#1e1e1e] p-5">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <div className="border border-[#3a3a3a] bg-[#232323] p-4">
          <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
            <div className="min-w-0">
              <p className="text-xs uppercase tracking-wide text-zinc-500">Knowledge scope</p>
              <h1 className="mt-1 truncate text-lg font-semibold text-zinc-50">{title}</h1>
              <p className="mt-1 text-sm text-zinc-400">
                {loading ? "Loading" : `${fileCount} files in scope`}
              </p>
            </div>
            <div className="grid grid-cols-3 gap-2 text-right text-xs">
              <Metric label="Files" value={String(fileCount)} />
              <Metric label="Size" value={formatBytes(sizeBytes)} />
              <Metric label="Tokens" value={String(scope?.scope_block?.token_count_estimate ?? 0)} />
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            {typeSummary.map(([key, value]) => (
              <span className="workspace-pill" key={key}>{`${key} ${value}`}</span>
            ))}
            {statusSummary.map(([key, value]) => (
              <span className="workspace-pill" key={key}>{`${key} ${value}`}</span>
            ))}
          </div>
        </div>

        <div className="min-h-[320px] border border-[#3a3a3a] bg-[#202020] p-5">
          <div className="flex items-center justify-between gap-3 border-b border-[#343434] pb-3">
            <div>
              <p className="text-xs uppercase tracking-wide text-zinc-500">Model output</p>
              <h2 className="mt-1 text-base font-semibold text-zinc-100">{answerTitle}</h2>
            </div>
            <span className={`rounded border px-2 py-1 text-xs ${lastAnswer?.insufficient_evidence ? "border-amber-400/30 bg-amber-500/10 text-amber-200" : "border-emerald-400/30 bg-emerald-500/10 text-emerald-200"}`}>
              {String(answerBadge)}
            </span>
          </div>
          {asking ? <TaskTracePanel active elapsedSeconds={askElapsedSeconds} task={lastAskTask} /> : null}
          {lastAnswer ? (
            <div className="mt-5 space-y-4">
              <section className="border border-[#343434] bg-[#181818] p-4">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <p className="text-xs uppercase tracking-wide text-zinc-500">Answer</p>
                  <span className="text-xs text-zinc-500">{lastAnswer.sources.length} sources</span>
                </div>
                <div className="whitespace-pre-wrap text-sm leading-7 text-zinc-200">{displayedAnswer}</div>
              </section>

              {lastAnswer.sources.length > 0 ? (
                <section className="border border-[#343434] bg-[#181818] p-4">
                  <p className="mb-3 text-xs uppercase tracking-wide text-zinc-500">Sources</p>
                  <div className="flex flex-wrap gap-2">
                    {lastAnswer.sources.map((source, index) => {
                      const marker = markerForSource(source, lastAnswer.source_markers);
                      return (
                        <button
                          className="max-w-full border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-left text-xs text-rose-100 hover:bg-rose-500/20"
                          key={`${source.file_id}-${source.chunk_id ?? index}`}
                          type="button"
                          onClick={() => marker && onSourceClick(marker)}
                        >
                          <span className="mr-1 inline-block h-2 w-2 rounded-full bg-rose-400" />
                          {sourceLabel(source)}
                        </button>
                      );
                    })}
                  </div>
                </section>
              ) : null}

              {!asking && taskStages.length > 0 ? <TaskTracePanel task={lastAskTask} /> : null}
            </div>
          ) : (
            <div className="prose prose-invert mt-5 max-w-none whitespace-pre-wrap text-sm leading-7 text-zinc-200">
              {latestAssistant?.content ?? "Select a folder or upload files, then ask from the bottom console."}
            </div>
          )}
          {lastAnswer ? (
            <div className="mt-5 grid gap-3 text-xs md:grid-cols-2">
              <pre className="max-h-44 overflow-auto border border-[#333] bg-[#181818] p-3 text-zinc-400">
                {JSON.stringify(lastAnswer.assembled_context_summary, null, 2)}
              </pre>
              <div className="border border-[#333] bg-[#181818] p-3 text-zinc-400">
                <p>sources: {lastAnswer.sources.length}</p>
                <p>source_markers: {lastAnswer.source_markers.length}</p>
                <p>token_usage: {lastAnswer.token_usage ? JSON.stringify(lastAnswer.token_usage) : "none"}</p>
                <p>insufficient_evidence: {String(lastAnswer.insufficient_evidence)}</p>
                <p>task_id: {lastAnswer.task_id ?? "none"}</p>
                <p>trace_id: {lastAnswer.trace_id ?? "none"}</p>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function TaskTracePanel({ active = false, elapsedSeconds = 0, task }: { active?: boolean; elapsedSeconds?: number; task: TaskSummary | null }) {
  const stages = visibleTaskStages(task);
  const displayStages =
    stages.length > 0
      ? stages
      : [
          {
            stage: "queued",
            label: task ? "等待后端写入阶段" : "正在创建回答任务",
            progress: task?.progress ?? 0,
            updated_at: task?.updated_at,
            details: {},
          },
        ];
  const status = task?.status ?? "starting";
  return (
    <section className="mt-5 border border-[#343434] bg-[#181818] p-4">
      <div className="mb-3 flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <p className="text-xs uppercase tracking-wide text-zinc-500">真实回答流程</p>
          <h3 className="mt-1 text-sm font-semibold text-zinc-100">{active ? "正在生成回答" : status}</h3>
        </div>
        <span className="w-fit border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-xs text-emerald-100">
          {active ? formatDuration(elapsedSeconds) : `progress ${task?.progress ?? 0}%`}
        </span>
      </div>
      <div className="space-y-2">
        {displayStages.map((stage, index) => {
          const detail = summarizeStageDetails(stage.details);
          const stageId = stage.stage ?? "";
          const description = ASK_STAGE_DETAILS[stageId];
          const isCurrent = active && index === displayStages.length - 1 && status !== "succeeded" && status !== "failed";
          return (
            <div
              className={`flex items-start gap-3 border px-3 py-2 text-xs ${
                isCurrent ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-50" : "border-[#333] bg-[#202020] text-zinc-300"
              }`}
              key={`${stage.stage ?? "stage"}-${index}`}
            >
              <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${isCurrent ? "bg-emerald-300" : "bg-zinc-500"}`} />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-medium text-zinc-100">{stage.label ?? stage.stage ?? "Stage"}</p>
                  <span className="shrink-0 text-zinc-500">{stage.progress ?? task?.progress ?? 0}%</span>
                </div>
                <p className="mt-1 text-zinc-500">{formatStageTimestamp(stage.updated_at)}</p>
                {description ? <p className="mt-2 leading-5 text-zinc-400">{description}</p> : null}
                {detail ? <p className="mt-2 line-clamp-2 leading-5 text-zinc-400">{detail}</p> : null}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-20 border border-[#343434] bg-[#1b1b1b] px-3 py-2">
      <p className="text-zinc-500">{label}</p>
      <p className="mt-1 font-medium text-zinc-100">{value}</p>
    </div>
  );
}

function ExplorerPanel({
  folders,
  roots,
  files,
  selectedFolderId,
  loading,
  markerCountsByFolder,
  markerCountsByFile,
  focusedMarkerId,
  processingIds,
  rootFileTotal,
  user,
  onSelectFolder,
  onSelectRoot,
  onOpenFile,
  onProcess,
  onDownload,
  onRefreshScope,
}: {
  folders: FolderNode[];
  roots: string[];
  files: HostedFile[];
  selectedFolderId: string | null;
  loading: boolean;
  markerCountsByFolder: Record<string, number>;
  markerCountsByFile: Record<string, number>;
  focusedMarkerId: string | null;
  processingIds: string[];
  rootFileTotal: number;
  user: User;
  onSelectFolder: (folderId: string) => void;
  onSelectRoot: () => void;
  onOpenFile: (file: HostedFile) => void;
  onProcess: (file: HostedFile) => void;
  onDownload: (file: HostedFile) => void;
  onRefreshScope: () => void;
}) {
  return (
    <aside className="row-span-2 flex min-h-0 flex-col bg-[#1b1b1b]">
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#303030] px-3">
        <span className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Explorer</span>
        {user.role === "admin" ? (
          <button className="workspace-icon-button h-6 w-7" type="button" title="Refresh scope" onClick={onRefreshScope}>
            S
          </button>
        ) : null}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <div className="border-b border-[#303030] py-2">
          <button
            className={`flex h-7 w-full items-center gap-2 px-3 text-left text-xs ${
              selectedFolderId === null ? "bg-[#37373d] text-zinc-100" : "text-zinc-400 hover:bg-[#252526] hover:text-zinc-100"
            }`}
            type="button"
            onClick={onSelectRoot}
          >
            <span className="h-3 w-3 shrink-0 border border-emerald-500/60 bg-emerald-500/20" />
            <span className="min-w-0 flex-1 truncate">Workspace Root</span>
            <span className="text-zinc-500">{rootFileTotal}</span>
          </button>
        </div>
        <FolderTreeView
          markerCountsByFolder={markerCountsByFolder}
          nodes={folders}
          rootCount={rootFileTotal}
          roots={roots}
          selectedFolderId={selectedFolderId}
          theme="dark"
          onSelectFolder={onSelectFolder}
          onSelectRoot={onSelectRoot}
        />
        <div className="border-t border-[#303030] px-3 py-2">
          <p className="mb-2 text-xs uppercase tracking-wide text-zinc-500">{selectedFolderId ? "Files in folder" : "Root files"}</p>
          {loading ? <p className="text-xs text-zinc-500">Loading</p> : null}
          {!loading && files.length === 0 ? <p className="text-xs text-zinc-500">No files</p> : null}
          <div className="space-y-1">
            {files.map((file) => (
              <div className="group flex items-center gap-1" key={file.id}>
                <button className={`workspace-explorer-row min-w-0 flex-1 ${fileHasFocusedMarker(file.id, focusedMarkerId) ? "bg-rose-500/10 text-rose-100" : ""}`} type="button" onClick={() => onOpenFile(file)}>
                  <span className={fileStatusClass(file)} title={fileKnowledgeStatusLabel(file)} />
                  <span className="min-w-0 flex-1 truncate">{file.original_name}</span>
                  {(markerCountsByFile[file.id] ?? 0) > 0 ? <span className="h-4 min-w-4 rounded-full bg-rose-500 px-1 text-center text-[10px] leading-4 text-white">{markerCountsByFile[file.id]}</span> : null}
                </button>
                <button
                  className="hidden h-6 w-7 border border-[#3a3a3a] text-xs text-zinc-400 hover:bg-[#2a2a2a] group-hover:block"
                  disabled={processingIds.includes(file.id) || filePipelineBusy(file)}
                  type="button"
                  title="Process"
                  onClick={() => onProcess(file)}
                >
                  P
                </button>
                <button
                  className="hidden h-6 w-7 border border-[#3a3a3a] text-xs text-zinc-400 hover:bg-[#2a2a2a] group-hover:block"
                  type="button"
                  title="Download"
                  onClick={() => onDownload(file)}
                >
                  D
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>
    </aside>
  );
}

function ChatPanel({
  messages,
  prompt,
  asking,
  askElapsedSeconds,
  onPromptChange,
  onAsk,
}: {
  messages: ChatMessage[];
  prompt: string;
  asking: boolean;
  askElapsedSeconds: number;
  onPromptChange: (value: string) => void;
  onAsk: (event: FormEvent) => void;
}) {
  return (
    <section className="min-h-0 border-t border-[#303030] bg-[#181818]">
      <div className="flex h-8 items-center border-b border-[#303030] px-3 text-xs uppercase tracking-wide text-zinc-500">Conversation</div>
      <div className="flex h-[calc(100%-2rem)] flex-col">
        <div className="min-h-0 flex-1 overflow-auto px-3 py-2">
          {messages.map((message) => (
            <div className="mb-2 text-xs" key={message.id}>
              <span className={message.role === "user" ? "text-emerald-300" : message.role === "assistant" ? "text-amber-300" : "text-zinc-500"}>
                {message.role}
              </span>
              <span className="ml-2 whitespace-pre-wrap text-zinc-300">{message.content}</span>
            </div>
          ))}
          {asking ? (
            <div className="mt-3 border border-emerald-500/20 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-100">
              <span className="font-medium">正在生成回答</span>
              <span className="ml-2 text-emerald-200">{formatDuration(askElapsedSeconds)}</span>
              <p className="mt-1 leading-5 text-emerald-200/80">主面板会按后端真实任务阶段逐步更新。</p>
            </div>
          ) : null}
        </div>
        <form className="flex shrink-0 gap-2 border-t border-[#303030] p-3" onSubmit={onAsk}>
          <textarea
            className="min-h-16 flex-1 resize-none border border-[#3a3a3a] bg-[#101010] px-3 py-2 text-sm leading-6 text-zinc-100 outline-none focus:border-emerald-500/70"
            placeholder="Ask about the selected folder..."
            value={prompt}
            onChange={(event) => onPromptChange(event.target.value)}
          />
          <button className="w-28 shrink-0 border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-100 hover:bg-emerald-500/20 disabled:opacity-50" disabled={asking} type="submit">
            {asking ? "Wait" : "Send"}
          </button>
        </form>
      </div>
    </section>
  );
}

function FilePanel({ view, sourceMarkers, focusedMarkerId }: { view: OpenFileView | undefined; sourceMarkers: SourceMarker[]; focusedMarkerId: string | null }) {
  if (!view || view.loading) {
    return <div className="h-full bg-[#1e1e1e] p-5 text-sm text-zinc-500">Loading file...</div>;
  }
  const document = view.content?.document ?? null;
  const fileMarkers = sourceMarkers.filter((marker) => marker.file_id === view.file.id || marker.source_ref?.file_id === view.file.id);
  return (
    <div className="h-full overflow-auto bg-[#1e1e1e] p-4">
      <div className="mb-4 border border-[#3a3a3a] bg-[#232323] p-4">
        <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
          <div className="min-w-0">
            <p className="text-xs uppercase tracking-wide text-zinc-500">{view.file.folder_path ?? "file"}</p>
            <h2 className="mt-1 truncate text-base font-semibold text-zinc-100">{view.file.original_name}</h2>
          </div>
          <div className="flex gap-2 text-xs">
            <span className="workspace-pill">{view.file.convert_status}</span>
            <span className="workspace-pill">{view.file.text_extractable ? "extractable" : "not extractable"}</span>
            <span className="workspace-pill">{document ? `${document.chunk_count} chunks` : "no document"}</span>
            {fileMarkers.length > 0 ? <span className="border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-rose-100">{fileMarkers.length} markers</span> : null}
          </div>
        </div>
      </div>
      {document ? (
        <EvidenceChunkDocument chunks={view.chunks} fallbackText={view.content?.text || document.extracted_text_preview || ""} focusedMarkerId={focusedMarkerId} sourceMarkers={fileMarkers} />
      ) : (
        <pre className="min-h-[420px] overflow-auto border border-[#3a3a3a] bg-[#111] p-4 text-sm leading-6 text-zinc-300">
          {view.content?.text || "No parse result."}
        </pre>
      )}
    </div>
  );
}

function EvidenceChunkDocument({
  chunks,
  fallbackText,
  sourceMarkers,
  focusedMarkerId,
}: {
  chunks: EvidenceChunk[];
  fallbackText: string;
  sourceMarkers: SourceMarker[];
  focusedMarkerId: string | null;
}) {
  if (chunks.length === 0) {
    return (
      <pre className="min-h-[420px] overflow-auto border border-[#3a3a3a] bg-[#111] p-4 text-sm leading-6 text-zinc-300">
        {fallbackText || "No extractable text."}
      </pre>
    );
  }

  return (
    <div className="space-y-3">
      {chunks.map((chunk, index) => {
        const markers = markersForChunk(chunk, sourceMarkers);
        const focused = markers.some((marker) => marker.id === focusedMarkerId);
        return (
        <article className={`border p-4 ${chunkTone(index, chunk)} ${markers.length > 0 ? "relative shadow-[inset_3px_0_0_rgba(244,63,94,0.9)]" : ""} ${focused ? "outline outline-2 outline-rose-300" : ""}`} id={chunkBlockId(chunk)} key={chunk.id}>
          <div className="flex flex-col justify-between gap-2 text-xs text-zinc-400 sm:flex-row sm:items-center">
            <div className="flex flex-wrap items-center gap-2">
              <span className="border border-white/10 bg-black/20 px-2 py-1 text-zinc-100">#{chunk.chunk_index + 1}</span>
              <span className="border border-white/10 bg-black/20 px-2 py-1">{chunk.chunk_type}</span>
              <span className="border border-white/10 bg-black/20 px-2 py-1">{chunk.quality}</span>
              {markers.length > 0 ? <span className="border border-rose-500/30 bg-rose-500/20 px-2 py-1 text-rose-100">source {markers.length}</span> : null}
            </div>
            <span>{formatChunkLocation(chunk)}</span>
          </div>
          {chunk.title_path ? <p className="mt-3 text-sm font-semibold text-zinc-100">{chunk.title_path}</p> : null}
          <div className="mt-3 whitespace-pre-wrap text-sm leading-7 text-zinc-200">{chunk.content}</div>
        </article>
        );
      })}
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
    amber: "border-amber-500/30 bg-amber-500/10",
    cyan: "border-cyan-500/30 bg-cyan-500/10",
    emerald: "border-emerald-500/30 bg-emerald-500/10",
    rose: "border-rose-500/30 bg-rose-500/10",
    sky: "border-sky-500/30 bg-sky-500/10",
    violet: "border-violet-500/30 bg-violet-500/10",
  };
  if (tones[color]) {
    return tones[color];
  }
  const fallback = ["border-emerald-500/30 bg-emerald-500/10", "border-amber-500/30 bg-amber-500/10", "border-cyan-500/30 bg-cyan-500/10"];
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

function countMarkers(markers: SourceMarker[], key: "folder_id" | "file_id") {
  return markers.reduce<Record<string, number>>((summary, marker) => {
    const value = marker[key] ?? marker.source_ref?.[key];
    if (typeof value === "string") {
      summary[value] = (summary[value] ?? 0) + 1;
    }
    return summary;
  }, {});
}

function markerForSource(source: SourceRef, markers: SourceMarker[]) {
  return (
    markers.find((marker) => marker.source_ref?.chunk_id && marker.source_ref.chunk_id === source.chunk_id) ??
    markers.find((marker) => marker.chunk_id && marker.chunk_id === source.chunk_id) ??
    markers.find((marker) => marker.source_ref?.file_id === source.file_id || marker.file_id === source.file_id) ??
    null
  );
}

function sourceLabel(source: SourceRef) {
  const locations = [
    source.page_start ?? source.page ? `p.${source.page_start ?? source.page}` : "",
    source.line_start ? `line ${source.line_start}${source.line_end && source.line_end !== source.line_start ? `-${source.line_end}` : ""}` : "",
    source.sheet_name ?? source.sheet ? `sheet ${source.sheet_name ?? source.sheet}` : "",
    source.row_start ? `row ${source.row_start}${source.row_end && source.row_end !== source.row_start ? `-${source.row_end}` : ""}` : "",
    source.slide_no ?? source.slide ? `slide ${source.slide_no ?? source.slide}` : "",
  ].filter(Boolean);
  return `${source.file_name}${locations.length > 0 ? ` · ${locations.join(" / ")}` : ""}`;
}

function markersForChunk(chunk: EvidenceChunk, markers: SourceMarker[]) {
  const blockId = chunkBlockId(chunk);
  return markers.filter((marker) => {
    const markerBlockId = marker.position?.block_id ?? marker.source_ref?.ui_anchor?.block_id;
    return marker.chunk_id === chunk.id || marker.source_ref?.chunk_id === chunk.id || markerBlockId === blockId;
  });
}

function scrollToSourceMarker(marker: SourceMarker) {
  const blockId = marker.position?.block_id ?? marker.source_ref?.ui_anchor?.block_id;
  if (typeof blockId === "string") {
    document.getElementById(blockId)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function fileHasFocusedMarker(fileId: string, focusedMarkerId: string | null) {
  return Boolean(focusedMarkerId && focusedMarkerId.includes(fileId));
}

function filePipelineBusy(file: HostedFile) {
  return ["pending_convert", "converting"].includes(file.file_status) || ["pending", "running"].includes(file.intelligence_status);
}

function fileKnowledgeStatusLabel(file: HostedFile) {
  if (file.file_status === "failed") {
    return "Parse failed";
  }
  if (file.intelligence_status === "succeeded") {
    return "Knowledge ready";
  }
  if (file.intelligence_status === "failed") {
    return "Document intelligence failed";
  }
  if (file.intelligence_status === "skipped") {
    return "Document intelligence skipped";
  }
  if (filePipelineBusy(file)) {
    return "Preparing knowledge";
  }
  return "Not in knowledge base yet";
}

function fileStatusClass(file: HostedFile) {
  if (file.intelligence_status === "succeeded") {
    return "h-2 w-2 shrink-0 rounded-full bg-emerald-400";
  }
  if (file.file_status === "failed" || file.intelligence_status === "failed") {
    return "h-2 w-2 shrink-0 rounded-full bg-red-400";
  }
  if (filePipelineBusy(file)) {
    return "h-2 w-2 shrink-0 rounded-full bg-amber-400";
  }
  return "h-2 w-2 shrink-0 rounded-full bg-zinc-500";
}
