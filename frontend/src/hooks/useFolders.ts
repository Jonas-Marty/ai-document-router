import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/services/api/client";
import { ApiError } from "@/services/api/errors";
import type { CreateFolderPathRequest, CreateFolderRequest } from "@/services/api/types";
import { queryKeys } from "./queryKeys";

/** One level of the lazy tree (SPEC 8.5). `enabled` defaults to true for the root-level call
 * (`path` undefined); the picker passes `enabled: isExpanded` for every other node so a
 * collapsed folder's children are never fetched. */
export function useFolderTree(path?: string, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: queryKeys.folderTree(path),
    queryFn: () => apiClient.getFolderTree(path),
    enabled: options?.enabled ?? true,
  });
}

/** SPEC 8.3: re-fetches with a 300ms debounce whenever the target folder changes. The
 * debounce lives with the caller (it depends on user typing/selecting), not here; this hook
 * just needs `enabled` gated on a non-empty path so it doesn't fire for an empty selection. */
export function useFolderContext(path: string, filename?: string) {
  return useQuery({
    queryKey: queryKeys.folderContext(path, filename),
    queryFn: () => apiClient.getFolderContext(path, filename),
    enabled: path.length > 0,
    // While only the name changes, keep the lists in place: they are being compared with it.
    placeholderData: (previous) => (previous?.path === path ? previous : undefined),
    // A typed path outside the allowed folders, or malformed, is an answer to show at once:
    // retrying it would only hold back the message while the person waits.
    retry: (failureCount, error) => !isClientError(error) && failureCount < 3,
  });
}

/** Every file of a folder, newest first: only fetched once someone asks for the rest. */
export function useFolderFiles(path: string, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.folderFiles(path),
    queryFn: () => apiClient.getFolderFiles(path),
    enabled: enabled && path.length > 0,
  });
}

export function useCreateFolder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateFolderRequest) => apiClient.createFolder(body),
    onSuccess: (_node, variables) => {
      // The new folder changes its parent's children and file count.
      queryClient.invalidateQueries({ queryKey: queryKeys.folderTree(variables.parent_path) });
      queryClient.invalidateQueries({ queryKey: queryKeys.folderTree() });
    },
  });
}

/** Creates a typed target folder and any missing parents (the review's "Create N folders"). */
export function useCreateFolderPath() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateFolderPathRequest) => apiClient.createFolderPath(body),
    onSuccess: () => {
      // Every level above the new folder may have changed, and the context now says it exists.
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
  });
}

function isClientError(error: unknown): boolean {
  return error instanceof ApiError && error.status !== null && error.status < 500;
}
