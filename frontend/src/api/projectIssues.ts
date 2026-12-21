import { request } from './client'
import type { ProjectIssue, ProjectIssueDraft, ProjectIssueUpdate } from './generated/types.gen'

const url = '/api/v1/project-issues'

export function listProjectIssues(signal: AbortSignal) {
  return request<ProjectIssue[]>(url, { signal })
}

export function createProjectIssue(draft: ProjectIssueDraft) {
  return request<ProjectIssue>(url, { method: 'POST', body: JSON.stringify(draft) })
}

export function updateProjectIssue(issue: ProjectIssue, draft: ProjectIssueDraft, completed: boolean) {
  const body: ProjectIssueUpdate = { title: draft.title, notes: draft.notes, completed, revision: issue.revision }
  return request<ProjectIssue>(`${url}/${issue.issue_id}`, { method: 'PUT', body: JSON.stringify(body) })
}

export function deleteProjectIssue(issue: ProjectIssue) {
  return request<boolean>(`${url}/${issue.issue_id}?revision=${issue.revision}`, { method: 'DELETE' })
}
