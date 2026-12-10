// File-picking helpers shared by the upload drop zones (no React imports, so node --test can load this file).

export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

/** Splits picked or dropped files into ones whose extension `accept` allows and the names of the rest (dropped folders included). */
export function acceptedFiles(list: FileList | File[], accept: string): { files: File[]; skipped: string[] } {
  const extensions = accept.split(",").map((ext) => ext.trim().toLowerCase());
  const files: File[] = [];
  const skipped: string[] = [];
  for (const file of Array.from(list)) {
    if (extensions.some((ext) => file.name.toLowerCase().endsWith(ext))) files.push(file);
    else skipped.push(file.name);
  }
  return { files, skipped };
}
