type ServerStatus = {
  name: string;
  status: "ready";
  scope: "sprint-0-shell";
};

export function getServerStatus(): ServerStatus {
  return {
    name: "recollo-mcp-server",
    status: "ready",
    scope: "sprint-0-shell"
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  console.log(JSON.stringify(getServerStatus()));
}

