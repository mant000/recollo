import { apiRequest } from "../../api/client";
import type { AskRequest, AskResponse } from "./types";

export function askWorkspace(payload: AskRequest) {
  return apiRequest<AskResponse>("/ask", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
