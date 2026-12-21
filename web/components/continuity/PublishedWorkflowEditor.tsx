"use client";

import { WorkflowEditor } from "../admin/workflow/workflow-editor";
import { usePage } from "./use-page";

export function PublishedWorkflowEditor() {
  const page = usePage();
  return page ? <WorkflowEditor key={page.id} mode="maintenance" workId={page.id} editionId={page.query.get("edition") || undefined} /> : null;
}
