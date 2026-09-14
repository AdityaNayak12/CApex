import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const appSource = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
const authScreenSource = readFileSync(new URL("./src/components/AuthScreen.tsx", import.meta.url), "utf8");
const viteSource = readFileSync(new URL("./vite.config.ts", import.meta.url), "utf8");

const authScreenStart = authScreenSource.indexOf("function AuthScreen(");
const pageGuardStart = appSource.indexOf("if (!isAuthenticated) {");
assert.ok(pageGuardStart >= 0);
assert.match(appSource.slice(pageGuardStart), /<AuthScreen baseUrl=\{BASE_URL\} onSuccess=\{handleAuthSuccess\} \/>/);
assert.ok(authScreenStart >= 0);
assert.doesNotMatch(authScreenSource.slice(authScreenStart), /googleInitializedRef/);
assert.match(authScreenSource, /let googleCredentialResponse: \(\(response: any\) => void\) \| null = null;/);
assert.equal((authScreenSource.match(/window\.google\.accounts\.id\.initialize\(/g) || []).length, 1);
assert.equal((authScreenSource.match(/window\.google\.accounts\.id\.renderButton\(/g) || []).length, 1);

const initializeStart = authScreenSource.indexOf("const initializeGoogle = () =>");
const initializeEffectStart = authScreenSource.lastIndexOf("useEffect(", initializeStart);
const initializeEffectEnd = authScreenSource.indexOf("  }, [googleClientId]);", initializeStart);
assert.ok(initializeStart > initializeEffectStart);
assert.ok(initializeEffectEnd > initializeStart);
const initializeEffect = authScreenSource.slice(initializeEffectStart, initializeEffectEnd);
assert.match(initializeEffect, /googleGisInitialized/);
assert.match(initializeEffect, /callback: \(response: any\) => googleCredentialResponse\?\.\(response\)/);
assert.match(initializeEffect, /window\.addEventListener\("load", initializeGoogle\)/);
assert.match(initializeEffect, /window\.removeEventListener\("load", initializeGoogle\)/);
assert.match(authScreenSource, /googleCredentialResponse = handleGoogleCredentialResponse;/);
assert.match(authScreenSource, /if \(googleCredentialResponse === handleGoogleCredentialResponse\) \{\s*googleCredentialResponse = null;\s*\}/);

const renderStart = authScreenSource.indexOf("const renderGoogleButton = () =>");
const renderEffectStart = authScreenSource.lastIndexOf("useEffect(", renderStart);
const renderEffectEnd = authScreenSource.indexOf("  }, [googleClientId, mode, pendingGoogleToken]);", renderStart);
assert.ok(renderStart > renderEffectStart);
assert.ok(renderEffectEnd > renderStart);
assert.match(authScreenSource.slice(renderEffectStart, renderEffectEnd), /window\.google\.accounts\.id\.renderButton/);

assert.match(viteSource, /server:\s*\{[\s\S]*headers:\s*browserHeaders/);
assert.match(viteSource, /preview:\s*\{[\s\S]*headers:\s*browserHeaders/);
assert.match(viteSource, /"Cross-Origin-Opener-Policy":\s*"same-origin-allow-popups"/);

console.log("GIS lifecycle regression check passed");
