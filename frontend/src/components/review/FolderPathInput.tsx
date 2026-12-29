import { Folder } from "lucide-react";
import { forwardRef } from "react";
import {
  type Suggestion,
  SuggestionInput,
  type SuggestionInputProps,
} from "@/components/shared/SuggestionInput";
import type { FolderSuggestion } from "@/lib/folderPath";
import { fileCountLabel } from "@/lib/nameSuggestions";

export interface FolderPathInputProps
  extends Omit<SuggestionInputProps, "suggestions" | "listLabel" | "icon" | "textClassName"> {
  suggestions: FolderSuggestion[];
}

/** The target folder field: matching subfolders are suggested one level at a time. */
export const FolderPathInput = forwardRef<HTMLInputElement, FolderPathInputProps>(
  function FolderPathInput({ suggestions, value, ...props }, ref) {
    // Counted as the matcher counts it: a path typed without its leading slash still matches.
    const typed = value.trim().replaceAll("\\", "/");
    const typedLength = typed.startsWith("/") ? typed.length : typed.length + 1;

    const toSuggestion = (folder: FolderSuggestion): Suggestion => {
      // A folder with subfolders gets its slash so the next level is suggested at once.
      const insert = folder.hasChildren ? `${folder.path}/` : folder.path;
      const completes = folder.typedLength === typedLength && value === value.trimEnd();
      return {
        value: folder.path,
        insert,
        matchStart: 0,
        matchEnd: folder.typedLength,
        completion: completes ? insert.slice(folder.typedLength) : "",
        note: fileCountLabel(folder.fileCount),
        keepOpen: folder.hasChildren,
      };
    };

    return (
      <SuggestionInput
        {...props}
        ref={ref}
        value={value}
        suggestions={suggestions.map(toSuggestion)}
        listLabel="Matching folders"
        icon={<Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
        textClassName="font-mono"
      />
    );
  },
);
