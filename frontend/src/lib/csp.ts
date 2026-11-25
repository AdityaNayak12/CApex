const GSI = "https://accounts.google.com/gsi/";

/** Content-Security-Policy for the built app; the API origin is the only extra place it may call. */
export function contentSecurityPolicy(apiBaseUrl: string): string {
  const api = new URL(apiBaseUrl).origin;
  return [
    "default-src 'self'",
    `script-src 'self' ${GSI}client`,
    // 'unsafe-inline' for styles only: Google Sign-In and UI libraries inject <style> tags at runtime.
    `style-src 'self' 'unsafe-inline' https://fonts.googleapis.com ${GSI}style`,
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data: blob:",
    "media-src 'self'",
    `connect-src 'self' ${api} ${GSI}`,
    // blob: lets the workpaper preview show a generated PDF in a frame; nothing remote is allowed.
    `frame-src ${GSI} blob:`,
    "object-src blob:",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}
