import { createContext, useContext } from 'react';
import { ApiClient, workspacePath } from './api';
import type { Workspace, Account, Navigate } from './types';

export type Scope = { api: ApiClient; workspace: Workspace; account: Account; base: string; navigate: Navigate; refreshWorkspace: () => void };
const Context = createContext<Scope | null>(null);
export const ScopeProvider = Context.Provider;
export function useScope(): Scope {
  const result = useContext(Context);
  if (!result) throw new Error('Workspace context missing');
  return result;
}
export function scopeValue(api: ApiClient, workspace: Workspace, account: Account, navigate: Navigate, refreshWorkspace: () => void): Scope {
  return { api, workspace, account, navigate, base: workspacePath(workspace.workspace_id), refreshWorkspace };
}
