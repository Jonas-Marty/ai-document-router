import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/services/api/client";
import type { AgentTokenWrite } from "@/services/api/types";
import { queryKeys } from "./queryKeys";

export function useAgentTokens() {
  return useQuery({
    queryKey: queryKeys.agentTokens,
    queryFn: () => apiClient.getAgentTokens(),
  });
}

export function useCreateAgentToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AgentTokenWrite) => apiClient.createAgentToken(body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.agentTokens }),
    // The answer holds the token: it must not outlive the card that shows it.
    gcTime: 0,
  });
}

export function useRevokeAgentToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiClient.revokeAgentToken(id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.agentTokens }),
  });
}
