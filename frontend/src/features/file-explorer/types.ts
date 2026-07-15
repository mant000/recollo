import type { HostedFile } from "../files/types";

export type FolderNode = {
  id: string;
  parent_id: string | null;
  data_source_id: string;
  path: string;
  name: string;
  display_path: string;
  depth: number;
  file_count: number;
  descendant_file_count: number;
  total_size_bytes: number;
  latest_modified_at: string | null;
  parse_status_summary: Record<string, number> | null;
  index_status_summary: Record<string, number> | null;
  ui_anchor: Record<string, unknown>;
};

export type FolderScopeBlock = {
  id: string;
  folder_node_id: string;
  data_source_id: string;
  scope_path: string;
  scope_name: string;
  direct_file_ids: string[] | null;
  child_folder_ids: string[] | null;
  file_type_summary: Record<string, number> | null;
  timeline_summary: Record<string, unknown> | null;
  latest_modified_at: string | null;
  authority_summary: Record<string, number> | null;
  parse_index_summary: Record<string, Record<string, number>> | null;
  scope_text: string;
  source_anchor: Record<string, unknown> | null;
  token_count_estimate: number;
  metadata: Record<string, unknown> | null;
};

export type FolderTreeResult = {
  nodes: FolderNode[];
  roots: string[];
};

export type FolderDetailResult = {
  folder: FolderNode;
  children: FolderNode[];
  files: HostedFile[];
  scope_block: FolderScopeBlock | null;
};
