// True on macOS and iOS, where the search shortcut is Cmd+K; Ctrl+K everywhere else.
export function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  return /mac|iphone|ipad/i.test(nav.userAgentData?.platform || navigator.platform || navigator.userAgent);
}
