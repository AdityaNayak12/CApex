export type PickList = { id: string; labels: ReadonlyMap<string, string>; keys: ReadonlyMap<string, string> };

/** Choices for SearchPick. The field finds a choice by its label, so a repeated label gets its key added. */
export function pickList(id: string, choices: ReadonlyArray<{ key: string; label: string }>): PickList {
  const labels = new Map<string, string>();
  const keys = new Map<string, string>();
  for (const choice of choices) {
    const plain = choice.label.trim();
    const label = keys.has(plain) ? `${plain} (${choice.key})` : plain;
    labels.set(choice.key, label);
    keys.set(label, choice.key);
  }
  return { id, labels, keys };
}
