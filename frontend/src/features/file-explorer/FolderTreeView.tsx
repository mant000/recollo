import { useEffect, useMemo, useState } from "react";

import type { FolderNode } from "./types";

type FolderTreeTheme = "dark" | "light";

type FolderTreeViewProps = {
  nodes: FolderNode[];
  roots: string[];
  selectedFolderId: string | null;
  theme?: FolderTreeTheme;
  rootLabel?: string;
  rootCount?: number;
  markerCountsByFolder?: Record<string, number>;
  showRoot?: boolean;
  onSelectFolder: (folderId: string) => void;
  onSelectRoot?: () => void;
};

export function FolderTreeView({
  nodes,
  roots,
  selectedFolderId,
  theme = "dark",
  rootLabel = "Workspace Root",
  rootCount = 0,
  markerCountsByFolder = {},
  showRoot = true,
  onSelectFolder,
  onSelectRoot,
}: FolderTreeViewProps) {
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set(roots));
  const nodeById = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);
  const childrenByParent = useMemo(() => {
    const childrenMap = new Map<string | null, FolderNode[]>();
    nodes.forEach((node) => {
      const key = node.parent_id ?? null;
      childrenMap.set(key, [...(childrenMap.get(key) ?? []), node]);
    });
    childrenMap.forEach((children) => children.sort((left, right) => left.name.localeCompare(right.name)));
    return childrenMap;
  }, [nodes]);

  useEffect(() => {
    setExpandedIds((current) => {
      const next = new Set(current);
      roots.forEach((rootId) => next.add(rootId));
      let currentNode = selectedFolderId ? nodeById.get(selectedFolderId) : null;
      while (currentNode?.parent_id) {
        next.add(currentNode.parent_id);
        currentNode = nodeById.get(currentNode.parent_id);
      }
      return next;
    });
  }, [nodeById, roots, selectedFolderId]);

  function toggleFolder(folderId: string) {
    setExpandedIds((current) => {
      const next = new Set(current);
      if (next.has(folderId)) {
        next.delete(folderId);
      } else {
        next.add(folderId);
      }
      return next;
    });
  }

  const style = treeStyle(theme);
  return (
    <div className={style.container}>
      {showRoot ? (
        <TreeRow
          count={rootCount}
          depth={0}
          expanded={false}
          hasChildren={false}
          label={rootLabel}
          selected={selectedFolderId === null}
          theme={theme}
          onSelect={() => onSelectRoot?.()}
          onToggle={() => undefined}
        />
      ) : null}
      {nodes.length === 0 ? <p className={style.empty}>No folders.</p> : null}
      {roots.map((rootId) => {
        const node = nodeById.get(rootId);
        if (!node) {
          return null;
        }
        return (
          <FolderTreeNode
            childrenByParent={childrenByParent}
            expandedIds={expandedIds}
            key={rootId}
            markerCountsByFolder={markerCountsByFolder}
            node={node}
            selectedFolderId={selectedFolderId}
            theme={theme}
            onSelect={onSelectFolder}
            onToggle={toggleFolder}
          />
        );
      })}
    </div>
  );
}

function FolderTreeNode({
  node,
  childrenByParent,
  expandedIds,
  markerCountsByFolder,
  selectedFolderId,
  theme,
  onSelect,
  onToggle,
}: {
  node: FolderNode;
  childrenByParent: Map<string | null, FolderNode[]>;
  expandedIds: Set<string>;
  markerCountsByFolder: Record<string, number>;
  selectedFolderId: string | null;
  theme: FolderTreeTheme;
  onSelect: (folderId: string) => void;
  onToggle: (folderId: string) => void;
}) {
  const children = childrenByParent.get(node.id) ?? [];
  const expanded = expandedIds.has(node.id);
  return (
    <div>
      <TreeRow
        count={node.descendant_file_count}
        depth={node.depth}
        expanded={expanded}
        hasChildren={children.length > 0}
        label={node.name}
        markerCount={markerCountsByFolder[node.id] ?? 0}
        selected={selectedFolderId === node.id}
        theme={theme}
        onSelect={() => onSelect(node.id)}
        onToggle={() => onToggle(node.id)}
      />
      {expanded
        ? children.map((child) => (
            <FolderTreeNode
              childrenByParent={childrenByParent}
              expandedIds={expandedIds}
              markerCountsByFolder={markerCountsByFolder}
              key={child.id}
              node={child}
              selectedFolderId={selectedFolderId}
              theme={theme}
              onSelect={onSelect}
              onToggle={onToggle}
            />
          ))
        : null}
    </div>
  );
}

function TreeRow({
  count,
  depth,
  expanded,
  hasChildren,
  label,
  markerCount = 0,
  selected,
  theme,
  onSelect,
  onToggle,
}: {
  count: number;
  depth: number;
  expanded: boolean;
  hasChildren: boolean;
  label: string;
  markerCount?: number;
  selected: boolean;
  theme: FolderTreeTheme;
  onSelect: () => void;
  onToggle: () => void;
}) {
  const style = treeStyle(theme);
  return (
    <div className={`${style.row} ${selected ? style.rowSelected : style.rowNormal}`} style={{ paddingLeft: `${8 + depth * 16}px` }}>
      <button
        className={style.twisty}
        disabled={!hasChildren}
        type="button"
        onClick={(event) => {
          event.stopPropagation();
          if (hasChildren) {
            onToggle();
          }
        }}
      >
        {hasChildren ? (expanded ? "v" : ">") : ""}
      </button>
      <button className={style.nameButton} type="button" onClick={onSelect}>
        <span className={style.folderIcon} />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {markerCount > 0 ? <span className={style.marker}>{markerCount}</span> : null}
        <span className={style.count}>{count}</span>
      </button>
    </div>
  );
}

function treeStyle(theme: FolderTreeTheme) {
  if (theme === "light") {
    return {
      container: "max-h-[420px] overflow-auto py-2 text-sm",
      count: "shrink-0 text-xs text-zinc-500",
      empty: "px-3 py-4 text-sm text-zinc-500",
      folderIcon: "h-3 w-4 shrink-0 border border-amber-500 bg-amber-100",
      marker: "h-4 min-w-4 rounded-full bg-rose-600 px-1 text-center text-[10px] leading-4 text-white",
      nameButton: "flex h-7 min-w-0 flex-1 items-center gap-2 text-left",
      row: "flex h-7 items-center border-l border-zinc-200 pr-2",
      rowNormal: "text-zinc-700 hover:bg-zinc-100",
      rowSelected: "bg-zinc-900 text-white hover:bg-zinc-900",
      twisty: "mr-1 flex h-6 w-5 shrink-0 items-center justify-center text-xs text-zinc-500 disabled:text-transparent",
    };
  }
  return {
    container: "max-h-[420px] overflow-auto py-2 text-xs",
    count: "shrink-0 text-xs text-zinc-500",
    empty: "px-3 py-3 text-xs text-zinc-500",
    folderIcon: "h-3 w-4 shrink-0 border border-amber-500/70 bg-amber-500/20",
    marker: "h-4 min-w-4 rounded-full bg-rose-500 px-1 text-center text-[10px] leading-4 text-white",
    nameButton: "flex h-7 min-w-0 flex-1 items-center gap-2 text-left",
    row: "flex h-7 items-center border-l border-[#303030] pr-2",
    rowNormal: "text-zinc-400 hover:bg-[#252526] hover:text-zinc-100",
    rowSelected: "bg-[#37373d] text-zinc-100",
    twisty: "mr-1 flex h-6 w-5 shrink-0 items-center justify-center text-xs text-zinc-500 disabled:text-transparent",
  };
}
